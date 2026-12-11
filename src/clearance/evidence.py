"""Collect license evidence for one package from installed metadata (or PyPI)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from importlib import metadata
from pathlib import Path, PurePosixPath

LICENSE_FILE_HINTS = ("license", "licence", "copying", "notice")
TEXT_LIMIT = 8000  # enough for multi-license files (dateutil's BSD part starts at ~1850)


@dataclass
class Evidence:
    package: str
    version: str | None
    license_expression: str | None = None
    license_field: str | None = None
    classifiers: list[str] = field(default_factory=list)
    license_files: list[str] = field(default_factory=list)
    license_text: str = ""  # most likely license file, first TEXT_LIMIT characters
    source: str = "installed-metadata"

    def as_dict(self) -> dict:
        return asdict(self)


def _license_classifiers(meta) -> list[str]:
    out = []
    for c in meta.get_all("Classifier") or []:
        if c.startswith("License ::"):
            out.append(c.split("::")[-1].strip())
    return out


def _license_file_paths(dist: metadata.Distribution) -> list:
    hits = []
    for f in dist.files or []:
        name = PurePosixPath(str(f)).name.lower()
        parts = PurePosixPath(str(f)).parts
        in_meta = parts and parts[0].endswith(".dist-info")
        if in_meta and name.startswith(LICENSE_FILE_HINTS):
            hits.append(f)
    # LICENSE before NOTICE/AUTHORS; shorter paths first
    hits.sort(key=lambda f: (not PurePosixPath(str(f)).name.lower().startswith(("license", "licence", "copying")), len(str(f))))
    return hits


def from_distribution(dist: metadata.Distribution) -> Evidence:
    meta = dist.metadata
    field_value = meta.get("License")
    if field_value and field_value.strip().upper() in {"UNKNOWN", ""}:
        field_value = None
    files = _license_file_paths(dist)
    text = ""
    for f in files:
        try:
            text = Path(f.locate()).read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        if text.strip():
            break
    if not text and field_value and len(field_value) > 80:
        text = field_value  # some projects paste the whole license into metadata
    return Evidence(
        package=str(meta.get("Name")),
        version=dist.version,
        license_expression=(meta.get("License-Expression") or None),
        license_field=field_value,
        classifiers=_license_classifiers(meta),
        license_files=[PurePosixPath(str(f)).name for f in files],
        license_text=text.strip()[:TEXT_LIMIT],
    )


def from_pypi(name: str, version: str | None, timeout: float = 10.0) -> Evidence | None:
    """Fetch evidence for a package that is declared but not installed."""

    path = f"{name}/{version}/json" if version else f"{name}/json"
    url = f"https://pypi.org/pypi/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "clearance-minion/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            info = json.load(resp)["info"]
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
        return None
    lic = info.get("license") or None
    return Evidence(
        package=info.get("name", name),
        version=info.get("version"),
        license_expression=info.get("license_expression") or None,
        license_field=lic,
        classifiers=[
            c.split("::")[-1].strip()
            for c in info.get("classifiers", [])
            if c.startswith("License ::")
        ],
        license_files=[],
        license_text=(lic or "")[:TEXT_LIMIT] if lic and len(lic) > 80 else "",
        source="pypi-json",
    )
