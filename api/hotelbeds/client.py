import typing
import enum
import os
import aiohttp
import orjson
import time
import hashlib

from . import errors

__all__ = ['Client'] 


class ServiceType(enum.StrEnum):

    hotel = 'hotel'


class Client:

    _base_urls = {
        ServiceType.hotel: 'https://api.test.hotelbeds.com/hotel-api/2.0'
    }

    def __init__(self, token: str = None, secret: str = None, session: aiohttp.ClientSession = None):

        self._token = token or os.environ['AMADEUS_TOKEN']
        self._secret = secret or os.environ['AMADEUS_SECRET']

        self._session = session

    async def request(self, type: ServiceType, verb: str, path: str, **kwargs) -> typing.Any:

        if self._session is None:
            self._session = aiohttp.ClientSession(json_serialize = lambda data: orjson.dumps(data).decode())

        url = self._base_urls[type.name] + path

        headers = kwargs.setdefault('headers', {})

        headers['Api-key'] = self._token

        signature = self._token + self._secret + str(int(time.time()))
        headers['X-Signature'] = hashlib.sha256(signature.encode('utf-8')).hexdigest()

        response = await self._session.request(verb, url, **kwargs)

        data = await response.read()

        if response.content_type == 'application/json':
            try:
                data = orjson.loads(data)
            except orjson.JSONDecodeError:
                data = None

        try:
            response.raise_for_status()
        except:
            raise errors.Response(data['error'])

        return data
    
    def get_availability(self, data):

        return self.request(ServiceType.hotel, 'POST', f'/hotels', json = data)
    
    def create_order(self, data):

        return self.request(ServiceType.hotel, 'POST', f'/bookings', json = data)
    
    def get_order(self, reference):

        return self.request(ServiceType.hotel, 'GET', f'/bookings/{reference}')