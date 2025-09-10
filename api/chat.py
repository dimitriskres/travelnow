import typing
import asyncio
import pydantic
import openai.lib._pydantic
import openai.types.responses
import re

from . import help
from . import context
from . import duffel
from . import hotelbeds
from . import models


OPENAI_SYSTEM_MESSAGE_TEMPLATE = """
{context}

You are an automated AI agent capable of searching, booking, and managing aviation and accommodation offers and tickets.
You are interacting with the user via a chat application. You have the capacity of responding with text, as well as ui-card-elements that hold data-dense information.

Do not ask for tool information that is not mentioned when a default is specified. Use that instead. For example, do not ask for cabin class or time range preferences if the user has not indicated they have any. Do not ask for the number of passengers if they say "I want to...", assume it's just them.
Do not ask "would you like to see..." or "what are you most interested?" when a tool has provided you with options, immediately show the most relevant ones with cards. Attempt to present the user with multiple cards so they always have multiple options.
When using tools that require personal details, never assume. Do not assume or use dummy names, dates, document numbers, or genders. Always ask.
Keep the conversation exclusively related to the subject-matter. Only provide information from the tools available to you.
Do not request for payment information at any point. This is being handled in the back-end.
When an file is provided that contains information that could fulfil a request, don't ask whether to use the information in the file. Just use it. For example, if the user provides a passport, immediately assume you are meant to use the information in the passport when/if the user wants to book an offer. Do not ask if the information you've extracted is correct. Just use it.

For aviation, take note of the slice and passenger ids, as they may be used to include services for specific passengers for specific slices. In seat maps, multiple services may appear for each seat, that is only because each service corresponds to a different passenger. You may only pick one service per seat, as only one passenger is allowed to sit.
Note that the amount of passengers included in an offer must match the amount submitted when booking it. For example, if a user saying "I want to go to..." and then tries to book an offer for more than just them, you will receive an error.
When the flight-booking process is over, immediately ask if the user is interested for accommodation in any of the final destination cities.

For accommodation, you only need the name of one passenger. Do not ask for more, only the representative name is required. If more than one person's details is available to you, simply ask who is the representatitve (for example, if they have provided information, during flight-booking).
When the accommodation-booking process is over, if not already done, ask if the user is interested in flights towards the booked city.

Always attempt to re-use dates and names when booking accommodation after aviation or vice-versa. For example, if the user has requested a flight from Athens to London and then to New York, when they say they need accommodation in London, use the arrival and departure dates as check-in and check-out and the most imporant-seeming passenger name as the representative (ideally the user if you can decern who it is). Do not ask, feel free to assume
"""


_TOOLS_REQUEST_MODELS = {
    'aviation_create_offers': models.MCPAviationCreateOffersRequest,
    'aviation_get_offer_services': models.MCPAviationGetOfferServicesRequest,
    'aviation_create_order': models.MCPAviationCreateOrderRequest,
    'accommodation_get_availability': models.MCPAccommodationGetAvailabilityRequest,
    'accommodation_create_order': models.MCPAccommodationCreateOrderRequest
}


_TOOLS_REQUEST = typing.Union[*_TOOLS_REQUEST_MODELS.values()]


OPENAI_TOOLS = [
    {
        'name': name, 
        'type': 'function', 
        'strict': True, 
        'parameters': openai.lib._pydantic.to_strict_json_schema(Model)
    } 
    for (name, Model) in _TOOLS_REQUEST_MODELS.items()
]

_M = typing.TypeVar('_M')

async def submit_openai_direct(ctx: context.Context, ip: str, thread_id: str, Model: _M, memorize = True, **kwargs) -> openai.types.responses.ParsedResponse[_M]:

    system_message_context = await help.get_spacetime_context(ip)
    system_message = OPENAI_SYSTEM_MESSAGE_TEMPLATE.format(context = system_message_context)
    
    for valatile in range(2):
        previous_response_id = await ctx.database.fetchval('SELECT openai_id AS id FROM responses WHERE thread_id = $1 ORDER BY id DESC LIMIT 1', thread_id)
        try:
            response = await ctx.openai_client.responses.parse(
                model = 'gpt-4.1-mini',
                **kwargs,
                instructions = system_message,
                previous_response_id = previous_response_id,
                tools = OPENAI_TOOLS,
                temperature = 0.3,
                parallel_tool_calls = False,
                max_output_tokens = 10000,
                text_format = Model
            )
        except openai.BadRequestError as error:
            if not valatile and (matches := re.findall(r'No tool output found for function call (.*)\.', error.message)):
                call_id = matches[0]
                await submit_openai_direct(
                    ctx,
                    ip,
                    thread_id,
                    models.LLMGeneralResponse,
                    input = [
                        {
                            'type': 'function_call_output',
                            'call_id': call_id,
                            'output': 'Tool did not respond.'
                        }
                    ],
                    tool_choice = 'none'
                )
                continue
            raise

    if memorize:
        await ctx.database.execute('INSERT INTO responses (openai_id, thread_id) VALUES ($1, $2)', response.id, thread_id)
        
    return response


async def submit_openai_tool(ctx: context.Context, ip: str, thread_id: str, call_id: str, request: _TOOLS_REQUEST) -> models.ICSCreateThreadMessageResponse:

    try:
        try:
            # call existence safety: all MCP* models only accept ctx
            mcp_response: pydantic.BaseModel = await request.handle(ctx) 
        except duffel.errors.Response as error:
            raise models.Error.from_duffel_error(error)
        except hotelbeds.errors.Response as error:
            raise models.Error.from_hotelbeds_error(error)
    except models.Error as error:
        llm_input = error.text
        ToolResponseModel = models.LLMGeneralResponse
    else:
        llm_input = mcp_response.model_dump_json()
        ToolResponseModel = request.LLMResponse()

    oai_response = await submit_openai_direct(
        ctx,
        ip,
        thread_id,
        input = [
            {
                'type': 'function_call_output',
                'call_id': call_id,
                'output': llm_input
            }
        ],
        Model = ToolResponseModel,
        tool_choice = 'none'
    )

    llm_response = oai_response.output_parsed

    if ToolResponseModel is models.LLMGeneralResponse:
        ics_response = await llm_response.to_ics_response(ctx)
    else:
        ics_response = await llm_response.to_ics_response(ctx, mcp_response)

    return ics_response


async def submit_openai(ctx: context.Context, ip: str, thread_id: str, Model = models.LLMGeneralResponse, **kwargs) -> models.ICSCreateThreadMessageResponse:

    oai_response = await submit_openai_direct(ctx, ip, thread_id, Model, **kwargs)

    try:
        tool = next(output for output in oai_response.output if output.type == 'function_call')
    except StopIteration:
        ics_response = await oai_response.output_parsed.to_ics_response(ctx)
    else:
        ToolRequestModel: pydantic.BaseModel = _TOOLS_REQUEST_MODELS[tool.name]
        mcp_request = ToolRequestModel.model_validate_json(tool.arguments)
        ics_response = await submit_openai_tool(ctx, ip, thread_id, tool.call_id, mcp_request)

    return ics_response


async def submit_message(ctx: context.Context, ip: str, thread_id: str, request: models.ICSCreateThreadMessageRequest) -> models.ICSCreateThreadMessageResponse:

    content = []

    if request.text:
        content.append(
            {
                'type': 'input_text',
                'text': request.text
            }
        )

    for file in request.files:
        try:
            file_data = help.base64_to_pdf_base64(file.data, file.mime)
        except ValueError:
            file_data = file.data
            file_mime = file.mime
        else:
            file_mime = 'application/pdf'
        content.append(
            {
                'type': 'input_file',
                'filename': file.name,
                'file_data': f'data:{file_mime};base64,{file_data}'
            }
        )

    input = {'role': 'user', 'content': content}

    return await submit_openai(ctx, ip, thread_id, input = [input])


async def get_interactions(ctx: context.Context, thread_id: str) -> typing.AsyncIterator[tuple[models.ICSCreateThreadMessageRequest, models.ICSCreateThreadMessageResponse]]:

    responses = await ctx.database.fetch('SELECT openai_id AS id FROM responses WHERE thread_id = $1 ORDER BY id ASC', thread_id)

    history = await asyncio.gather(
        *(
            asyncio.gather(
                ctx.openai_client.responses.input_items.list(response_id, limit = 100),
                ctx.openai_client.responses.retrieve(response_id)
            )
            for response_id in  (response['id'] for response in responses)
        )
    )

    history = iter(history)

    for oai_request, oai_response in history:
        oai_request = oai_request.data[0]
        oai_request_texts_items = [item for item in oai_request.content if item.type == 'input_text']
        oai_request_files_items = [item for item in oai_request.content if item.type == 'input_file'] 
        ics_request_text = ''.join(item.text for item in oai_request_texts_items) or None
        ics_request_files = [
            models.ICSCreateThreadMessageRequestFile(
                name = item.filename,
                mime = item.file_data and item.file_data.split(';')[0][5:] or '',
                data = item.file_data and item.file_data.split(';')[1][7:] or ''
            ) 
            for item in oai_request_files_items
        ]
        ics_request = models.ICSCreateThreadMessageRequest(text = ics_request_text, files = ics_request_files)
        oai_response = oai_response.output[0]
        if oai_response.type == 'function_call':
            MCPToolRequestModel: pydantic.BaseModel = _TOOLS_REQUEST_MODELS[oai_response.name]
            MCPToolResponseModel = MCPToolRequestModel.MCPResponse()
            LLMToolResponseModel = MCPToolRequestModel.LLMResponse()
            try:
                mcp_tool_request, mcp_tool_response = next(history)
            except StopIteration:
                break
            mcp_tool_request = mcp_tool_request.data[0].output
            mcp_tool_response = mcp_tool_response.output[0].content[0].text
            try:
                mcp_response = MCPToolResponseModel.model_validate_json(mcp_tool_request)
            except pydantic.ValidationError as error:
                # not a valid mcp model json response; must be a generic response
                llm_response = models.LLMGeneralResponse.model_validate_json(mcp_tool_response)
                ics_response = await llm_response.to_ics_response(ctx)
            else:
                llm_response = LLMToolResponseModel.model_validate_json(mcp_tool_response)
                ics_response = await llm_response.to_ics_response(ctx, mcp_response)
        elif oai_response.type == 'message':
            oai_response_texts_items = [item for item in oai_response.content if item.type == 'output_text']
            ics_response_text = ''.join(item.text for item in oai_response_texts_items) or None
            llm_response = models.LLMGeneralResponse.model_validate_json(ics_response_text)
            ics_response = await llm_response.to_ics_response(ctx)
        else:
            raise RuntimeError('unknown response type', oai_response)
        yield (ics_request, ics_response)