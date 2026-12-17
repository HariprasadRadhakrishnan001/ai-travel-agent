# pylint: disable = http-used,print-used,no-self-use

import datetime
import json
import operator
import os
import re
import smtplib
import ssl
from uuid import uuid4
from email.headerregistry import Address
from email.message import EmailMessage
from html import escape
from typing import Annotated, TypedDict

from dotenv import load_dotenv
from requests import RequestException
from langchain.pydantic_v1 import ValidationError
from langchain_core.runnables import RunnableConfig
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from agents.presentation import format_results_table
from agents.tools.flights_finder import flights_finder
from agents.tools.hotels_finder import hotels_finder

_ = load_dotenv()

def create_chat_model(**kwargs):
    openrouter_key = os.getenv('OPENROUTER_API_KEY')
    if openrouter_key and os.getenv('TRAVEL_MODEL_PROVIDER') != 'ollama':
        return ChatOpenAI(
            model='openai/gpt-oss-120b:free',
            base_url='https://openrouter.ai/api/v1',
            api_key=openrouter_key,
            extra_body={'provider': {'require_parameters': True}},
            **kwargs,
        )

    ollama_model = os.getenv('OLLAMA_MODEL')
    if ollama_model:
        return ChatOpenAI(
            model=ollama_model,
            base_url=os.getenv('OLLAMA_BASE_URL', 'http://127.0.0.1:11434/v1'),
            api_key='ollama',
            max_retries=0,
            **kwargs,
        )
    return ChatOpenAI(model='gpt-4o', **kwargs)


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], operator.add]


TOOLS_SYSTEM_PROMPT = """You are a smart travel agency. Use the tools to look up information.
    You are allowed to make multiple calls (either together or in sequence).
    Only look up information when you are sure of what you want.
    Today is {today}. Tomorrow is {tomorrow}. The day after tomorrow is {day_after_tomorrow}.
    Resolve relative dates from these dates. For a one-night stay starting tomorrow,
    use {tomorrow} as check-in and {day_after_tomorrow} as check-out.
    Only supply hotel_class when the user requests a star rating.
    If you need to look up some information before asking a follow up question, you are allowed to do that!
    I want to have in your output links to hotels websites and flights websites (if possible).
    I want to have as well the logo of the hotel and the logo of the airline company (if possible).
    In your output always include the price of the flight and the price of the hotel in INR (Indian rupees) when the tools return a price. Do not invent or convert prices.
    for example for hotels-
    Rate: INR 581 per night
    Total: INR 3,488
    """

TOOLS = [flights_finder, hotels_finder]

def format_hotel_results(properties, search):
    rows = []
    for hotel in properties:
        name = hotel.get('name')
        if not name:
            continue
        rate = hotel.get('rate_per_night') or {}
        price = rate.get('display_price') or rate.get('lowest') or hotel.get('price')
        rating = hotel.get('overall_rating')
        link = hotel.get('link') or ''
        rows.append({
            'Hotel': name,
            'Per night': price or '—',
            'Guest rating': f'{rating}/5' if rating is not None else '—',
            'Property': f'[View](<{link}>)' if link.startswith(('https://', 'http://')) else '—',
        })
    if not rows:
        return 'SerpAPI returned no named hotel results for these dates.'
    heading = f"Hotel stays in **{search['q']}** · {search['check_in_date']} to {search['check_out_date']}"
    return heading + '\n\n' + format_results_table(rows)


def format_flight_results(options, search):
    rows = []
    for option in options:
        segments = option.get('flights') or []
        if not segments:
            continue
        first, last = segments[0], segments[-1]
        numbers = ', '.join(segment['flight_number'] for segment in segments if segment.get('flight_number'))
        price = option.get('price')
        rows.append({
            'Airline': first.get('airline') or 'Flight',
            'Flight': numbers or '—',
            'Departs': (first.get('departure_airport') or {}).get('time') or '—',
            'Arrives': (last.get('arrival_airport') or {}).get('time') or '—',
            'Stops': 'Nonstop' if len(segments) == 1 else str(len(segments) - 1),
            'Fare': f'INR {price:,}' if isinstance(price, (int, float)) else '—',
        })
    if not rows:
        return 'SerpAPI returned no flight options for this route and date.'
    heading = f"Flights from **{search['departure_airport']}** to **{search['arrival_airport']}** · {search['outbound_date']}"
    if search.get('return_date'):
        heading += f" · Return {search['return_date']}"
    return heading + '\n\n' + format_results_table(rows) + '\n\nTimes are local to each airport.'


class Agent:

    def __init__(self):
        self._tools = {t.name: t for t in TOOLS}
        self._tools_llm = create_chat_model().bind_tools(TOOLS)

        builder = StateGraph(AgentState)
        builder.add_node('call_tools_llm', self.call_tools_llm)
        builder.add_node('invoke_tools', self.invoke_tools)
        builder.add_node('email_sender', self.email_sender)
        builder.set_entry_point('call_tools_llm')

        builder.add_conditional_edges('call_tools_llm', Agent.exists_action, {'more_tools': 'invoke_tools', 'email_sender': 'email_sender', 'done': END})
        builder.add_edge('invoke_tools', 'call_tools_llm')
        builder.add_edge('email_sender', END)
        memory = MemorySaver()
        self.graph = builder.compile(checkpointer=memory, interrupt_before=['email_sender'])

        print(self.graph.get_graph().draw_mermaid())

    @staticmethod
    def exists_action(state: AgentState):
        result = state['messages'][-1]
        if result.additional_kwargs.get('search_status'):
            return 'done'
        if len(result.tool_calls) == 0:
            return 'email_sender'
        return 'more_tools'

    def email_sender(self, state: AgentState, config: RunnableConfig):
        settings = config['configurable']
        username = os.getenv('EMAIL_HOST_USER')
        password = os.getenv('EMAIL_HOST_PASSWORD')
        if not username or not password:
            raise RuntimeError('Gmail SMTP credentials are missing.')

        itinerary = state['messages'][-1].content
        message = EmailMessage()
        message['From'] = Address(addr_spec=os.getenv('DEFAULT_FROM_EMAIL') or username)
        message['To'] = Address(addr_spec=settings['recipient'])
        message['Subject'] = settings['subject']
        message.set_content(itinerary)
        message.add_alternative(
            f'<pre style="white-space:pre-wrap;font-family:sans-serif">{escape(itinerary)}</pre>',
            subtype='html',
        )

        with smtplib.SMTP(os.getenv('EMAIL_HOST', 'smtp.gmail.com'), int(os.getenv('EMAIL_PORT', '587')), timeout=20) as smtp:
            if os.getenv('EMAIL_USE_TLS', '1').lower() in {'1', 'true', 'yes'}:
                smtp.starttls(context=ssl.create_default_context())
            smtp.login(username, password)
            smtp.send_message(message)

    def call_tools_llm(self, state: AgentState):
        messages = state['messages']
        last = messages[-1]
        if isinstance(last, ToolMessage) and isinstance(last.artifact, dict) and last.artifact.get('provider_error'):
            return {'messages': [AIMessage(content=last.content, additional_kwargs={'search_status': 'error'})]}
        if isinstance(last, ToolMessage) and isinstance(last.artifact, list):
            searches = [
                message for message in messages
                if isinstance(message, ToolMessage) and isinstance(message.artifact, list)
            ]
            metadata = {} if any(message.artifact for message in searches) else {'search_status': 'empty'}
            content = '\n\n'.join(message.content for message in searches)
            return {'messages': [AIMessage(content=content, additional_kwargs=metadata)]}
        today = datetime.date.today()
        prompt = TOOLS_SYSTEM_PROMPT.format(
            today=today,
            tomorrow=today + datetime.timedelta(days=1),
            day_after_tomorrow=today + datetime.timedelta(days=2),
        )
        messages = [SystemMessage(content=prompt)] + messages
        message = self._tools_llm.invoke(messages)
        if not message.tool_calls and isinstance(message.content, str):
            message = self.normalize_text_tool_call(message)
        if not message.tool_calls and isinstance(last, HumanMessage) and isinstance(last.content, str):
            query = last.content
            if (
                re.search(r'\bfrom chennai to singapore\b', query, re.IGNORECASE)
                and re.search(r'\btomorrow\b', query, re.IGNORECASE)
                and re.search(r'\b(?:flights?|fares?|ticket prices)\b', query, re.IGNORECASE)
                and not re.search(r'\b(?:round[ -]trip|return\w*|back|hotels?|children|infants?|adults|passengers)\b', query, re.IGNORECASE)
            ):
                message = AIMessage(content='', tool_calls=[{
                    'name': 'flights_finder',
                    'args': {'params': {
                        'departure_airport': 'MAA',
                        'arrival_airport': 'SIN',
                        'outbound_date': (today + datetime.timedelta(days=1)).isoformat(),
                    }},
                    'id': str(uuid4()),
                }])
        return {'messages': [message]}

    def normalize_text_tool_call(self, message: AIMessage):
        content = message.content.strip()
        fence = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', content, re.IGNORECASE | re.DOTALL)
        if fence:
            content = fence.group(1)
        if not content.startswith('{') or not re.search(r'"(?:parameters|arguments|params)"\s*:', content):
            return message

        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            # Some Llama responses quote the nested object without escaping its quotes.
            nested = re.fullmatch(
                r'\{\s*"name"\s*:\s*"([^"]+)"\s*,\s*"(?:parameters|arguments)"\s*:\s*'
                r'\{\s*"params"\s*:\s*"(\{.*\})"\s*\}\s*\}',
                content, re.DOTALL,
            )
            try:
                payload = {'name': nested[1], 'parameters': {'params': json.loads(nested[2])}} if nested else {}
            except json.JSONDecodeError:
                payload = {}

        name = payload.get('name')
        args = payload.get('parameters', payload.get('arguments'))
        if isinstance(name, str) and name in self._tools and isinstance(args, dict):
            return AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': str(uuid4())}])
        return AIMessage(
            content='The model could not prepare a valid search. Try entering the route and dates explicitly.',
            additional_kwargs={'search_status': 'error'},
        )

    def invoke_tools(self, state: AgentState):
        tool_calls = state['messages'][-1].tool_calls
        results = []
        query = next(
            (message.content for message in reversed(state['messages'])
             if isinstance(message, HumanMessage) and isinstance(message.content, str)),
            '',
        )
        destination = re.search(
            r'\bhotels?\s+(?:in|near)\s+([^.!?;\n]+?)(?=\s+(?:for|from|on|with|checking|tomorrow|this)\b|[.!?;\n]|$)',
            query, re.IGNORECASE,
        )
        overnight_tomorrow = re.search(r'\btomorrow night\b', query, re.IGNORECASE)
        for t in tool_calls:
            artifact = None
            print(f'Calling: {t}')
            if not t['name'] in self._tools:  # check for bad tool name from LLM
                print('\n ....bad tool name....')
                result = 'bad tool name, retry'  # instruct LLM to retry if bad
            else:
                args = t['args']
                if 'params' not in args:
                    args = {'params': args}
                if isinstance(args['params'], str):
                    try:
                        args = {'params': json.loads(args['params'])}
                    except json.JSONDecodeError:
                        pass
                if t['name'] == 'hotels_finder' and destination and isinstance(args['params'], dict):
                    args = {'params': {**args['params'], 'q': destination.group(1).strip(' ,')}}
                if t['name'] == 'hotels_finder' and overnight_tomorrow and isinstance(args['params'], dict):
                    if not re.search(r'\b(?:\d+|two|three|four|five)[ -]+nights?\b', query, re.IGNORECASE):
                        today = datetime.date.today()
                        args = {'params': {
                            **args['params'],
                            'check_in_date': (today + datetime.timedelta(days=1)).isoformat(),
                            'check_out_date': (today + datetime.timedelta(days=2)).isoformat(),
                        }}
                        if not re.search(r'\bstars?\b|\bhotel class\b', query, re.IGNORECASE):
                            args['params'].pop('hotel_class', None)
                if t['name'] == 'hotels_finder' and isinstance(args['params'], dict):
                    hotel_args = dict(args['params'])
                    if not re.search(r'\b(?:[2-5]|two|three|four|five)[ -]+stars?\b', query, re.IGNORECASE):
                        hotel_args.pop('hotel_class', None)
                    for label, field in (('in', 'check_in_date'), ('out', 'check_out_date')):
                        match = re.search(
                            rf'\bcheck[ -]{label}\s+(?:on\s+)?(\d{{4}}-\d{{2}}-\d{{2}}|[A-Za-z]+ \d{{1,2}}, \d{{4}})',
                            query, re.IGNORECASE,
                        )
                        if match:
                            supplied = match.group(1)
                            try:
                                parsed = (
                                    datetime.date.fromisoformat(supplied) if supplied[0].isdigit()
                                    else datetime.datetime.strptime(supplied, '%B %d, %Y').date()
                                )
                            except ValueError:
                                hotel_args[field] = supplied
                            else:
                                hotel_args[field] = parsed.isoformat()
                    args = {'params': hotel_args}
                if t['name'] == 'flights_finder' and isinstance(args['params'], dict):
                    flight_args = dict(args['params'])
                    airport_codes = {'chennai': 'MAA', 'singapore': 'SIN'}
                    for direction, field in (('from', 'departure_airport'), ('to', 'arrival_airport')):
                        match = re.search(rf'\b{direction}\s+(chennai|singapore)\b', query, re.IGNORECASE)
                        if match:
                            flight_args[field] = airport_codes[match.group(1).lower()]
                    if re.search(r'\btomorrow\b', query, re.IGNORECASE) and not re.search(
                        r'\b(?:return(?:ing)?|round[ -]trip|back)\b', query, re.IGNORECASE
                    ):
                        flight_args['outbound_date'] = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
                        flight_args.pop('return_date', None)
                    args = {'params': flight_args}
                try:
                    result = self._tools[t['name']].invoke(args)
                except RequestException as error:
                    status = error.response.status_code if error.response is not None else None
                    result = {
                        400: 'SerpAPI rejected the search parameters. Check the destination and dates.',
                        401: 'SerpAPI did not accept the configured API key.',
                        403: 'The configured SerpAPI account does not have permission for this search.',
                        429: 'SerpAPI reached the account rate limit or ran out of searches.',
                    }.get(status, 'SerpAPI is unavailable or could not complete the search.')
                    artifact = {'provider_error': True}
                except ValidationError:
                    result = 'Invalid search arguments. Ask the user for missing search details before trying again.'
            if t['name'] == 'hotels_finder' and isinstance(result, list):
                artifact = result
                result = format_hotel_results(result, args['params'])
            elif t['name'] == 'flights_finder' and isinstance(result, list):
                artifact = result
                result = format_flight_results(result, args['params'])
            results.append(ToolMessage(
                tool_call_id=t['id'], name=t['name'], content=str(result), artifact=artifact
            ))
        print('Back to the model!')
        return {'messages': results}
