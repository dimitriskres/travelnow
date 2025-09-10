import string
import random
import aiohttp
import json
import zoneinfo
import datetime
import inspect
import base64
import PIL.Image, PIL.ImageDraw
import io


def get_random_alphanumeric_id(size: int) -> str:

    return ''.join(random.choices(string.ascii_uppercase + string.digits, k = size))


async def get_ip_info(ip: str):

    async with aiohttp.ClientSession() as session:
        response = await session.request('GET', f'http://ipwho.is/{ip}')
        response.raise_for_status()
        data = json.loads(await response.read())

    return data

async def get_ip_location_description(ip: str):

    if ip == '127.0.0.1':
        return 'Athens, Attika, Greece', 'Europe/Athens'

    data = await get_ip_info(ip)

    location = '{city}, {region}, {country}'.format(**data)

    return location, data['timezone']['id']

_SPACE_TIME_CONTEXT_TEMPLATE = """
Date: {date}
Time: {time}
Location: {location}
"""

async def get_spacetime_context(ip: str):

    location, timezone = await get_ip_location_description(ip)

    now = datetime.datetime.now(datetime.timezone.utc).astimezone(zoneinfo.ZoneInfo(timezone))

    date_text = now.strftime('%Y-%m-%d')
    time_text = now.strftime('%H:%M')

    context = _SPACE_TIME_CONTEXT_TEMPLATE.format(date = date_text, time = time_text, location = location)

    return inspect.cleandoc(context)


def mini_json(data) -> str:

    return json.dumps(data, separators = (',', ':'))


def filelike_to_pdf(file_like, file_type):

    if file_type.startswith("image/"):
        img = PIL.Image.open(file_like).convert("RGB")
        output = io.BytesIO()
        img.save(output, "PDF")
        return output.getvalue()

    if file_type == "text/plain":
        text = file_like.read().decode("utf-8")
        img = PIL.Image.new("RGB", (595, 842), "white")  # A4 page at ~72dpi
        draw = PIL.ImageDraw.Draw(img)
        draw.text((40, 40), text, fill="black")
        output = io.BytesIO()
        img.save(output, "PDF")
        return output.getvalue()

    raise ValueError("Only image/* and text/plain are supported.")

def base64_to_pdf_base64(data_b64, mimetype):

    file_like = io.BytesIO(base64.b64decode(data_b64))

    pdf_bytes = filelike_to_pdf(file_like, mimetype)

    return base64.b64encode(pdf_bytes).decode("utf-8")