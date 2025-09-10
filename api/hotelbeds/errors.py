import json

__all__ = []


class Base(Exception):

    __slots__ = []


class Response(Base):

    __slots__ = ['data']

    def __init__(self, data):

        self.data = data

    def __repr__(self):

        return json.dumps(self.data, indent = 4)
        