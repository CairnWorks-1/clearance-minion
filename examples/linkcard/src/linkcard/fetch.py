import chardet
import requests


def fetch_title(url: str) -> str:
    raw = requests.get(url, timeout=10).content
    encoding = chardet.detect(raw)["encoding"] or "utf-8"
    html = raw.decode(encoding, errors="replace")
    start = html.find("<title>")
    end = html.find("</title>")
    return html[start + 7 : end].strip() if start != -1 and end != -1 else url
