import re
from urllib.parse import quote, urlencode

MESSAGE = (
    "Hola {nombre}, te escribimos de Vita. Hace un tiempo que no nos visitás "
    "y nos encantaría verte de nuevo. Cuando puedas, te reservamos un turno."
)


def whatsapp_url(phone, nombre):
    number = _paraguay_mobile(phone)
    if number is None:
        return ""
    text = MESSAGE.format(nombre=nombre)
    return f"https://wa.me/{number}?{urlencode({'text': text}, quote_via=quote)}"


def _paraguay_mobile(phone):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("595"):
        number = digits
    elif digits.startswith("0"):
        number = "595" + digits[1:]
    elif len(digits) == 9:
        number = "595" + digits
    else:
        return None
    if len(number) == 12 and number.startswith("595"):
        return number
    return None
