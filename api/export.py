import os
import playwright.async_api
import qrcode
import io
import base64
import datetime

_AVIATION_ORDER_TEMPLATE_BASE = os.path.join(os.path.dirname(__file__), 'export', 'aviation_order')

_AVIATION_ORDER_STYLE_PATH = os.path.join(_AVIATION_ORDER_TEMPLATE_BASE, 'style.css')

with open(_AVIATION_ORDER_STYLE_PATH) as file:
    _AVIATION_ORDER_STYLE = file.read()

_HTML_ELEMENT_BASE = \
"""
<!DOCTYPE html>
<html>
<head>
<style>
{style}
</style>
</head>
<body>
{body}
</div>
</body>
</html>
"""

def _make_html_datetime(data: str) -> str:

    return datetime.datetime.fromisoformat(data).strftime('%Y-%m-%d %H:%M')

def _make_html_duration(data: str) -> str:

    data = data.replace('P', '').replace('T', '')

    designators = ('D', 'H', 'M', 'S')

    parts = [data]

    for designator in designators:
        data = parts[- 1]
        try:
            index = data.index(designator)
        except ValueError:
            continue
        this, rest = data[:index], data[index + 1:]
        this = this.rjust(2, '0') + designator
        parts[-1] = rest
        parts.insert(- 1, this)

    del parts[- 1]

    return ' '.join(parts)

    
def _make_html_table(data: list[dict[str, str]]):

    keys = tuple(data[0].keys())

    head = f'<thead><tr>{''.join(f'<th>{text}</th>' for text in keys)}</tr></thead>'

    body = f'<tbody>{''.join(f'<tr>{''.join(f'<td>{row[key]}</td>' for key in keys)}</tr>' for row in data)}</tbody>'

    return f'<table>{head}{body}</table>'


def _make_html_qr(text: str) -> str:

    qr = qrcode.QRCode(version = 1, box_size = 10, border = 0)

    qr.add_data(text)
    qr.make(fit = True)

    qr_img = qr.make_image()
    qr_buffer = io.BytesIO()
    qr_img.save(qr_buffer, format = 'PNG')

    qr_buffer.seek(0)

    qr_text = base64.b64encode(qr_buffer.read()).decode('utf-8')
    
    return f'<img class="qr" src="data:image/png;base64,{qr_text}" alt="QR Code">'


async def aviation_order_html(order, qr_url = None) -> str:

    reference = order['booking_references'][0]

    title_airline = f'<div class="title-airline">{reference['carrier']['name']}</div>'

    title_reference_code = f'<div class="title-reference-code">PNR: {reference['booking_reference']}</div>'

    title_reference_time = f'<div class="title-reference-datetime">{_make_html_datetime(order['created_at'])}</div>'
    title_reference = f'<div class="title-reference">{title_reference_code}{title_reference_time}</div>'

    title = f'<div class="title">{title_airline}{title_reference}</div>'

    head_parts = [title]

    if qr_url:
        head_parts.append(_make_html_qr(qr_url))

    head = f'<div class="head">{''.join(head_parts)}</div>'

    payment = _make_html_table(
        [
            {
                'Fare': order['base_amount'], 
                'Tax': order['tax_amount'], 
                'Total': order['total_amount']}
        ]
    )

    persons = _make_html_table(
        [
            {
                'Name': f'{person['family_name']}, {person['given_name']}',
                'Born': f'{person['born_on']}',
                'Gender': 'Male' if person['gender'] == 'm' else 'Female',
                'Type': person['type'].title()
            }
            for person in order['passengers']
        ]
    )

    flights = _make_html_table(
        [
            {
                'Origin': flight['origin']['name'],
                'Departure': _make_html_datetime(flight['departing_at']),
                'Destination': flight['destination']['name'],
                'Arrival': _make_html_datetime(flight['arriving_at']),
                'Duration': _make_html_duration(flight['duration']),
                'Airline': flight['operating_carrier']['name'],
            }
            for slice in order['slices'] for flight in slice['segments']
        ]
    )

    body = f'<div class="body">{head}{payment}{persons}{flights}</div>'

    return _HTML_ELEMENT_BASE.format(style = _AVIATION_ORDER_STYLE, body = body)

async def _get_pdf(html: str) -> bytes:

    async with playwright.async_api.async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.set_content(html, wait_until = "load")
        await page.wait_for_load_state("networkidle")
        await page.wait_for_function("document.fonts && document.fonts.status === 'loaded'")
        data = await page.pdf(print_background = True, prefer_css_page_size = True, landscape = True)

    return data

async def aviation_order(order, **kwargs) -> bytes:

    html = await aviation_order_html(order, **kwargs)

    return await _get_pdf(html)

async def accomodation_order_html(order, qr_url = None) -> str:

    order = order['booking']

    title_hotel = f'<div class="title-hotel">{order['hotel']['name']}</div>'

    title_reference_code = f'<div class="title-reference-code">REF: {order['reference']}</div>'

    title_reference_status = f'<div class="title-reference-status">{order['status']}</div>'
    title_reference = f'<div class="title-reference">{title_reference_code}{title_reference_status}</div>'

    title = f'<div class="title">{title_hotel}{title_reference}</div>'

    head_parts = [title]

    if qr_url:
        head_parts.append(_make_html_qr(qr_url))

    head = f'<div class="head">{''.join(head_parts)}</div>'

    payment = _make_html_table(
        [
            {
                'Total': order['totalNet'], 
                'Pending': order['pendingAmount'],
                'Invoicing': order['invoiceCompany']['registrationNumber']
            }
        ]
    )


    details = _make_html_table(
        [
            {
                'Check-In': order['hotel']['checkIn'],
                'Check-Out': order['hotel']['checkOut'],
                'Rooms': len(order['hotel']['rooms']),
                'Persons': sum(len(room['paxes']) for room in order['hotel']['rooms']),
                'Holder': f'{order['holder']['surname']}, {order['holder']['name']}'
            }
        ]
    )

    body = f'<div class="body">{head}{payment}{details}</div>'

    return _HTML_ELEMENT_BASE.format(style = _AVIATION_ORDER_STYLE, body = body)

async def accomodation_order(order, **kwargs) -> bytes:

    html = await accomodation_order_html(order, **kwargs)

    return await _get_pdf(html)