import os
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import requests

from agents.tools.ground_transport import parse_departure_window

BASE_URL = 'https://api.railradar.in/v1'
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))
RESULT_LIMIT = 5
STATION_ALIASES = {
    'chennai': 'MS',
    'chennai egmore': 'MS',
    'chennai central': 'MAS',
    'thoothukudi': 'TN',
    'tuticorin': 'TN',
    'tirunelveli': 'TEN',
    'mayiladuthurai': 'MV',
    'mayiladuturai': 'MV',
    'tambaram': 'TBM',
}


def is_train_availability_query(query):
    return bool(
        re.search(r'\b(?:trains?|railway|rail|irctc)\b', query, re.IGNORECASE)
        and re.search(r'\b(?:availab\w*|seats?|berths?|wait[ -]?list\w*|rac|fares?|prices?|cost)\b', query, re.IGNORECASE)
        and not re.search(r'\b(?:flights?|buses|bus|hotels?)\b', query, re.IGNORECASE)
    )


def parse_availability_query(query, *, original=None):
    route = re.search(
        r'\bfrom\s+([A-Za-z][A-Za-z .-]*?)\s+to\s+([A-Za-z][A-Za-z .-]*?)'
        r'(?=\s+(?:for|on|today|tomorrow|in|with|class|quota|under|between|and|please|SL|3A|2A|1A|3E|CC|EC|2S)\b|[?,;\d]|\s*$)',
        query, re.IGNORECASE,
    )
    if not route:
        raise ValueError('Include departure and arrival stations, such as “from MS to TN”.')

    query = original if original is not None else query
    today = datetime.now(INDIA_TIME).date()
    explicit = re.search(r'\b\d{4}-\d{2}-\d{2}\b', query)
    if explicit:
        try:
            departure = date.fromisoformat(explicit[0])
        except ValueError as error:
            raise ValueError('Enter a valid travel date in YYYY-MM-DD format.') from error
    elif re.search(r'\btomorrow\b', query, re.IGNORECASE):
        departure = today + timedelta(days=1)
    elif re.search(r'\btoday\b', query, re.IGNORECASE):
        departure = today
    else:
        raise ValueError('Include a travel date, such as “tomorrow” or YYYY-MM-DD.')
    if departure < today:
        raise ValueError('Choose today or a future travel date.')
    if re.search(r'\b(?:tatkal|premium tatkal|ladies quota|senior citizen quota|TQ|PT|LD|SS)\b', query, re.IGNORECASE):
        raise ValueError('This availability lookup supports the General (GN) quota.')

    class_match = re.search(r'\b(?:SL|3A|2A|1A|3E|CC|EC|2S|sleeper)\b', query, re.IGNORECASE)
    class_code = class_match[0].upper() if class_match else 'SL'
    number = re.search(r'\b\d{5}\b', query)
    return (
        route[1].strip(' .'), route[2].strip(' .'), departure,
        'SL' if class_code == 'SLEEPER' else class_code, number[0] if number else None,
        parse_departure_window(query, departure), bool(re.search(r'\b(?:fares?|prices?|cost)\b', query, re.IGNORECASE)),
    )


class RailRadarPlanRequired(RuntimeError):
    pass


def rail_request(key, endpoint, **params):
    try:
        response = requests.get(
            f'{BASE_URL}/{endpoint}', params=params,
            headers={'Accept': 'application/json', 'Authorization': f'Bearer {key}'},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.HTTPError as error:
        code = error.response.status_code if error.response is not None else None
        if code == 403:
            try:
                problem = error.response.json().get('error')
            except (ValueError, AttributeError):
                problem = None
            if isinstance(problem, dict) and problem.get('code') == 'PLAN_UPGRADE_REQUIRED':
                raise RailRadarPlanRequired('The RailRadar plan does not include this endpoint.') from None
        if code in (401, 403):
            raise RuntimeError('RailRadar denied access. Check the API key and plan.') from None
        if code == 429:
            raise RuntimeError('RailRadar reached its request limit. Try again later.') from None
        if code == 404:
            raise RuntimeError('RailRadar could not find the requested station or train.') from None
        raise RuntimeError('RailRadar could not complete the lookup.') from None
    except (requests.RequestException, ValueError):
        raise RuntimeError('RailRadar could not complete the lookup.') from None
    if not isinstance(payload, dict) or payload.get('success') is not True or 'data' not in payload:
        raise RuntimeError('RailRadar returned an unexpected response.')
    return payload['data']


def station_code(key, station):
    if station.casefold() in STATION_ALIASES:
        return STATION_ALIASES[station.casefold()]
    if re.fullmatch(r'[A-Z][A-Z0-9]{0,5}', station):
        return station
    matches = rail_request(key, 'lookup/search/stations', q=station, limit=10)
    exact = [item for item in matches if item.get('name', '').casefold() == station.casefold()]
    candidates = exact or matches
    if len(candidates) != 1 or not candidates[0].get('code'):
        raise ValueError('The station name is ambiguous or unknown. Use its Indian Railways station code.')
    return candidates[0]['code']


def check_train_availability(
    origin, destination, departure, class_code, number=None, window=None,
    include_fares=False, *, include_seats=True,
):
    key = os.getenv('RAILRADAR_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set RAILRADAR_API_KEY in .env and restart Streamlit to use RailRadar.')
    origin, destination = station_code(key, origin), station_code(key, destination)
    if origin == destination:
        raise ValueError('Choose different departure and arrival stations.')

    route = f'trains/between/{quote(origin, safe="")}/{quote(destination, safe="")}'
    data = rail_request(key, route, date=departure.isoformat())
    trains = [
        item for item in (data.get('trains') or [])
        if re.fullmatch(r'\d{5}', str((item.get('train') or {}).get('number') or ''))
        and (not number or str(item['train']['number']) == number)
    ]

    alternative = False
    if window:
        start, end = window
        matching = []
        earlier = []
        for train in trains:
            clock = (train.get('from') or {}).get('departure') or ''
            try:
                leaves = datetime.combine(departure, datetime.strptime(clock, '%H:%M').time())
            except ValueError:
                continue
            if start <= leaves <= end:
                matching.append(train)
            elif leaves < start:
                earlier.append((leaves, train))
        alternative = not matching and bool(earlier)
        trains = [max(earlier, key=lambda pair: pair[0])[1]] if alternative else matching

    params = {
        'source': origin, 'destination': destination, 'journeyDate': departure.isoformat(),
        'classCode': class_code, 'quotaCode': 'GN',
    }
    rows = []
    seat_plan_blocked = False
    fare_plan_blocked = False
    for train in trains[:RESULT_LIMIT]:
        details = train['train']
        train_number = str(details['number'])
        row = {
            'Train number': train_number,
            'Train': details.get('name') or '—',
            'Departs': (train.get('from') or {}).get('departure') or '—',
            'Arrives': (train.get('to') or {}).get('arrival') or '—',
        }
        if include_seats and not seat_plan_blocked:
            try:
                seats = rail_request(key, f'trains/{train_number}/seats', **params)
                entry = next(
                    (item for item in seats.get('calendar', []) if item.get('date') == departure.isoformat()), {},
                )
                row['Availability'] = entry.get('status') or 'No status returned for this date'
            except RailRadarPlanRequired:
                seat_plan_blocked = True
                row['Availability'] = 'Provider feed unavailable'
            except RuntimeError:
                row['Availability'] = 'Provider feed unavailable'
        if include_fares and fare_plan_blocked:
            row['Fare'] = 'RailRadar plan required'
        elif include_fares:
            try:
                fare = rail_request(key, f'trains/{train_number}/fare', **params)
                total = (fare.get('breakdown') or {}).get('totalFare')
            except RailRadarPlanRequired:
                fare_plan_blocked = True
                row['Fare'] = 'RailRadar plan required'
            except RuntimeError:
                row['Fare'] = 'Provider fare unavailable'
            else:
                row['Fare'] = (
                    f'INR {total}' if re.fullmatch(r'\d+(?:\.\d{1,2})?', str(total))
                    else 'Provider fare unavailable'
                )
        rows.append(row)
    return origin, destination, rows, len(trains) > RESULT_LIMIT, alternative
