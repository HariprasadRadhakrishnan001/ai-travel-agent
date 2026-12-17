# pylint: disable = invalid-name
from datetime import date, timedelta
from pathlib import Path
import smtplib
import re
import uuid
from urllib.parse import urlsplit

import streamlit as st
import streamlit.components.v1 as components
from requests import RequestException
from langchain_core.messages import HumanMessage, SystemMessage

from agents.agent import Agent, create_chat_model
from agents.presentation import format_results_table
from agents.tools.ground_transport import (
    INDIAN_RAIL_CITIES, parse_ground_query, search_ground_transport, search_indian_train_schedules,
)
from agents.tools.rail_availability import (
    STATION_ALIASES, check_train_availability, is_train_availability_query, parse_availability_query,
)


def send_email(receiver_email, subject, thread_id):
    config = {'configurable': {
        'thread_id': thread_id,
        'recipient': receiver_email,
        'subject': subject,
    }}
    try:
        with st.spinner('Sending itinerary...'):
            st.session_state.agent.graph.invoke(None, config=config)
    except ValueError:
        st.error('Enter a valid recipient email address and subject.')
    except smtplib.SMTPAuthenticationError:
        st.error('Gmail rejected the SMTP login. Check the configured email address and app password.')
    except (OSError, RuntimeError):
        st.error('The email could not be sent. Check the Gmail SMTP settings and try again.')
    else:
        st.session_state.email_sent = True
        st.session_state.pop('thread_id', None)
        st.rerun()


def initialize_agent():
    if 'agent' not in st.session_state:
        st.session_state.agent = Agent()


APP_DIRECTORY = Path(__file__).resolve().parent
QUERY_COMPONENT = components.declare_component('travel_query', path=str(APP_DIRECTORY / 'travel_input'))
QUERY_KEY = 'travel_query_input'
RECENT_SEARCH_LIMIT = 5


def render_hero():
    st.markdown(
        f'''
        <style>
        [data-testid="stAppViewContainer"] {{
            background: #000;
        }}
        [data-testid="stHeader"] {{ background: transparent; }}
        [data-testid="stMainBlockContainer"] {{
            max-width: 58rem;
            padding-top: clamp(2.5rem, 6vw, 4.5rem);
            padding-bottom: 3rem;
        }}
        .travel-hero {{
            align-content: center;
            background-color: #123b3c;
            background-image: linear-gradient(90deg, #092d30f5 0%, #123b3cbd 45%, #123b3c14 100%), url("app/static/marina-bay.png");
            background-position: center, center 52%;
            background-size: cover;
            border-radius: 1.5rem;
            box-sizing: border-box;
            display: grid;
            min-height: clamp(14rem, 28vw, 20rem);
            margin-bottom: clamp(1.25rem, 4vw, 2rem);
            overflow: hidden;
            padding: clamp(1.4rem, 5vw, 3.5rem);
        }}
        .travel-hero h1 {{
            color: #fff;
            font-size: clamp(2rem, 6vw, 3.6rem);
            letter-spacing: -.045em;
            line-height: 1.08;
            margin: 0 0 .75rem;
            padding: 0;
        }}
        .travel-hero p {{
            color: #e2f5f1;
            font-size: 1rem;
            margin: 0;
            max-width: 23rem;
        }}
        [data-testid="stForm"] {{
            background: #111;
            border: 1px solid #363636;
            border-radius: 1rem;
            padding: clamp(.9rem, 3vw, 1.5rem);
        }}
        @media (max-width: 600px) {{
            [data-testid="stMainBlockContainer"] {{ padding-inline: 1rem; }}
            .travel-hero {{ border-radius: 1rem; background-position: center, 62% center; }}
        }}
        </style>
        <div class="travel-hero">
            <h1>AI Travel Agent</h1>
            <p>Compare flights and hotels with prices in Indian rupees.</p>
        </div>
        ''',
        unsafe_allow_html=True,
    )
def rewrite_ground_query(query, mode):
    instructions = (
        f'Rewrite this {mode.lower()} search as one clear sentence. '
        'Correct misspelled station names and joined words. Use the phrase from ORIGIN to DESTINATION. '
        'Keep the requested date, times, train number, class, and what the user wants to check. '
        'Use official spellings, such as Mayiladuthurai and Tambaram. Keep station codes if present. '
        'Return only the rewritten sentence, without JSON or Markdown.'
    )
    response = create_chat_model(temperature=0, max_tokens=120, request_timeout=240).invoke([
        SystemMessage(content=instructions),
        HumanMessage(content=query),
    ])
    if not isinstance(response.content, str) or not response.content.strip():
        raise ValueError('The model could not interpret the route. Enter the departure and arrival stations.')
    return ' '.join(response.content.split())


def process_query(user_input):
    st.session_state.pop('email_sent', None)
    st.session_state.pop('travel_info', None)
    st.session_state.pop('thread_id', None)
    user_input = user_input.strip()
    if is_train_availability_query(user_input):
        show_train_availability(user_input)
        return

    if re.search(r'\b(?:trains?|railway|rail travel|irctc|bus(?:es)?)\b', user_input, re.IGNORECASE):
        mode = 'Bus' if re.search(r'\bbus(?:es)?\b', user_input, re.IGNORECASE) else 'Train'
        try:
            origin, destination, departure, window = parse_ground_query(user_input, rail=mode == 'Train')
        except ValueError as error:
            try:
                rewritten = rewrite_ground_query(user_input, mode)
                origin, destination, departure, window = parse_ground_query(
                    rewritten, rail=mode == 'Train', original=user_input,
                )
            except Exception:
                st.info(str(error))
                return
        direct_only = bool(re.search(
            r'\b(?:only\s+(?:direct|nonstop)|(?:direct|nonstop)(?:\s+trains?)?\s+only|no\s+transfers?)\b',
            user_input,
            re.IGNORECASE,
        ))
        show_ground_results(origin, destination, departure, mode, window, direct_only=direct_only)
        return

    if user_input:
        try:
            thread_id = str(uuid.uuid4())
            st.session_state.thread_id = thread_id

            messages = [HumanMessage(content=user_input)]
            config = {'configurable': {'thread_id': thread_id}}

            result = st.session_state.agent.graph.invoke({'messages': messages}, config=config)

            answer = result['messages'][-1]
            status = answer.additional_kwargs.get('search_status')
            if status == 'error':
                st.error(answer.content)
            elif status == 'empty':
                st.info(answer.content)
            else:
                st.session_state.travel_info = answer.content

        except Exception:
            st.error('The travel search could not finish. Check your dates and try again.')
    else:
        st.error('Please enter a travel query.')


def show_train_availability(query):
    try:
        try:
            request = parse_availability_query(query)
            if any(
                station.casefold() not in STATION_ALIASES and not re.fullmatch(r'[A-Z][A-Z0-9]{0,5}', station)
                for station in request[:2]
            ):
                raise ValueError('Clarify the station names before searching.')
        except ValueError:
            try:
                rewritten = rewrite_ground_query(query, 'Train')
            except Exception:
                st.info('The model could not interpret the train request. Enter both stations and a travel date.')
                return
            request = parse_availability_query(rewritten, original=query)
        origin, destination, departure, class_code, number, window, include_fares = request
        origin, destination, rows, limited, alternative = check_train_availability(
            origin, destination, departure, class_code, number, window, include_fares,
            include_seats=bool(re.search(r"\b(?:availab\w*|seats?|berths?|wait[ -]?list\w*|rac)\b", query, re.IGNORECASE)),
        )
    except (ValueError, RuntimeError) as error:
        st.info(str(error))
        return

    st.subheader(f'Trains from {origin} to {destination}')
    st.caption(f'{departure:%d %b %Y} · {class_code} · General quota (GN) · RailRadar')
    if window:
        st.caption(f'Requested departures: {window[0]:%d %b, %H:%M} to {window[1]:%d %b, %H:%M}, local time.')
    if window and (alternative or not rows):
        st.info('RailRadar returned no direct trains in the requested departure window.')
    if alternative:
        st.markdown('### Nearest earlier direct train')
    if rows:
        has_fare = any(row.get('Fare', '').startswith('INR ') for row in rows)
        visible_rows = [
            {
                column: ('—' if column == 'Fare' and not value.startswith('INR ') else value)
                for column, value in row.items()
                if column != 'Availability' and (column != 'Fare' or has_fare)
            }
            for row in rows
        ]
        render_results_table(visible_rows)
        if include_fares and any(row.get('Fare') == 'RailRadar plan required' for row in rows):
            st.caption('RailRadar requires a paid plan for live fares. Check current fares on IRCTC.')
        elif include_fares and any(row.get('Fare') == 'Provider fare unavailable' for row in rows):
            st.caption('The provider did not return all requested fares. Check current fares on IRCTC.')
        st.caption('Times are from the published timetable. Confirm service for your travel date on IRCTC.')
        st.link_button('Check on IRCTC', 'https://www.irctc.co.in/nget/train-search')
    elif not window:
        st.info('RailRadar returned no direct trains for these stations.')
    if limited:
        st.caption('Showing the first five direct trains returned by RailRadar. Include a train number to check another.')


def render_email_form():
    with st.expander('Email this itinerary'):
        with st.form('email_form'):
            receiver_email = st.text_input('Recipient email', autocomplete='email')
            subject = st.text_input('Subject', 'Travel itinerary')
            submitted = st.form_submit_button('Send itinerary', use_container_width=True)

        if submitted:
            if receiver_email.strip() and subject.strip():
                send_email(receiver_email.strip(), subject.strip(), st.session_state.thread_id)
            else:
                st.error('Enter a recipient email and subject.')


def show_ground_results(origin, destination, departure, mode, window=None, *, direct_only=False):
    if departure < date.today():
        st.error('Choose today or a future departure date.')
        return
    if origin == destination:
        st.error('Choose different departure and arrival cities.')
        return
    if mode == 'Train' and {origin, destination} <= INDIAN_RAIL_CITIES:
        show_indian_train_schedules(origin, destination, departure, window, direct_only=direct_only)
        return
    if 'Mayiladuthurai' in {origin, destination}:
        st.info('Choose two Indian cities or two cities served by Omio for this train search.')
        return
    try:
        journeys, currency = search_ground_transport(
            origin, destination, departure, 'trains' if mode == 'Train' else 'buses', window
        )
    except RequestException:
        st.error('The Omio search could not be completed. Try again later.')
        return
    except RuntimeError as error:
        st.error(str(error))
        return

    if window:
        st.caption(f'Departure window: {window[0]:%d %b, %H:%M} to {window[1]:%d %b, %H:%M}, local time.')
    if not journeys:
        st.info(f'Omio returned no {mode.lower()} listings matching this search.')
        return

    st.subheader(f'{mode} options from {origin} to {destination}')
    if mode == 'Train':
        render_omio_train_results(journeys, currency, direct_only=direct_only)
        return
    rows = []
    for journey in journeys:
        start = journey.get('departure_station') or {}
        end = journey.get('arrival_station') or {}
        price = journey.get('price')
        link = journey.get('booking_link') or ''
        target = urlsplit(link)
        is_omio = target.scheme == 'https' and target.hostname and (
            target.hostname == 'omio.com' or target.hostname.endswith('.omio.com')
        )
        rows.append({
            'Operator': journey.get('company') or mode,
            'Departs': f"{start.get('time', '')} · {start.get('name', origin)}",
            'Arrives': f"{end.get('time', '')} · {end.get('name', destination)}",
            'Fare': f'{currency} {price:,.2f}' if isinstance(price, (int, float)) and currency else '—',
            'Booking': f'[View on Omio](<{link}>)' if is_omio else '—',
        })
    render_results_table(rows)


def render_results_table(rows):
    st.markdown(format_results_table(rows))


def fastest_transfer(routes, duration_field):
    ranked = [
        route for route in routes
        if isinstance(route.get(duration_field), (int, float)) and route[duration_field] > 0
    ]
    return min(ranked, key=lambda route: route[duration_field], default=None)


def render_omio_train_results(journeys, currency, *, direct_only):
    direct = [journey for journey in journeys if len(journey.get('segments') or []) == 1]
    transfers = [journey for journey in journeys if len(journey.get('segments') or []) > 1]
    st.markdown('### Direct trains')
    if direct:
        render_results_table([omio_train_row(journey, currency) for journey in direct[:8]])
    else:
        st.info('Omio returned no direct trains for this search.')
    fastest = None if direct_only else fastest_transfer(transfers, 'total_duration')
    if fastest:
        st.markdown('### Fastest train with a transfer')
        render_results_table([omio_train_row(fastest, currency)])
    for index, journey in enumerate(direct[:8] + ([fastest] if fastest else []), 1):
        link = journey.get('booking_link') or ''
        target = urlsplit(link)
        if target.scheme == 'https' and target.hostname and (
            target.hostname == 'omio.com' or target.hostname.endswith('.omio.com')
        ):
            st.link_button(f'View option {index} on Omio', link)


def omio_train_row(journey, currency):
    start = journey.get('departure_station') or {}
    end = journey.get('arrival_station') or {}
    price = journey.get('price')
    duration = journey.get('total_duration')
    return {
        'Operator': journey.get('company') or 'Train',
        'Departs': f"{start.get('time', '')} · {start.get('name', '')}",
        'Arrives': f"{end.get('time', '')} · {end.get('name', '')}",
        'Journey time': f'{duration} min' if duration else '—',
        'Fare': f'{currency} {price:,.2f}' if currency and isinstance(price, (int, float)) else '—',
    }


def indian_train_leg_row(leg):
    start = leg.get('start_stop') or {}
    end = leg.get('end_stop') or {}
    return {
        'Train': leg.get('title') or 'Train',
        'Departs': f"{start.get('time', '')} · {start.get('name', '')}",
        'Arrives': f"{end.get('time', '')} · {end.get('name', '')}",
    }


def show_indian_train_schedules(origin, destination, departure, window, *, direct_only=False):
    try:
        schedules = search_indian_train_schedules(origin, destination, departure, window)
    except RequestException:
        st.error('The train schedule search could not be completed. Try again later.')
        return
    except RuntimeError as error:
        st.error(str(error))
        return

    if not schedules:
        st.info('Google Maps returned no train schedules matching this route, date, and time.')
        return

    st.subheader(f'Train options from {origin} to {destination}')
    st.caption(f'Scheduled routes for {departure:%d %b %Y}, local time. Check IRCTC for fares and seat or waitlist status.')
    direct = [route for route in schedules if len(route['legs']) == 1]
    transfers = [route for route in schedules if len(route['legs']) > 1]
    st.markdown('### Direct trains')
    if direct:
        render_results_table([
            {**indian_train_leg_row(route['legs'][0]), 'Journey time': route.get('formatted_duration') or '—'}
            for route in direct[:8]
        ])
    else:
        st.info('Google Maps returned no direct trains for this search.')

    fastest = None if direct_only else fastest_transfer(transfers, 'duration')
    if fastest:
        st.markdown('### Fastest train with a transfer')
        duration = fastest.get('formatted_duration') or f"{round(fastest['duration'] / 60)} min"
        changes = len(fastest['legs']) - 1
        st.caption(f'{duration} total · {changes} train change(s)')
        render_results_table([indian_train_leg_row(leg) for leg in fastest['legs']])
    st.link_button('Check fares and seats on IRCTC', 'https://www.irctc.co.in/nget/train-search')


def main():
    st.set_page_config(page_title='AI Travel Agent', page_icon='✈️', initial_sidebar_state='collapsed')
    initialize_agent()
    render_hero()
    input_slot = st.container()
    submission = st.session_state.get(QUERY_KEY)
    completed_id = st.session_state.get('completed_query_id')
    if (
        isinstance(submission, dict)
        and isinstance(submission.get('id'), str)
        and submission['id'] != completed_id
        and isinstance(submission.get('question'), str)
    ):
        question = submission['question'].strip()
        completed_id = submission['id']
        st.session_state.completed_query_id = completed_id
        if question:
            recent = st.session_state.get('recent_searches', [])
            st.session_state.recent_searches = [
                question, *(item for item in recent if item.casefold() != question.casefold()),
            ][:RECENT_SEARCH_LIMIT]
        process_query(question)

    with input_slot:
        QUERY_COMPONENT(
            recent=st.session_state.get('recent_searches', []),
            completed_id=completed_id,
            key=QUERY_KEY,
        )

    if 'travel_info' in st.session_state:
        st.subheader('Travel information')
        st.markdown(st.session_state.travel_info)
        if st.session_state.get('email_sent'):
            st.success('Itinerary sent.')
        if 'thread_id' in st.session_state:
            render_email_form()



if __name__ == '__main__':
    main()
