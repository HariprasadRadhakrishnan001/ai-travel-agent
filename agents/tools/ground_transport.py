import os
import re
from datetime import date, datetime, time, timedelta, timezone

import serpapi

OMIO_PLACES = {
    'Chennai': '386121',
    'Madurai': '386124',
    'Thoothukudi': '17318106',
    'Coimbatore': '457165',
    'Bengaluru': '384792',
    'Berlin': '376217',
    'Munich': '376946',
}


INDIAN_RAIL_CITIES = frozenset({
    'Chennai', 'Madurai', 'Thoothukudi', 'Coimbatore', 'Bengaluru', 'Mayiladuthurai', 'Tambaram',
})


def parse_ground_query(query: str, *, rail: bool = False, original=None):
    cities = OMIO_PLACES.keys() | INDIAN_RAIL_CITIES if rail else OMIO_PLACES.keys()
    places = {city.casefold(): city for city in sorted(cities)}
    places['tuticorin'] = 'Thoothukudi'
    names = '|'.join(map(re.escape, places))
    origin = re.search(rf'\bfrom\s+({names})\b', query, re.IGNORECASE)
    destination = re.search(rf'\b(?:to|go)\s+({names})\b', query, re.IGNORECASE)
    if not origin or not destination:
        raise ValueError('Enter a route using supported cities, for example, Chennai to Thoothukudi. Use “from Chennai to Thoothukudi” in your query.')

    query = original if original is not None else query
    explicit_date = re.search(r'\b\d{4}-\d{2}-\d{2}\b', query)
    if explicit_date:
        try:
            departure = date.fromisoformat(explicit_date.group())
        except ValueError as error:
            raise ValueError('Enter a valid departure date in YYYY-MM-DD format.') from error
    elif re.search(r'\btomorrow\b', query, re.IGNORECASE):
        departure = date.today() + timedelta(days=1)
    elif re.search(r'\btoday\b', query, re.IGNORECASE):
        departure = date.today()
    else:
        raise ValueError('Enter a departure date, such as tomorrow or a date in YYYY-MM-DD format.')

    return places[origin[1].casefold()], places[destination[1].casefold()], departure, parse_departure_window(query, departure)


def parse_departure_window(query, departure):
    window = None
    time_range = re.search(
        r'\bbetween\s+(\d{1,2}(?::\d{2})?\s*[ap]m)\s+and\s+(\d{1,2}(?::\d{2})?\s*[ap]m)\b',
        query,
        re.IGNORECASE,
    )
    if time_range:
        boundaries = []
        for value in time_range.groups():
            compact = value.replace(' ', '').upper()
            try:
                boundaries.append(datetime.strptime(compact, '%I:%M%p' if ':' in compact else '%I%p').time())
            except ValueError as error:
                raise ValueError('Enter valid departure times, such as between 9 PM and 12 AM.') from error
        start, end = (datetime.combine(departure, clock) for clock in boundaries)
        window = (start, end + timedelta(days=1) if end < start else end)

    return window


def search_ground_transport(origin: str, destination: str, departure: date, mode: str, window=None):
    key = os.getenv('SERPAPI_API_KEY')
    if not key:
        raise RuntimeError('Set SERPAPI_API_KEY in the project configuration before searching.')
    response = serpapi.search({
        'api_key': key,
        'engine': 'omio',
        'departure_id': OMIO_PLACES[origin],
        'arrival_id': OMIO_PLACES[destination],
        'outbound_date': departure.isoformat(),
        'currency': 'INR',
    }).data
    if response.get('search_metadata', {}).get('status') == 'Error':
        raise RuntimeError('Omio could not complete this search.')
    currency = response.get('search_parameters', {}).get('currency')
    journeys = response.get(mode) or []
    if window:
        start, end = window
        dated_journeys = []
        for journey in journeys:
            timestamp = (journey.get('departure_station') or {}).get('time')
            if not timestamp:
                continue
            try:
                leaves = datetime.fromisoformat(timestamp)
            except ValueError:
                continue
            if start <= leaves <= end:
                dated_journeys.append(journey)
        journeys = dated_journeys
    return (journeys if mode == 'trains' else journeys[:8]), currency


def search_indian_train_schedules(origin: str, destination: str, departure: date, window=None):
    key = os.getenv('SERPAPI_API_KEY')
    if not key:
        raise RuntimeError('Set SERPAPI_API_KEY in the project configuration before searching.')
    india_time = timezone(timedelta(hours=5, minutes=30))
    start = window[0] if window else datetime.combine(departure, time.min)
    if departure == datetime.now(india_time).date():
        start = max(start, datetime.now(india_time).replace(tzinfo=None))
    if window and start > window[1]:
        return []
    timestamp = int(start.replace(tzinfo=india_time).timestamp())
    response = serpapi.search({
        'api_key': key,
        'engine': 'google_maps_directions',
        'start_addr': f'{origin}, India',
        'end_addr': f'{destination}, India',
        'travel_mode': '3',
        'prefer': 'train',
        'time': f'depart_at:{timestamp}',
        'hl': 'en',
    }).data
    if response.get('search_metadata', {}).get('status') == 'Error':
        raise RuntimeError('Google Maps could not complete the train schedule search.')
    schedules = []
    for route in response.get('directions') or []:
        legs = [
            trip for trip in route.get('trips') or []
            if trip.get('travel_mode') == 'Transit'
        ]
        if not legs or any('/rail' not in (leg.get('icon') or '') for leg in legs):
            continue
        if window:
            departure_time = (legs[0].get('start_stop') or {}).get('time', '')
            try:
                clock = datetime.strptime(' '.join(departure_time.split()), '%I:%M %p').time()
            except ValueError:
                continue
            leaves = datetime.combine(departure, clock)
            if leaves < window[0] or leaves > window[1]:
                continue
        schedules.append({
            'legs': legs,
            'duration': route.get('duration'),
            'formatted_duration': route.get('formatted_duration'),
        })
    return schedules
