import re

from unidecode import unidecode


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unidecode(title).lower()).strip("-")
