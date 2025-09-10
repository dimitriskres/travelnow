import typing
import pydantic
import enum
import asyncio
import operator
import decimal
import datetime
import functools
import itertools
import more_itertools
import secrets
import math
import asyncpg

from . import help
from . import duffel
from . import hotelbeds
from . import context
from . import export

__all__ = []


class Error(Exception):
    
    __slots__ = ['text']

    def __init__(self, text: str):
        self.text = text

    @classmethod
    def from_duffel_error(cls, error: duffel.errors.Response):

        reasons = []

        for error in error.data['errors']:
            reasons.append(error['title'] + '. ' + error['message'])

        text = '\n'.join(reasons) if reasons else 'Internal Vendor Error'

        raise cls(text)
    
    _hotelbeds_rename = [
        (
            'Insufficient allotment',
            'Some of the rooms are no longer available.'
        )
    ]
    
    @classmethod
    def from_hotelbeds_error(cls, error: duffel.errors.Response):

        reasons = []

        reason = error.data

        try:
            reason = reason['message']
        except TypeError:
            pass

        reasons.append(reason)

        for (origin_reason, target_reason) in cls._hotelbeds_rename:
            try:
                index = reasons.index(origin_reason)
            except ValueError:
                continue
            reasons[index] = target_reason

        text = '\n'.join(reasons) if reasons else 'Internal Vendor Error'

        raise cls(text)


# ===================================== #
#                                       #
#                  API                  #
#                                       #
# ===================================== #


async def _general_get_fake_ids(database: asyncpg.Connection, real_ids: list[str]) -> list[int]:

    placeholders = ', '.join(f'(${i+1})' for i in range(len(real_ids))) 

    entries = await database.fetch(
        f"""
        INSERT INTO ids (real_id)
        VALUES {placeholders}
        ON CONFLICT (real_id) 
        DO UPDATE SET real_id = EXCLUDED.real_id 
        RETURNING *
        """,
        *real_ids
    )

    real_id_to_fake_id = {entry['real_id']: entry['fake_id'] for entry in entries}

    fake_ids = [real_id_to_fake_id[real_id] for real_id in real_ids]

    return fake_ids

async def _general_get_fake_id(database: asyncpg.Connection, real_id: str) -> int:

    fake_ids = await _general_get_fake_ids(database, [real_id])

    return fake_ids[0]

async def _general_get_real_ids(database: asyncpg.Connection, fake_ids: list[int]) -> list[str]:

    entries = await database.fetch('SELECT * FROM ids WHERE fake_id = ANY($1)', fake_ids)

    fake_id_to_real_id = {entry['fake_id']: entry['real_id'] for entry in entries}

    real_ids = [fake_id_to_real_id[fake_id] for fake_id in fake_ids]

    return real_ids

async def _general_get_real_id(database: asyncpg.Connection, fake_id: int) -> str:

    real_ids = await _general_get_real_ids(database, [fake_id])

    return real_ids[0]


# ===================================== #
#                                       #
#               AVIATION                #
#                                       #
# ===================================== #


class APIAviationCreateOffersRequestCabinClass(enum.StrEnum):

    first = 'first'
    business = 'business'
    premium = 'premium_economy'
    economy = 'economy'


class APIAviationCreateOffersRequestFlightTimeRange(pydantic.BaseModel):

    min: str = pydantic.Field(description = 'The lower bound in HH:MM format.', default = '00:00')
    max: str = pydantic.Field(description = 'The upper bound in HH:MM format.', default = '23:59')

    async def to_duffel_data(self, ctx: context.Context):

        return {
            'from': self.min,
            'to': self.max
        }


class APIAviationCreateOffersRequestFlight(pydantic.BaseModel):

    depart_date: str = pydantic.Field(description = 'The departure date in YYYY-MM-DD format.')
    depart_time: APIAviationCreateOffersRequestFlightTimeRange = pydantic.Field(description = 'The departure time range.', default = APIAviationCreateOffersRequestFlightTimeRange())
    depart_place: str = pydantic.Field(description = 'The departure airport or city name.')
    arrive_time: APIAviationCreateOffersRequestFlightTimeRange = pydantic.Field(description = 'The arrival time range.', default = APIAviationCreateOffersRequestFlightTimeRange())
    arrive_place: str = pydantic.Field(description = 'The arrival airport or city name.')

    async def to_duffel_data(self, ctx: context.Context):

        depart_time, depart_places, arrive_time, arrive_places = await asyncio.gather(
            self.depart_time.to_duffel_data(ctx),
            ctx.duffel_client.get_places(self.depart_place),
            self.arrive_time.to_duffel_data(ctx),
            ctx.duffel_client.get_places(self.arrive_place)
        )

        try:
            depart_place = depart_places[0]
        except IndexError:
            raise Error(f'Could not resolve {self.depart_place} to an IATA code.')
        
        try:
            arrive_place = arrive_places[0]
        except IndexError:
            raise Error(f'Could not resolve {self.arrive_place} to an IATA code.')
        
        return {
            'departure_date': self.depart_date,
            'departure_time': depart_time,
            'origin': depart_place['iata_code'],
            'arrival_time': arrive_time,
            'destination': arrive_place['iata_code']
        }


class APIAviationCreateOffersRequestPersonType(enum.StrEnum):

    adult = 'adult'


class APIAviationCreateOffersRequestPerson(pydantic.BaseModel):

    type: APIAviationCreateOffersRequestPersonType = pydantic.Field(description = 'The age specification.')

    async def to_duffel_data(self, ctx: context.Context):

        return {
            'type': self.type.value
        }


class APIAviationCreateOffersRequest(pydantic.BaseModel):

    cabin_class: APIAviationCreateOffersRequestCabinClass = pydantic.Field(description = 'The cabin class all persons will travel in across all flights.', default = APIAviationCreateOffersRequestCabinClass.economy)
    connection_limit: int = pydantic.Field(description = 'The maximum allowed connections to allow.', default = 2)
    persons: list[APIAviationCreateOffersRequestPerson] = pydantic.Field(description = 'The traveling persons.')
    flights: list[APIAviationCreateOffersRequestFlight] = pydantic.Field(description = 'The requested flights. A return trip requires 2 flights. Multi-city travel requires more. Returned offers may fulfil these flights with connections/stops.')

    async def to_duffel_data(self, ctx: context.Context):

        persons, flights = await asyncio.gather(
            asyncio.gather(*(person.to_duffel_data(ctx) for person in self.persons)),
            asyncio.gather(*(flight.to_duffel_data(ctx) for flight in self.flights))
        )

        return {
            'cabin_class': self.cabin_class.value,
            'max_connections': self.connection_limit,
            'passengers': persons,
            'slices': flights
        }
    
    async def handle(self, ctx: context.Context) -> 'APIAviationCreateOffersResponse':

        duffel_request = await self.to_duffel_data(ctx)

        duffel_response = await ctx.duffel_client.get_offers(duffel_request)

        return await APIAviationCreateOffersResponse.from_duffel_data(ctx, duffel_response)


def _aviation_get_sort_offer_persons(persons):

    return sorted(persons, key = operator.itemgetter('id'))

def _aviation_get_sort_offer_persons_ids(persons, *, sort = True):

    if sort:
        persons = _aviation_get_sort_offer_persons(persons)

    return list(map(operator.itemgetter('id'), persons))

def _aviation_get_fake_offer_person_id(persons, id, *, sort = True):

    return _aviation_get_sort_offer_persons_ids(persons, sort = sort).index(id)

def _aviation_get_real_offer_person_id(persons, id, *, sort = True):

    return _aviation_get_sort_offer_persons_ids(persons, sort = sort)[id]


def _aviation_get_sort_offer_flights(flights):

    return sorted(flights, key = operator.itemgetter('id'))

def _aviation_get_sort_offer_flights_ids(flights, *, sort = True):

    if sort:
        flights = _aviation_get_sort_offer_flights(flights)

    return list(map(operator.itemgetter('id'), flights))

def _aviation_get_fake_offer_flight_id(flights, id, sort = True):

    return _aviation_get_sort_offer_flights_ids(flights, sort = sort).index(id)

def _aviation_get_real_offer_flight_id(flights, id, sort = True):

    return _aviation_get_sort_offer_flights_ids(flights, sort = sort)[id]


def _aviation_get_sort_offer_services(services):

    return sorted(services, key = operator.itemgetter('id'))

def _aviation_get_sort_offer_services_ids(services, *, sort = True):

    if sort:
        services = _aviation_get_sort_offer_services(services)

    return list(map(operator.itemgetter('id'), services))

def _aviation_get_fake_offer_services_id(services, id, sort = True):

    return _aviation_get_sort_offer_services_ids(services, sort = sort).index(id)

def _aviation_get_real_offer_services_id(services, id, sort = True):

    return _aviation_get_sort_offer_services_ids(services, sort = sort)[id]

#

class APIAviationCreateOffersResponseOfferPerson(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The person id.')
    type: APIAviationCreateOffersRequestPersonType = pydantic.Field(description = 'The age specification.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, offer, persons, person):

        id = _aviation_get_fake_offer_person_id(persons, person['id'], sort = False)

        type = APIAviationCreateOffersRequestPersonType(person['type'])

        return cls(id = id, type = type)


class APIAviationCreateOffersResponseOfferFlight(pydantic.BaseModel):

    id: int = pydantic.Field('The flight id.')
    depart_datetime: str = pydantic.Field(description = 'The depature datetime.')
    depart_place_airport_name: str = pydantic.Field(description = 'The departure airport name.')
    depart_place_airport_code: str = pydantic.Field(description = 'The departure airport code.')
    depart_place_city_name: str = pydantic.Field(description = 'The departure city name.')
    depart_place_city_code: str = pydantic.Field(description = 'The departure city code.')
    arrive_datetime: str = pydantic.Field(description = 'The arrival datetime.')
    arrive_place_airport_name: str = pydantic.Field(description = 'The arrival airport name.')
    arrive_place_airport_code: str = pydantic.Field(description = 'The arrival airport code.')
    arrive_place_city_name: str = pydantic.Field(description = 'The arrival city name.')
    arrive_place_city_code: str = pydantic.Field(description = 'The arrival city code.')
    carrier_name: str = pydantic.Field(description = 'The operating carrier name.')
    carrier_code: str = pydantic.Field(description = 'The operating carrier code.')
    number: str = pydantic.Field(description = 'The flight number.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, offer, flights, flight):

        id = _aviation_get_fake_offer_flight_id(flights, flight['id'], sort = False)

        depart = flight['origin']
        depart_datetime = flight['departing_at']
        depart_place_airport_name = depart['name']
        depart_place_airport_code = depart['iata_code']
        depart_place_city_name = depart['city_name']
        depart_place_city_code = depart['iata_city_code']
        arrive_datetime = flight['arriving_at']

        arrive = flight['destination']
        arrive_place_airport_name = arrive['name']
        arrive_place_airport_code = arrive['iata_code']
        arrive_place_city_name = arrive['city_name']
        arrive_place_city_code = arrive['iata_city_code']
        
        if (aircraft := flight['aircraft']):
            aircraft_name = aircraft['name']
            aircraft_code = aircraft['iata_code']
        else:
            aircraft_code = None
            aircraft_name = None


        carrier_name = flight['operating_carrier']['name']
        carrier_code = flight['operating_carrier']['iata_code']

        number = flight.get('operating_carrier_flight_number') or flight.get('marketing_carrier_flight_number')

        return cls(
            id = id,
            depart_datetime = depart_datetime,
            depart_place_airport_name = depart_place_airport_name,
            depart_place_airport_code = depart_place_airport_code,
            depart_place_city_name = depart_place_city_name,
            depart_place_city_code = depart_place_city_code,
            arrive_datetime = arrive_datetime,
            arrive_place_airport_name = arrive_place_airport_name,
            arrive_place_airport_code = arrive_place_airport_code,
            arrive_place_city_name = arrive_place_city_name,
            arrive_place_city_code = arrive_place_city_code,
            aircraft_name = aircraft_name,
            aircraft_code = aircraft_code,
            carrier_name = carrier_name,
            carrier_code = carrier_code,
            number = number
        )


class APIAviationCreateOffersResponseOffer(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The offer id.')
    price: int = pydantic.Field(description = 'The price (including tax).')
    currency: str = pydantic.Field(description = 'The price currency.')
    persons: list[APIAviationCreateOffersResponseOfferPerson] = pydantic.Field(description = 'The traveling persons.')
    flights: list[APIAviationCreateOffersResponseOfferFlight] = pydantic.Field(description = 'The involved flights. There may be more flights than requested due to connections.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, offer):

        id = await _general_get_fake_id(ctx.database, offer['id'])

        price = math.ceil(float(offer['total_amount']))

        currency = offer['total_currency']

        persons = _aviation_get_sort_offer_persons(person for person in offer['passengers'])
        flights = _aviation_get_sort_offer_flights(flight for slice in offer['slices'] for flight in slice['segments'])

        persons, flights = await asyncio.gather(
            asyncio.gather(*(APIAviationCreateOffersResponseOfferPerson.from_duffel_data(ctx, offer, persons, person) for person in persons)),
            asyncio.gather(*(APIAviationCreateOffersResponseOfferFlight.from_duffel_data(ctx, offer, flights, flight) for flight in flights))
        )

        return cls(id = id, price = price, currency = currency, persons = persons, flights = flights)


class APIAviationCreateOffersResponse(pydantic.BaseModel):

    offers: list[APIAviationCreateOffersResponseOffer] = pydantic.Field(description = 'The returned offers.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, response):

        offers = response['offers']

        offers, = await asyncio.gather(
            asyncio.gather(*(APIAviationCreateOffersResponseOffer.from_duffel_data(ctx, offer) for offer in offers))
        )

        return cls(offers = offers)


class APIAviationGetOfferServicesRequest(pydantic.BaseModel):

    offer_id: int

    async def handle(self, ctx: context.Context) -> 'APIAviationGetOfferServicesResponse':

        offer_id = await _general_get_real_id(ctx.database, self.offer_id)

        offer, = await asyncio.gather(
            ctx.duffel_client.get_offer(offer_id)
        )
        
        return await APIAviationGetOfferServicesResponse.from_duffel_data(ctx, offer)
    

class APIAviationGetOfferServicesResponsServiceType(enum.StrEnum):

    baggage = 'baggage'
    seat = 'seat'
    # meal = 'meal'
    # cancel_for_any_reason = 'cancel_for_any_reason'


class APIAviationGetOfferServicesResponsService(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The available_service id.')
    type: APIAviationGetOfferServicesResponsServiceType = pydantic.Field(description = 'The type.')
    price: int = pydantic.Field(description = 'The total price (including tax).')
    currency: str = pydantic.Field(description = 'The price currency.')
    max: int = pydantic.Field(description = 'The maximum quantity purchasable.')
    persons_ids: list[int] = pydantic.Field(description = 'The persons ids this available_service is valid for.')
    flights_ids: list[int] = pydantic.Field(description = 'The flights ids this available_service applies to.')
    metadata: dict = pydantic.Field(description = 'Amorphous metadata specific to the available_service type.')
    
    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, offer, services, available_service):

        id = _aviation_get_fake_offer_services_id(services, available_service['id'], sort = False)

        type = APIAviationGetOfferServicesResponsServiceType(available_service['type'])

        price = math.ceil(float(available_service['total_amount']))
        currency = available_service['total_currency']

        max = available_service['maximum_quantity']

        persons = _aviation_get_sort_offer_persons(person for person in offer['passengers'])
        persons_ids = [_aviation_get_fake_offer_person_id(persons, person['id'], sort = False) for person in persons]

        flights = _aviation_get_sort_offer_persons(flight for slice in offer['slices'] for flight in slice['segments'])
        flights_ids = [_aviation_get_fake_offer_flight_id(flights, flight['id'], sort = False) for flight in flights]

        metadata = available_service['metadata']

        for key, value in tuple(metadata.items()):
            if not value is None:
                continue
            del metadata[key]

        return cls(id = id, type = type, price = price, currency = currency, max = max, persons_ids = persons_ids, flights_ids = flights_ids, metadata = metadata)
    

class APIAviationGetOfferServicesResponse(pydantic.BaseModel):

    services: list[APIAviationGetOfferServicesResponsService]

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, offer):

        services = _aviation_get_sort_offer_services(offer['available_services'])
        
        services, = await asyncio.gather(
            asyncio.gather(*(APIAviationGetOfferServicesResponsService.from_duffel_data(ctx, offer, services, available_service) for available_service in services))
        )

        return cls(services = services)


class APIAviationCreateOrderRequestPersonGender(enum.StrEnum):

    m = 'm'
    f = 'f'


class APIAviationCreateOrderRequestPersonTitle(enum.StrEnum):

    mr = 'mr'
    ms = 'ms'


_aviation_create_order_request_person_gender_to_title = {
    APIAviationCreateOrderRequestPersonGender.m: APIAviationCreateOrderRequestPersonTitle.mr,
    APIAviationCreateOrderRequestPersonGender.f: APIAviationCreateOrderRequestPersonTitle.ms
}


class APIAviationCreateOrderRequestPersonPassport(pydantic.BaseModel):

    id: str = pydantic.Field(description = 'The document identifier.')
    expiry_date: str = pydantic.Field(description = 'The expiry date in YYYY-MM-DD format.')
    country_code: str = pydantic.Field(description = 'The issuing country code in ISO 3166-1 alpha-2 format (eg: GB).')

    async def to_duffel_data(self, ctx: context.Context):

        return {
            'expires_on': self.expiry_date,
            'issuing_country_code': self.country_code,
            'unique_identifier': self.id,
            'type': 'passport'
        }


class APIAviationCreateOrderRequestPerson(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The person id.')
    birth_date: str = pydantic.Field(description = 'The birth date in YYYY-MM-DD format.')
    name_last: str = pydantic.Field(description = 'The family name.')
    name_given: str = pydantic.Field(description = 'The first and any middle names.')
    gender: APIAviationCreateOrderRequestPersonGender = pydantic.Field(description = 'The gender.')
    passport: APIAviationCreateOrderRequestPersonPassport = pydantic.Field(description = 'The passport details.')

    async def to_duffel_data(self, ctx: context.Context, offer, persons):

        try:
            id = _aviation_get_real_offer_person_id(persons, self.id)
        except IndexError:
            raise Error(f'Invalid person id {self.id}, are you sure they were included in the initial request?')

        passport, = await asyncio.gather(
            self.passport.to_duffel_data(ctx)
        )

        return {
            'id': id,
            'born_on': self.birth_date,
            'email': 'amelia@duffel.com',
            'gender': self.gender.value,
            'family_name': self.name_last,
            'given_name': self.name_given,
            'identity_documents': [passport],
            'phone_number': '+442080160509',
            'title': _aviation_create_order_request_person_gender_to_title[self.gender].value
        }


class APIAviationCreateOrderRequestService(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The service id.')
    quantity: int = pydantic.Field(description = 'The quantity of the service. This must be 1 for seats.')

    async def to_duffel_data(self, ctx: context.Context, offer, services):

        id = _aviation_get_real_offer_services_id(services, self.id, sort = False)

        return {
            'id': id,
            'quantity': self.quantity
        }


class APIAviationCreateOrderRequest(pydantic.BaseModel):

    offer_id: int = pydantic.Field(description = 'The offer id.')
    persons: list[APIAviationCreateOrderRequestPerson] = pydantic.Field(description = 'The traveling persons.')
    services: list[APIAviationCreateOrderRequestService] = pydantic.Field(description = 'The services ids to include.')

    async def to_duffel_data(self, ctx: context.Context) -> 'APIAviationCreateOrderResponse':

        offer_id = await _general_get_real_id(ctx.database, self.offer_id)

        offer = await ctx.duffel_client.get_offer(offer_id)

        services = _aviation_get_sort_offer_services(offer['available_services'])

        price = decimal.Decimal(offer['total_amount'])

        for service in self.services:
            available_service = services[service.id]
            price += decimal.Decimal(available_service['total_amount']) * service.quantity

        persons = _aviation_get_sort_offer_persons(offer['passengers'])
        
        persons, services = await asyncio.gather(
            asyncio.gather(*(person.to_duffel_data(ctx, offer, persons) for person in self.persons)),
            asyncio.gather(*(service.to_duffel_data(ctx, offer, services) for service in self.services)),
        )

        return {
            'selected_offers': [
                offer_id
            ],
            'passengers': persons,
            'payments': [
                {
                    'amount': str(price),
                    'currency': offer['total_currency'],
                    'type': 'balance'
                }
            ],
            'services': services,
            'type': 'instant'
        }
    
    async def handle(self, ctx: context.Context) -> 'APIAviationCreateOrderResponse':

        duffel_request = await self.to_duffel_data(ctx)

        duffel_response = await ctx.duffel_client.create_order(duffel_request)

        return await APIAviationCreateOrderResponse.from_duffel_data(ctx, duffel_response)


class APIAviationCreateOrderResponsePerson(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The person id.')
    birth_date: str = pydantic.Field(description = 'The birth date.')
    name_last: str = pydantic.Field(description = 'The family name.')
    name_given: str = pydantic.Field(description = 'The first and any middle names.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, order, persons, person):

        id = _aviation_get_fake_offer_person_id(persons, person['id'], sort = False)

        return cls(id = id, birth_date = person['born_on'], name_last = person['family_name'], name_given = person['given_name'])
    

class APIAviationCreateOrderResponseService(pydantic.BaseModel):

    type: APIAviationGetOfferServicesResponsServiceType = pydantic.Field(description = 'The type.')
    quantity: int = pydantic.Field(description = 'The purchased quantity.')
    persons_ids: list[int] = pydantic.Field(description = 'The persons ids this available_service is valid for.')
    flights_ids: list[int] = pydantic.Field(description = 'The flights ids this available_service applies to.')
    metadata: dict = pydantic.Field(description = 'Amorphous metadata specific to the available_service type.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, order, offer, services, service):

        type = APIAviationGetOfferServicesResponsServiceType(service['type'])

        quantity = service['quantity']

        persons = _aviation_get_sort_offer_persons(person for person in offer['passengers'])
        persons_ids = [_aviation_get_fake_offer_person_id(persons, person['id'], sort = False) for person in persons]

        flights = _aviation_get_sort_offer_persons(flight for slice in offer['slices'] for flight in slice['segments'])
        flights_ids = [_aviation_get_fake_offer_flight_id(flights, flight['id'], sort = False) for flight in flights]

        metadata = service['metadata']

        for key, value in tuple(metadata.items()):
            if not value is None:
                continue
            del metadata[key]

        return cls(id = id, type = type, quantity = quantity, persons_ids = persons_ids, flights_ids = flights_ids, metadata = metadata)


class APIAviationCreateOrderResponse(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The order id.')
    price: int = pydantic.Field(description = 'The total price (including services) (including tax).')
    currency: str = pydantic.Field(description = 'The price currency.')
    reference: str = pydantic.Field(description = 'The booking order reference number.')
    persons: list[APIAviationCreateOrderResponsePerson] = pydantic.Field(description = 'The traveling persons.')
    services: list[APIAviationCreateOrderResponseService] = pydantic.Field(description = 'The included services.')

    @classmethod
    async def from_duffel_data(cls, ctx: context.Context, order):

        id = await _general_get_fake_id(ctx.database, order['id'])

        offer, = await asyncio.gather(
            ctx.duffel_client.get_offer(order['offer_id'])
        )

        price = math.ceil(float(order['total_amount']))
        currency = order['total_currency']

        reference = order['booking_reference']

        persons = _aviation_get_sort_offer_persons(order['passengers'])

        services = _aviation_get_sort_offer_services(offer['available_services'])

        persons, services = await asyncio.gather(
            asyncio.gather(*(APIAviationCreateOrderResponsePerson.from_duffel_data(ctx, order, persons, person) for person in persons)),
            asyncio.gather(*(APIAviationCreateOrderResponseService.from_duffel_data(ctx, order, offer, services, service) for service in order['services']))
        )

        return cls(id = id, price = price, currency = currency, reference = reference, persons = persons, services = services)


class APIAviationGetOrderExportRequest(pydantic.BaseModel):

    order_id: int = pydantic.Field(description = 'The order id.')

    async def handle(self, ctx: context.Context):

        order_id = await _general_get_real_id(ctx.database, self.order_id)

        order = await ctx.duffel_client.get_order(order_id)

        qr_uri = f'https://travel-now.xyz/api/aviation/orders/{self.order_id}/export'

        data = await export.aviation_order(order, qr_url = qr_uri)

        return data
    

# ===================================== #
#                                       #
#             ACCOMODATION              #
#                                       #
# ===================================== #


class APIAviationGetOrderExportResponse(pydantic.BaseModel):

    """
    Dummy for consistency. Request returns bytes.
    """


class APIAccommodationGetAvailabilityRequestOccupancy(pydantic.BaseModel):

    adults: int = pydantic.Field(description = 'The amount of adults .')
    rooms: int = pydantic.Field(description = 'The amount of rooms.')

    async def to_hotelbeds_data(self, ctx: context.Context):

        return {
            'adults':  self.adults,
            'children': 0,
            'rooms': self.rooms
        }
    

class APIAccommodationGetAvailabilityRequest(pydantic.BaseModel):

    check_in: str = pydantic.Field(description = 'The check-in date in YYYY-MM-DD format.')
    check_out: str = pydantic.Field(description = 'The check-out date in YYYY-MM-DD format.')
    place: str = pydantic.Field(description = 'The name of the stay place.')
    occupancies: list[APIAccommodationGetAvailabilityRequestOccupancy] = pydantic.Field(description = 'The occupancy groups.')

    async def to_hotelbeds_data(self, ctx: context.Context):

        GEOLOCATION_RADIUS = 200

        places, occupancies = await asyncio.gather(
            ctx.duffel_client.get_places(self.place),
            asyncio.gather(*(occupancy.to_hotelbeds_data(ctx) for occupancy in self.occupancies))
        )

        try:
            place = places[0]
        except IndexError:
            raise Error(f'Could not resolve {self.place} to a valid location.')
        
        try:
            place = place['airports'][0]
        except TypeError:
            pass
        
        return {
            'stay': {
                'checkIn': self.check_in,
                'checkOut': self.check_out
            },
            'occupancies': occupancies,
            'geolocation': {
                'longitude': place['longitude'],
                'latitude': place['latitude'],
                'radius': GEOLOCATION_RADIUS,
                'unit': 'km'
            }
        }

    async def handle(self, ctx: context.Context) -> 'APIAccommodationGetAvailabilityResponse':
        
        hotelbeds_request = await self.to_hotelbeds_data(ctx)

        hotelbeds_response = await ctx.hotelbeds_client.get_availability(hotelbeds_request)

        return await APIAccommodationGetAvailabilityResponse.from_hotelbeds_data(ctx, hotelbeds_response)

class APIAccommodationGetAvailabilityResponseHotelRoom(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The room id. This can be used for booking.')
    name: str = pydantic.Field(description = 'The name.')
    price: int = pydantic.Field(description = 'The total price (including tax).')
    currency: str = pydantic.Field(description = 'The price currency.')

    @classmethod
    async def from_hotelbeds_data(cls, ctx: context.Context, room):

        rate = min(room['rates'], key = lambda rate: rate['net'])

        price = decimal.Decimal(rate['net'])

        currency = 'EUR'
        for tax in rate.get('taxes', {}).get('taxes', []):
            if tax['included']:
                continue
            price += decimal.Decimal(tax['amount'])
            currency = tax['currency']

        price = math.ceil(price)

        id = await _general_get_fake_id(ctx.database, rate['rateKey'])

        return cls(id = id, name = room['name'], price = price, currency = currency)


class APIAccommodationGetvAailabilityResponseHotel(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The hotel id.')
    name: str = pydantic.Field(description = 'The name.')
    city_name: str = pydantic.Field(description = 'The city name.')
    rooms: list[APIAccommodationGetAvailabilityResponseHotelRoom] = pydantic.Field(description = 'The rooms.')

    @classmethod
    async def from_hotelbeds_data(cls, ctx: context.Context, hotel):

        rooms, = await asyncio.gather(
            asyncio.gather(*(APIAccommodationGetAvailabilityResponseHotelRoom.from_hotelbeds_data(ctx, room) for room in hotel['rooms']))
        )

        return cls(id = hotel['code'], name = hotel['name'], city_name = hotel['destinationName'], rooms = rooms)


class APIAccommodationGetAvailabilityResponse(pydantic.BaseModel):

    hotels: list[APIAccommodationGetvAailabilityResponseHotel] = pydantic.Field(description = 'The hotels.') 

    @classmethod
    async def from_hotelbeds_data(cls, ctx: context.Context, availability):

        availability = availability['hotels']

        hotels, = await asyncio.gather(
            asyncio.gather(*(APIAccommodationGetvAailabilityResponseHotel.from_hotelbeds_data(ctx, hotel) for hotel in availability.get('hotels', [])))
        )

        response = cls(hotels = hotels)

        ids_real = []
        for hotel in response.hotels:
            for room in hotel.rooms:
                ids_real.append(room.id)

        return response


class APIAccommodationCreateOrderRequestRoom(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The room id.')


class APIAccommodationCreateOrderRequest(pydantic.BaseModel):

    representative_name_given: str = pydantic.Field(description = 'The first name of the representative person.')
    representative_name_last: str = pydantic.Field(description = 'The last name of the representative person.')
    rooms: list[APIAccommodationCreateOrderRequestRoom] = pydantic.Field(description = 'The occupants.')

    async def to_hotelbeds_data(self, ctx: context.Context):

        rooms_ids = await _general_get_real_ids(ctx.database, [room.id for room in self.rooms])

        return {
            'holder': {
                'name': self.representative_name_given,
                'surname': self.representative_name_last
            },
            'clientReference': secrets.token_urlsafe(8),
            'rooms': [
                {
                    'rateKey': id
                }
                for id in rooms_ids
            ],
            'tolerance': 300.00
        }

    async def handle(self, ctx: context.Context) -> 'APIAccommodationCreateOrderResponse':

        hotelbeds_request = await self.to_hotelbeds_data(ctx)

        hotelbeds_response = await ctx.hotelbeds_client.create_order(hotelbeds_request)

        return await APIAccommodationCreateOrderResponse.from_hotelbeds_data(ctx, hotelbeds_response)


class APIAccommodationCreateOrderResponse(pydantic.BaseModel):

    reference: str = pydantic.Field(description = 'The booking order reference number.')
    price: int = pydantic.Field(description = 'The total price (pay-at-hotel).')
    currency: str = pydantic.Field(description = 'The price currency.')

    @classmethod
    async def from_hotelbeds_data(cls, ctx: context.Context, response):
    
        response = response['booking']

        return cls(reference = response['reference'], price = math.ceil(response['totalNet']), currency = response['currency'])


class APIAccommodationGetOrderExportRequest(pydantic.BaseModel):

    reference: str = pydantic.Field(description = 'The order reference.')

    async def handle(self, ctx: context.Context):

        order = await ctx.hotelbeds_client.get_order(self.reference)

        qr_uri = f'https://travel-now.xyz/api/accommodation/orders/{self.reference}/export'

        data = await export.accomodation_order(order, qr_url = qr_uri)

        return data
    

# ===================================== #
#                                       #
#                  MCP                  #
#                                       #
# ===================================== #


class MCPAviationCreateOffersRequest(APIAviationCreateOffersRequest):

    @classmethod
    def MCPResponse(cls):
        return MCPAviationCreateOffersResponse
    
    @classmethod
    def LLMResponse(cls):
        return LLMAviationCreateOffersResponse
    
    async def handle(self, ctx: context.Context) -> 'MCPAviationCreateOffersResponse':

        response = await super().handle(ctx)

        response = await MCPAviationCreateOffersResponse.from_api(ctx, response)

        return response


def _get_offer_key_price(offer: APIAviationCreateOffersResponseOffer):

    return float(offer.price)

def _get_offer_key_price_normal(max: float, offer: APIAviationCreateOffersResponseOffer):

    return _get_offer_key_price(offer) / max


def _get_offer_key_speed(offer: APIAviationCreateOffersResponseOffer):

    depart_datetime = datetime.datetime.fromisoformat(offer.flights[  0].depart_datetime)
    arrive_datetime = datetime.datetime.fromisoformat(offer.flights[- 1].arrive_datetime)

    return (arrive_datetime - depart_datetime).total_seconds()

def _get_offer_key_speed_normal(max: float, offer: APIAviationCreateOffersResponseOffer):

    return _get_offer_key_speed(offer) / max


def _get_offer_key_combo(max_price: float, max_speed: float, offer: APIAviationCreateOffersResponseOffer):

    return _get_offer_key_price_normal(max_price, offer) + _get_offer_key_speed_normal(max_speed, offer)

def _get_offer_key_combo_normal(max_price: float, max_speed: float, offer: APIAviationCreateOffersResponseOffer):

    return _get_offer_key_combo(max_price, max_speed, offer) / 2


class MCPAviationCreateOffersResponse(pydantic.BaseModel):

    offers: list[APIAviationCreateOffersResponseOffer] = APIAviationCreateOffersResponse.model_fields['offers']

    @classmethod
    async def from_api(cls, ctx: context.Context, response: APIAviationCreateOffersResponse):

        offers = response.offers

        max_price = _get_offer_key_price(max(offers, key = _get_offer_key_price))
        max_speed = _get_offer_key_speed(min(offers, key = _get_offer_key_speed))

        offers_price = sorted(offers, key = functools.partial(_get_offer_key_price_normal, max_price))[:10]
        offers_speed = sorted(offers, key = functools.partial(_get_offer_key_speed_normal, max_speed), reverse = True)[:10]
        offers_combo = sorted(offers, key = functools.partial(_get_offer_key_combo_normal, max_price, max_speed))[:10]

        offers = itertools.chain(offers_price, offers_speed, offers_combo)
        offers = more_itertools.unique_everseen(offers, key = lambda offer: offer.id)
        offers = list(offers)

        return cls(offers = offers)


class MCPAviationGetOfferServicesRequest(APIAviationGetOfferServicesRequest):

    @classmethod
    def MCPResponse(cls):
        return MCPAviationGetOfferServicesResponse
    
    @classmethod
    def LLMResponse(cls):
        return LLMAviationGetOfferServicesResponse

    async def handle(self, ctx: context.Context) -> 'MCPAviationGetOfferServicesResponse':

        response = await super().handle(ctx)

        response = await MCPAviationGetOfferServicesResponse.from_api(ctx, response)

        return response


class MCPAviationGetOfferServicesResponse(APIAviationGetOfferServicesResponse):

    @classmethod
    async def from_api(cls, ctx: context.Context, response: APIAviationGetOfferServicesResponse):

        return response


class MCPAviationCreateOrderRequest(APIAviationCreateOrderRequest):

    @classmethod
    def MCPResponse(cls):
        return MCPAviationCreateOrderResponse
    
    @classmethod
    def LLMResponse(cls):
        return LLMAviationCreateOrderResponse

    async def handle(self, ctx: context.Context) -> 'MCPAviationGetOfferServicesResponse':

        response = await super().handle(ctx)

        response = await MCPAviationGetOfferServicesResponse.from_api(ctx, response)

        return response


class MCPAviationCreateOrderResponse(APIAviationCreateOrderResponse):

    @classmethod
    async def from_api(cls, ctx: context.Context, response: APIAviationCreateOrderResponse):

        return response
    

class MCPAccommodationGetAvailabilityRequest(APIAccommodationGetAvailabilityRequest):

    @classmethod
    def MCPResponse(cls):
        return MCPAccommodationGetAvailabilityResponse
    
    @classmethod
    def LLMResponse(cls):
        return LLMAccommodationGetAvailabilityResponse

    async def handle(self, ctx: context.Context) -> 'MCPAccommodationGetAvailabilityResponse':

        response = await super().handle(ctx)

        response = await MCPAccommodationGetAvailabilityResponse.from_api(ctx, response)

        return response


class MCPAccommodationGetAvailabilityResponse(APIAccommodationGetAvailabilityResponse):

    @classmethod
    async def from_api(cls, ctx: context.Context, response: APIAccommodationGetAvailabilityResponse):

        return response
    


class MCPAccommodationCreateOrderRequest(APIAccommodationCreateOrderRequest):

    @classmethod
    def MCPResponse(cls):
        return MCPAccommodationCreateOrderResponse
    
    @classmethod
    def LLMResponse(cls):
        return LLMAccommodationCreateOrderResponse

    async def handle(self, ctx: context.Context) -> 'MCPAccommodationCreateOrderResponse':

        response = await super().handle(ctx)

        response = await MCPAccommodationCreateOrderResponse.from_api(ctx, response)

        return response


class MCPAccommodationCreateOrderResponse(APIAccommodationCreateOrderResponse):

    @classmethod
    async def from_api(cls, ctx: context.Context, response: APIAccommodationCreateOrderResponse):

        return response


# ===================================== #
#                                       #
#                  ICS                  #
#                                       #
# ===================================== #


class ICSCreateThreadRequest(pydantic.BaseModel):

    async def handle(self, ctx: context.Context) -> 'ICSCreateThreadResponse':

        for _ in range(1000):
            id = help.get_random_alphanumeric_id(4)
            if await ctx.database.fetchval('SELECT 1 FROM responses WHERE thread_id = $1', id):
                continue
            break
        else:
            raise RuntimeError('unable to create unique thread id')
        
        return ICSCreateThreadResponse(id = id)
    

class ICSCreateThreadResponse(pydantic.BaseModel):

    id: str = pydantic.Field(description = 'The thread id.')


class LLMGeneralResponse(pydantic.BaseModel):

    text: str = pydantic.Field(description = 'The assistant text.')

    async def to_ics_response(self, ctx: context.Context) -> 'ICSCreateThreadMessageResponse':

        return ICSCreateThreadMessageResponse(text = self.text, cards = [])


class LLMAviationCreateOffersResponseOffer(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The offer id.')
    title: str = pydantic.Field(description = 'A short title (2 words max) describing the most prominent feature (eg: "Cheapest", "Fastest")')


class LLMAviationCreateOffersResponse(pydantic.BaseModel):

    offer_1: LLMAviationCreateOffersResponseOffer = pydantic.Field(description = 'The 1st suggested offer. May be focused on price. Each suggestion must be unique.')
    offer_2: LLMAviationCreateOffersResponseOffer = pydantic.Field(description = 'The 2nd suggested offer. May be focused on speed. Each suggestion must be unique.')
    offer_3: LLMAviationCreateOffersResponseOffer = pydantic.Field(description = 'The 3rd suggested offer. May be focused on anything. Each suggestion must be unique.')
    text: str = pydantic.Field(description = 'Short reason for suggesting these offers.')

    async def to_ics_response(self, ctx: context.Context, mcp_response: MCPAviationCreateOffersResponse) -> 'ICSCreateThreadMessageResponse':

        llm_offers = list(more_itertools.unique_everseen([self.offer_1, self.offer_2, self.offer_3], key = lambda offer: offer.id))

        mcp_offers = []

        for llm_offer in llm_offers:
            for mcp_offer in mcp_response.offers:
                if mcp_offer.id == llm_offer.id:
                    mcp_offers.append(mcp_offer)

        cards = [
            ICSCreateThreadMessageResponseCard(
                type = ICSCreateThreadMessageResponseCardType.aviation_offer,
                info = ICSCreateThreadMessageResponseAviationCreateOffersCardInfo(title = llm_offer.title, offer = mcp_offer)
            )
            for (llm_offer, mcp_offer) in zip(llm_offers, mcp_offers)
        ]

        return ICSCreateThreadMessageResponse(text = self.text, cards = cards)
    

class LLMAviationGetOfferServicesResponse(pydantic.BaseModel):

    text: str = pydantic.Field(description = 'The assistant text.')

    async def to_ics_response(self, ctx: context.Context, mcp_response: MCPAviationCreateOffersResponse) -> 'ICSCreateThreadMessageResponse':

        return ICSCreateThreadMessageResponse(text = self.text, cards = [])
    

class LLMAviationCreateOrderResponse(pydantic.BaseModel):

    text: str = pydantic.Field(description = 'The assistant text.')

    async def to_ics_response(self, ctx: context.Context, mcp_response: MCPAviationCreateOrderResponse) -> 'ICSCreateThreadMessageResponse':

        cards = [
            ICSCreateThreadMessageResponseCard(
                type = ICSCreateThreadMessageResponseCardType.aviation_order,
                info = ICSCreateThreadMessageResponseAviationCreateOrderCardInfo(order = mcp_response)
            )
        ]

        return ICSCreateThreadMessageResponse(text = self.text, cards = cards)
    

class LLMAccommodationGetAvailabilityResponseHotelRoom(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The room id.')
    name: str = pydantic.Field(description = 'The name.')
    price: int = pydantic.Field(description = 'The price.')
    currency: str = pydantic.Field(description = 'The currency.')


class LLMAccommodationGetAvailabilityResponseHotel(pydantic.BaseModel):

    id: int = pydantic.Field(description = 'The hotel id.')
    title: str = pydantic.Field(description = 'A short title (2 words max) describing the most prominent feature (eg: "Cheapest", "Luxurious")')
    rooms: list[LLMAccommodationGetAvailabilityResponseHotelRoom] = pydantic.Field(description = 'The rooms.')


class LLMAccommodationGetAvailabilityResponse(pydantic.BaseModel):

    hotel_1: LLMAccommodationGetAvailabilityResponseHotel = pydantic.Field(description = 'The 1st suggested hotel. May be focused on price. Each suggestion must be unique.')
    hotel_2: LLMAccommodationGetAvailabilityResponseHotel = pydantic.Field(description = 'The 2nd suggested hotel. May be focused on location. Each suggestion must be unique.')
    hotel_3: LLMAccommodationGetAvailabilityResponseHotel = pydantic.Field(description = 'The 3rd suggested hotel. May be focused on luxury. Each suggestion must be unique.')
    text: str = pydantic.Field(description = 'Short reason for suggesting these hotels.')

    async def to_ics_response(self, ctx: context.Context, mcp_response: MCPAccommodationGetAvailabilityResponse) -> 'ICSCreateThreadMessageResponse':

        llm_hotels = [self.hotel_1, self.hotel_2, self.hotel_3]
        llm_hotels = list(more_itertools.unique_everseen(llm_hotels, key = lambda hotel: hotel.id))

        mcp_hotels: list[APIAccommodationGetvAailabilityResponseHotel] = []

        for llm_hotel in llm_hotels:
            for mcp_hotel in mcp_response.hotels:
                if mcp_hotel.id == llm_hotel.id:
                    mcp_hotels.append(mcp_hotel)

        for mcp_hotel in mcp_hotels:
            mcp_hotel.rooms = sorted(mcp_hotel.rooms, key = lambda room: len(room.name))[:5]

        cards = [
            ICSCreateThreadMessageResponseCard(
                type = ICSCreateThreadMessageResponseCardType.accommodation_hotel,
                info = ICSCreateThreadMessageResponseAccommodationGetAvailabilityCardInfo(title = llm_hotel.title, hotel = mcp_hotel)
            )
            for (llm_hotel, mcp_hotel) in zip(llm_hotels, mcp_hotels)
        ]

        return ICSCreateThreadMessageResponse(text = self.text, cards = cards)
        

class LLMAccommodationCreateOrderResponse(pydantic.BaseModel):

    text: str = pydantic.Field(description = 'The assistant text.')

    async def to_ics_response(self, ctx: context.Context, mcp_response: MCPAccommodationCreateOrderResponse) -> 'ICSCreateThreadMessageResponse':

        cards = [
            ICSCreateThreadMessageResponseCard(
                type = ICSCreateThreadMessageResponseCardType.accommodation_order,
                info = ICSCreateThreadMessageResponseAccommodationCreateOrderCardInfo(order = mcp_response)
            )
        ]

        return ICSCreateThreadMessageResponse(text = self.text, cards = cards)


class ICSCreateThreadMessageRequestFile(pydantic.BaseModel):

    name: str = pydantic.Field(description = 'The name.')
    mime: str | None  = pydantic.Field(description = 'The mime type. Will be null when re-fetched.')
    data: str | None = pydantic.Field(description = 'The base64 encoded data. Will be null when re-fetched.') 


class ICSCreateThreadMessageRequest(pydantic.BaseModel):

    text: str | None = pydantic.Field(description = 'The text.')
    files: list[ICSCreateThreadMessageRequestFile] = pydantic.Field(description = 'The files.')

    async def handle(self, ctx: context.Context, ip: str, thread_id: str) -> 'ICSCreateThreadMessageResponse':

        from . import chat
        
        return await chat.submit_message(ctx, ip, thread_id, self)


class ICSCreateThreadMessageResponseAviationCreateOffersCardInfo(pydantic.BaseModel):

    title: str = LLMAviationCreateOffersResponseOffer.model_fields['title']
    offer: APIAviationCreateOffersResponseOffer = pydantic.Field(description = 'The offer.')


class ICSCreateThreadMessageResponseAviationCreateOrderCardInfo(pydantic.BaseModel):

    order: APIAviationCreateOrderResponse = pydantic.Field(description = 'The order.')


class ICSCreateThreadMessageResponseAccommodationGetAvailabilityCardInfo(pydantic.BaseModel):

    title: str = LLMAccommodationGetAvailabilityResponseHotel.model_fields['title']
    hotel: APIAccommodationGetvAailabilityResponseHotel = pydantic.Field(description = 'The hotel.')


class ICSCreateThreadMessageResponseAccommodationCreateOrderCardInfo(pydantic.BaseModel):

    order: APIAccommodationCreateOrderResponse = pydantic.Field(description = 'The order.')


class ICSCreateThreadMessageResponseCardType(enum.StrEnum):

    aviation_offer = 'aviation_offer'
    aviation_order = 'aviation_order'
    accommodation_hotel = 'accommodation_hotel'
    accommodation_order = 'accommodation_order'


ICSCreateThreadMessageResponseCardInfo = typing.Union[
    ICSCreateThreadMessageResponseAviationCreateOffersCardInfo,
    ICSCreateThreadMessageResponseAviationCreateOrderCardInfo,
    ICSCreateThreadMessageResponseAccommodationGetAvailabilityCardInfo,
    ICSCreateThreadMessageResponseAccommodationCreateOrderCardInfo
]


class ICSCreateThreadMessageResponseCard(pydantic.BaseModel):

    type: ICSCreateThreadMessageResponseCardType
    info: ICSCreateThreadMessageResponseCardInfo


class ICSCreateThreadMessageResponse(pydantic.BaseModel):

    text: str = pydantic.Field(description = 'The assistant text.')
    cards: list[ICSCreateThreadMessageResponseCard] = pydantic.Field(description = 'All relevant UI card elements.')


class ICSGetThreadInteractionsRequest(pydantic.BaseModel):

    async def handle(self, ctx: context.Context, thread_id: str) -> 'ICSGetThreadInteractionsResponse':

        from . import chat

        interactions = chat.get_interactions(ctx, thread_id)
        interactions = [ICSGetThreadMessagesResponseInteraction(request = request, response = response) async for (request, response) in interactions]

        return ICSGetThreadInteractionsResponse(interactions = interactions)
    

class ICSGetThreadMessagesResponseInteraction(pydantic.BaseModel):

    request: ICSCreateThreadMessageRequest
    response: ICSCreateThreadMessageResponse


class ICSGetThreadInteractionsResponse(pydantic.BaseModel):

    interactions: list[ICSGetThreadMessagesResponseInteraction] = pydantic.Field(description = 'The messages.')


