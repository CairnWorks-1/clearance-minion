from datetime import datetime

from dateutil import parser as dateparser
from prompt_toolkit import prompt
from tabulate import tabulate

from .fetch import fetch_title
from .slug import slugify


def build(urls: list[str], when: str) -> str:
    stamp = dateparser.parse(when) if when else datetime.now()
    rows = [(slugify(fetch_title(u)), u, stamp.date().isoformat()) for u in urls]
    return tabulate(rows, headers=["slug", "url", "added"])


def interactive() -> None:
    urls = prompt("URLs (space separated): ").split()
    print(build(urls, ""))
