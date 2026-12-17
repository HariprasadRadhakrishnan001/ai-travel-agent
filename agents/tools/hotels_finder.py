import os
import re
from datetime import date
from typing import Optional

import serpapi
from langchain.pydantic_v1 import BaseModel, Field
from langchain_core.tools import tool

# from pydantic import BaseModel, Field


class HotelsInput(BaseModel):
    q: str = Field(description='Location of the hotel')
    check_in_date: str = Field(description='Check-in date. The format is YYYY-MM-DD. e.g. 2024-06-22')
    check_out_date: str = Field(description='Check-out date. The format is YYYY-MM-DD. e.g. 2024-06-28')
    sort_by: Optional[str] = Field(None, description='Optional sort code: 3 for lowest price, 8 for highest rating, or 13 for most reviewed.')
    adults: Optional[int] = Field(1, ge=1, description='Number of adults.')
    children: Optional[int] = Field(0, ge=0, description='Number of children.')
    children_ages: Optional[list[int]] = Field(None, description='One age from 1 to 17 per child.')
    hotel_class: Optional[str] = Field(None, description='Optional star filters: 2, 3, 4, or 5, separated by commas for multiple classes.')


class HotelsInputSchema(BaseModel):
    params: HotelsInput


@tool(args_schema=HotelsInputSchema)
def hotels_finder(params: HotelsInput):
    '''
    Find hotels using the Google Hotels engine.

    Returns:
        dict: Hotel search results.
    '''

    try:
        check_in = date.fromisoformat(params.check_in_date)
        check_out = date.fromisoformat(params.check_out_date)
    except ValueError:
        return 'Use valid hotel dates in YYYY-MM-DD format.'
    today = date.today()
    if check_in < today or check_out <= check_in:
        return f'Invalid hotel dates. Today is {today}. Check-in must be today or later and check-out must follow check-in.'

    query = params.q.strip()
    if not query:
        return 'Enter a hotel destination.'
    key = os.getenv('SERPAPI_API_KEY')
    if not key:
        return 'Set SERPAPI_API_KEY in the project configuration before searching.'

    children = params.children or 0
    ages = params.children_ages or []
    if len(ages) != children or any(not 1 <= age <= 17 for age in ages):
        return 'Ask for one age from 1 to 17 for each child before searching.'

    request_params = {
        'api_key': key,
        'engine': 'google_hotels',
        'hl': 'en',
        'gl': 'us',
        'q': query,
        'check_in_date': check_in.isoformat(),
        'check_out_date': check_out.isoformat(),
        'currency': 'INR',
        'adults': params.adults or 1,
        'children': children,
    }
    if ages:
        request_params['children_ages'] = ','.join(map(str, ages))
    if params.sort_by in {'3', '8', '13'}:
        request_params['sort_by'] = params.sort_by
    if params.hotel_class and re.fullmatch(r'[2-5](?:,[2-5])*', params.hotel_class):
        request_params['hotel_class'] = params.hotel_class

    results = serpapi.search(request_params).data
    if results.get('search_metadata', {}).get('status') == 'Error':
        return 'SerpAPI could not complete the hotel search. Try again later.'
    return results.get('properties', [])[:5]
