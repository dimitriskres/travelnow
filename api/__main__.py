import fastapi
import fastmcp
import contextlib
import functools
import asyncpg
import openai
import fastapi.middleware.cors
import fastapi.staticfiles

from . import help
from . import duffel
from . import hotelbeds
from . import context
from . import models

ctx: context.Context = None

@contextlib.asynccontextmanager
async def app_lifespan(app: fastapi.FastAPI):

    duffel_token = '...'
    duffel_client = duffel.Client(token = duffel_token)

    hotelbeds_token = '...'
    hotelbeds_secret = '...'
    hotelbeds_client = hotelbeds.Client(token = hotelbeds_token, secret = hotelbeds_secret)
    
    database_str = 'postgresql://postgres:postgres@localhost:5432/travelnow?sslmode=disable'
    database: asyncpg.Connection = await asyncpg.create_pool(database_str)

    openai_token = '...'
    openai_client = openai.AsyncClient(api_key = openai_token)

    global ctx

    ctx = context.Context(duffel_client, hotelbeds_client, database, openai_client)

    yield

    await duffel_client.close()

api_router = fastapi.APIRouter(prefix = '/api')

def fault(function):

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
    
        try:
            try:
                result = await function(*args, **kwargs)
            except duffel.errors.Response as error:
                raise models.Error.from_duffel_error(error)
            except hotelbeds.errors.Response as error:
                raise models.Error.from_hotelbeds_error(error)
        except models.Error as error:
            raise fastapi.HTTPException(status_code = 400, detail = error.text)
            
        return result
    
    return wrapper

@api_router.post('/aviation/offers')
@fault
async def api_aviation_create_offers(payload: models.APIAviationCreateOffersRequest) -> models.APIAviationCreateOffersResponse:

    response = await payload.handle(ctx)

    return response

@api_router.get('/aviation/offers/{offer_id}/services')
@fault
async def api_aviation_get_offer_services(offer_id: int) -> models.APIAviationGetOfferServicesResponse:

    payload = models.APIAviationGetOfferServicesRequest(offer_id = offer_id)

    response = await payload.handle(ctx)

    return response

@api_router.post('/aviation/orders')
@fault
async def api_aviation_get_offer_services(payload: models.APIAviationCreateOrderRequest) -> models.APIAviationCreateOrderResponse:

    response = await payload.handle(ctx)

    return response

@api_router.get('/aviation/orders/{order_id}/export')
@fault
async def api_aviation_get_order_export(order_id: int) -> bytes:

    payload = models.APIAviationGetOrderExportRequest(order_id = order_id)

    response = await payload.handle(ctx)

    return fastapi.responses.Response(
        response, 
        media_type = 'application/pdf',
        headers={
            "Content-Disposition": f'attachment; filename="aviation-{order_id}.pdf"'
        }
    )

@api_router.post('/accommodation/availability')
@fault
async def api_aviation_create_offers(payload: models.APIAccommodationGetAvailabilityRequest) -> models.APIAccommodationGetAvailabilityResponse:

    response = await payload.handle(ctx)

    return response

@api_router.post('/accommodation/orders')
@fault
async def api_aviation_create_offers(payload: models.APIAccommodationCreateOrderRequest) -> models.APIAccommodationCreateOrderResponse:

    response = await payload.handle(ctx)

    return response

@api_router.get('/accommodation/orders/{reference}/export')
@fault
async def api_accommodation_get_order_export(reference: str) -> bytes:

    payload = models.APIAccommodationGetOrderExportRequest(reference = reference)

    response = await payload.handle(ctx)

    return fastapi.responses.Response(
        response, 
        media_type = 'application/pdf',
        headers={
            "Content-Disposition": f'attachment; filename="accomodation-{reference}.pdf"'
        }
    )

mcp = fastmcp.FastMCP()

@mcp.tool(name = 'Create Aviation Offers')
async def mcp_aviation_create_offers(payload: models.MCPAviationCreateOffersRequest) -> models.MCPAviationCreateOffersResponse:
    
    response = await payload.handle(ctx)

    response = await models.MCPAviationCreateOffersResponse.from_api(ctx, response)

    return response

@mcp.tool(name = 'Get Aviation Offer Available Services')
async def mcp_aviation_create_offers(payload: models.MCPAviationGetOfferServicesRequest) -> models.MCPAviationGetOfferServicesResponse:
    
    response = await payload.handle(ctx)

    response = await models.MCPAviationGetOfferServicesResponse.from_api(ctx, response)

    return response

@mcp.tool(name = 'Create Aviation Order')
async def mcp_aviation_create_offers(payload: models.MCPAviationCreateOrderRequest) -> models.MCPAviationCreateOrderResponse:
    
    response = await payload.handle(ctx)

    response = await models.MCPAviationCreateOrderResponse.from_api(ctx, response)

    return response

@mcp.tool(name = 'Get Accommodation Availability')
async def mcp_aviation_create_offers(payload: models.MCPAccommodationGetAvailabilityRequest) -> models.MCPAccommodationGetAvailabilityResponse:
    
    response = await payload.handle(ctx)

    response = await models.MCPAccommodationGetAvailabilityResponse.from_api(ctx, response)

    return response

@mcp.tool(name = 'Create Accommodation Order')
async def mcp_aviation_create_offers(payload: models.MCPAccommodationCreateOrderRequest) -> models.MCPAccommodationCreateOrderResponse:
    
    response = await payload.handle(ctx)

    response = await models.MCPAccommodationCreateOrderResponse.from_api(ctx, response)

    return response

ics_router = fastapi.APIRouter(prefix = '/ics')

@ics_router.post('/threads')
async def ics_create_thread() -> models.ICSCreateThreadResponse:
    
    payload = models.ICSCreateThreadRequest()

    response = await payload.handle(ctx)
    
    return response

@ics_router.post('/threads/{thread_id}/messages')
async def ics_create_thread_message(thread_id: str, request: fastapi.Request, payload: models.ICSCreateThreadMessageRequest) -> models.ICSCreateThreadMessageResponse:
    
    ip = request.client.host

    try:
        ip = request.headers['X-Forwarded-For']
    except KeyError:
        pass
    else:
        ip = ip.split(', ', 1)[0]

    response = await payload.handle(ctx, ip, thread_id)
    
    return response

@ics_router.get('/threads/{thread_id}/interactions')
async def ics_get_thread_interactions(thread_id: str) -> models.ICSGetThreadInteractionsResponse:
        
    payload = models.ICSGetThreadInteractionsRequest()

    response = await payload.handle(ctx, thread_id)
    
    return response

mcp_app = mcp.http_app(path = '/')

@contextlib.asynccontextmanager
async def all_lifespan(app):
    async with app_lifespan(app):
        async with mcp_app.lifespan(app):
            yield

app = fastapi.FastAPI(lifespan = all_lifespan)

app.add_middleware(
    fastapi.middleware.cors.CORSMiddleware,
    allow_origins=['*'],
    allow_credentials = True,
    allow_methods=['*'],
    allow_headers=['*'],
)

app.include_router(api_router)
app.include_router(ics_router)

app.mount('/mcp', mcp_app)

app.mount('/web', fastapi.staticfiles.StaticFiles(directory = 'static'), name = 'static')