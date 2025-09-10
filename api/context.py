import typing
import openai
import asyncpg

from . import duffel
from . import hotelbeds

__all__ = ['Context']


class Context(typing.NamedTuple):

    duffel_client: duffel.Client
    hotelbeds_client: hotelbeds.Client
    database: asyncpg.Connection
    openai_client: openai.AsyncClient