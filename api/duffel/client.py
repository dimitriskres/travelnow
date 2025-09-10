import os
import typing
import aiohttp
import orjson

from . import errors

__all__ = ['Client'] 


class Client:

    _base_url = 'https://api.duffel.com'

    def __init__(self, token: str = None, session: aiohttp.ClientSession = None):

        if token is None:
            token = os.environ['DUFFEL_TOKEN']

        self._token = token

        self._session = session

    async def request(self, verb: str, path: str, base = _base_url, **kwargs) -> typing.Any:

        if self._session is None:
            self._session = aiohttp.ClientSession(json_serialize = lambda data: orjson.dumps(data).decode())

        url = base + path

        headers = kwargs.setdefault('headers', {})

        headers['Authorization'] = f'Bearer {self._token}'
        headers['Duffel-Version'] = 'v2'

        response = await self._session.request(verb, url, **kwargs)

        data = await response.read()

        if response.content_type == 'application/json':
            try:
                data = orjson.loads(data)
            except orjson.JSONDecodeError:
                data = None
            else:
                try:
                    data = data['data']
                except KeyError:
                    pass

        try:
            response.raise_for_status()
        except:
            raise errors.Response(data)
        
        if response.content_type == 'application/pdf':
            data = await response.read()

        return data
    
    def get_places(self, text):

        return self.request('GET', '/places/suggestions', params = {'query': text})

    def get_offers(self, data):

        return self.request('POST', '/air/offer_requests', params = {'return_offers': 'true'}, json = {'data': data})
    
    def get_offer(self, id):

        return self.request('GET', f'/air/offers/{id}', params = {'return_available_services': 'true'})
        
    def get_seat_maps(self, id):

        return self.request('GET', f'/air/seat_maps', params = {'offer_id': id})
    
    def create_order(self, data):

        return self.request('POST', f'/air/orders', json = {'data': data})
    
    def get_order(self, id):

        return self.request('GET', f'/air/orders/{id}')
    
    def get_orders(self, name):

        return self.request('GET', f'/air/orders', params = {'passenger_name[]': name})
    
    async def close(self):

        if not self._session is None:
            await self._session.close()