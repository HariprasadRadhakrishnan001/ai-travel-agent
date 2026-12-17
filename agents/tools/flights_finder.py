import os
import re
from datetime import date
from typing import Optional

# from pydantic import BaseModel, Field
import serpapi
from langchain.pydantic_v1 import BaseModel, Field
from langchain_core.tools import tool


class FlightsInput(BaseModel):
    departure_airport: Optional[str] = Field(description='Departure airport code (IATA)')
    arrival_airport: Optional[str] = Field(description='Arrival airport code (IATA)')
    outbound_date: Optional[str] = Field(description='Parameter defines the outbound date. The format is YYYY-MM-DD. e.g. 2024-06-22')
    return_date: Optional[str] = Field(None, description='Return date in YYYY-MM-DD. Omit for one-way trips.')
    adults: Optional[int] = Field(1, description='Parameter defines the number of adults. Default to 1.')
    children: Optional[int] = Field(0, description='Parameter defines the number of children. Default to 0.')
    infants_in_seat: Optional[int] = Field(0, description='Parameter defines the number of infants in seat. Default to 0.')
    infants_on_lap: Optional[int] = Field(0, description='Parameter defines the number of infants on lap. Default to 0.')


class FlightsInputSchema(BaseModel):
    params: FlightsInput


@tool(args_schema=FlightsInputSchema)
def flights_finder(params: FlightsInput):
    '''
    Find flights using the Google Flights engine.

    Returns:
        dict: Flight search results.
    '''

    departure = (params.departure_airport or '').strip().upper()
    arrival = (params.arrival_airport or '').strip().upper()
    if not all(re.fullmatch(r'[A-Z]{3}(?:,[A-Z]{3})*', code) for code in (departure, arrival)):
        return 'Provide valid three-letter IATA codes for both airports.'
    try:
        outbound = date.fromisoformat(params.outbound_date or '')
        inbound = date.fromisoformat(params.return_date) if params.return_date else None
    except ValueError:
        return 'Use valid flight dates in YYYY-MM-DD format.'
    if outbound < date.today() or (inbound and inbound < outbound):
        return 'The departure must be today or later, and the return cannot precede the departure.'
    key = os.getenv('SERPAPI_API_KEY')
    if not key:
        return 'Set SERPAPI_API_KEY in the project configuration before searching.'

    request_params = {
        'api_key': key,
        'engine': 'google_flights',
        'hl': 'en',
        'gl': 'in',
        'departure_id': departure,
        'arrival_id': arrival,
        'outbound_date': outbound.isoformat(),
        'type': 1 if inbound else 2,
        'currency': 'INR',
        'adults': params.adults or 1,
        'infants_in_seat': params.infants_in_seat or 0,
        'infants_on_lap': params.infants_on_lap or 0,
        'children': params.children or 0,
    }
    if inbound:
        request_params['return_date'] = inbound.isoformat()

    results = serpapi.search(request_params).data
    options = (results.get('best_flights') or []) + (results.get('other_flights') or [])
    return options[:5]
