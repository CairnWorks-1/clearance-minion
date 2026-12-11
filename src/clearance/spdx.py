"""Deterministic SPDX helpers: aliases, expression parsing and text fingerprints.

Nothing in this module calls a model. The agent is only consulted when these
rules cannot name a single SPDX identifier, and its answer is checked against
``fingerprint_supports`` before the application accepts it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Short license strings seen in the ``License`` metadata field.
FIELD_ALIASES: dict[str, str] = {
    "mit": "MIT",
    "mit license": "MIT",
    "the mit license": "MIT",
    "mit-0": "MIT-0",
    "expat": "MIT",
    "bsd": "BSD",  # variant unknown on purpose
    "bsd license": "BSD",
    "new bsd": "BSD-3-Clause",
    "new bsd license": "BSD-3-Clause",
    "modified bsd": "BSD-3-Clause",
    "bsd-3-clause": "BSD-3-Clause",
    "3-clause bsd": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "simplified bsd": "BSD-2-Clause",
    "2-clause bsd": "BSD-2-Clause",
    "apache": "Apache-2.0",
    "apache 2": "Apache-2.0",
    "apache 2.0": "Apache-2.0",
    "apache-2": "Apache-2.0",
    "apache-2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "apache software license 2.0": "Apache-2.0",
    "isc": "ISC",
    "isc license": "ISC",
    "isc license (iscl)": "ISC",
    "mpl-2.0": "MPL-2.0",
    "mpl 2.0": "MPL-2.0",
    "mozilla public license 2.0": "MPL-2.0",
    "psf": "PSF-2.0",
    "psf-2.0": "PSF-2.0",
    "psf license": "PSF-2.0",
    "python software foundation license": "PSF-2.0",
    "unlicense": "Unlicense",
    "the unlicense": "Unlicense",
    "0bsd": "0BSD",
    "zlib": "Zlib",
    "lgpl": "LGPL",
    "lgplv2": "LGPL-2.1-only",
    "lgplv2+": "LGPL-2.1-or-later",
    "lgplv3": "LGPL-3.0-only",
    "lgplv3+": "LGPL-3.0-or-later",
    "gpl": "GPL",
    "gplv2": "GPL-2.0-only",
    "gplv2+": "GPL-2.0-or-later",
    "gplv3": "GPL-3.0-only",
    "gplv3+": "GPL-3.0-or-later",
    "agplv3": "AGPL-3.0-only",
    "agplv3+": "AGPL-3.0-or-later",
}

# Trove classifiers, keyed by the text after the final "::".
CLASSIFIER_ALIASES: dict[str, str] = {
    "MIT License": "MIT",
    "MIT No Attribution License (MIT-0)": "MIT-0",
    "BSD License": "BSD",  # variant unknown
    "Apache Software License": "Apache-2.0",
    "ISC License (ISCL)": "ISC",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
    "Zero-Clause BSD (0BSD)": "0BSD",
    "zlib/libpng License": "Zlib",
    "Boost Software License 1.0 (BSL-1.0)": "BSL-1.0",
    "Historical Permission Notice and Disclaimer (HPND)": "HPND",
    "GNU Lesser General Public License v2 (LGPLv2)": "LGPL-2.0-only",
    "GNU Lesser General Public License v2 or later (LGPLv2+)": "LGPL-2.0-or-later",
    "GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0-only",
    "GNU Lesser General Public License v3 or later (LGPLv3+)": "LGPL-3.0-or-later",
    "GNU Library or Lesser General Public License (LGPL)": "LGPL",
    "GNU General Public License (GPL)": "GPL",
    "GNU General Public License v2 (GPLv2)": "GPL-2.0-only",
    "GNU General Public License v2 or later (GPLv2+)": "GPL-2.0-or-later",
    "GNU General Public License v3 (GPLv3)": "GPL-3.0-only",
    "GNU General Public License v3 or later (GPLv3+)": "GPL-3.0-or-later",
    "GNU Affero General Public License v3": "AGPL-3.0-only",
    "GNU Affero General Public License v3 or later (AGPLv3+)": "AGPL-3.0-or-later",
    "Eclipse Public License 2.0 (EPL-2.0)": "EPL-2.0",
    "Artistic License": "Artistic-2.0",
    "Public Domain": "LicenseRef-Public-Domain",
}

# Identifiers that name a family but not a specific license. They always need
# more evidence (license text) before a verdict.
AMBIGUOUS_IDS = {"BSD", "LGPL", "GPL"}

PERMISSIVE = {
    "MIT",
    "MIT-0",
    "MIT-CMU",
    "X11",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "0BSD",
    "Apache-2.0",
    "ISC",
    "PSF-2.0",
    "Python-2.0",
    "Unlicense",
    "Zlib",
    "BSL-1.0",
    "HPND",
    "CC0-1.0",
    "LicenseRef-Public-Domain",
}
WEAK_COPYLEFT_PREFIXES = ("MPL-", "LGPL-", "EPL-", "CDDL-")
STRONG_COPYLEFT_PREFIXES = ("GPL-", "AGPL-", "SSPL-", "OSL-", "EUPL-")

SPDX_TOKEN = re.compile(r"\(|\)|[A-Za-z0-9.+\-:]+")


@dataclass(frozen=True)
class Normalized:
    """Result of deterministic normalization."""

    spdx: str | None
    basis: str  # "license-expression" | "license-field" | "classifier" | "none"
    ambiguous: bool
    note: str = ""


def family(spdx_id: str) -> str:
    """Return ``permissive``, ``weak-copyleft``, ``strong-copyleft`` or ``unknown``."""

    ident = spdx_id.strip()
    base = ident.split(" WITH ")[0].strip()
    if base in PERMISSIVE:
        return "permissive"
    if base.startswith(WEAK_COPYLEFT_PREFIXES) or base == "LGPL":
        return "weak-copyleft"
    if base.startswith(STRONG_COPYLEFT_PREFIXES) or base == "GPL":
        return "strong-copyleft"
    return "unknown"


_RANK = {"permissive": 0, "weak-copyleft": 1, "unknown": 2, "strong-copyleft": 3}


def expression_family(expression: str) -> str:
    """Classify an SPDX expression. ``OR`` takes the best option, ``AND`` the worst."""

    tokens = SPDX_TOKEN.findall(expression)
    pos = 0

    def parse_or() -> str:
        nonlocal pos
        best = parse_and()
        while pos < len(tokens) and tokens[pos].upper() == "OR":
            pos += 1
            other = parse_and()
            if _RANK[other] < _RANK[best]:
                best = other
        return best

    def parse_and() -> str:
        nonlocal pos
        worst = parse_atom()
        while pos < len(tokens) and tokens[pos].upper() == "AND":
            pos += 1
            other = parse_atom()
            if _RANK[other] > _RANK[worst]:
                worst = other
        return worst

    def parse_atom() -> str:
        nonlocal pos
        if pos >= len(tokens):
            return "unknown"
        tok = tokens[pos]
        if tok == "(":
            pos += 1
            inner = parse_or()
            if pos < len(tokens) and tokens[pos] == ")":
                pos += 1
            return inner
        pos += 1
        ident = tok
        if pos < len(tokens) and tokens[pos].upper() == "WITH":
            pos += 2  # skip the exception id; it never makes a license stricter
        return family(ident)

    if not tokens:
        return "unknown"
    return parse_or()


def normalize(
    license_expression: str | None,
    license_field: str | None,
    classifiers: list[str],
) -> Normalized:
    """Name an SPDX identifier from metadata alone, or say why it cannot."""

    if license_expression and license_expression.strip():
        return Normalized(license_expression.strip(), "license-expression", False)

    field = (license_field or "").strip()
    field_id: str | None = None
    if field and len(field) <= 80 and "\n" not in field:
        field_id = FIELD_ALIASES.get(field.lower())
        if field_id is None and SPDX_TOKEN.fullmatch(field) and family(field) != "unknown":
            field_id = field

    classifier_ids = sorted(
        {CLASSIFIER_ALIASES[c] for c in classifiers if c in CLASSIFIER_ALIASES}
    )

    candidates = set(classifier_ids)
    if field_id:
        candidates.add(field_id)

    if not candidates:
        if field and (len(field) > 80 or "\n" in field):
            return Normalized(None, "none", True, "License field holds free text")
        if field:
            return Normalized(None, "none", True, f"unrecognised License field {field!r}")
        return Normalized(None, "none", True, "no license metadata")

    # "BSD" plus "BSD-3-Clause" is consistent: keep the specific one.
    specific = {c for c in candidates if c not in AMBIGUOUS_IDS}
    vague = candidates - specific
    if len(specific) == 1 and all(
        next(iter(specific)).startswith(v) for v in vague
    ):
        basis = "license-field" if field_id in specific else "classifier"
        return Normalized(next(iter(specific)), basis, False)
    # An exact SPDX id in the License field wins over classifiers of the same
    # family (e.g. "GPL-3.0-or-later" with the "GPLv3" classifier).
    if (
        field_id
        and field_id not in AMBIGUOUS_IDS
        and SPDX_TOKEN.fullmatch(field)
        and all(family(c) == family(field_id) for c in candidates)
    ):
        return Normalized(field_id, "license-field", False)
    if not specific and len(vague) == 1:
        return Normalized(
            next(iter(vague)),
            "license-field" if field_id else "classifier",
            True,
            f"{next(iter(vague))} names a family, not a version or variant",
        )
    return Normalized(
        None, "none", True, "metadata disagrees: " + ", ".join(sorted(candidates))
    )


# Phrases that must appear in a license text before the application accepts a
# model's claim that the text is that license. Lower-cased, whitespace-folded.
_LGPL_TITLES = ("lesser general public license version", "library general public license version")

FINGERPRINTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # id: (all of these must appear, none of these may appear)
    "MIT": (("permission is hereby granted, free of charge",), ("neither the name",)),
    "BSD-3-Clause": (
        ("redistribution and use in source and binary forms", "neither the name"),
        (),
    ),
    "BSD-2-Clause": (
        ("redistribution and use in source and binary forms",),
        ("neither the name", "may be used to endorse"),
    ),
    "Apache-2.0": (("apache license", "version 2.0"), ()),
    "ISC": (("permission to use, copy, modify, and",), ("free of charge",)),
    "MPL-2.0": (("mozilla public license", "2.0"), ()),
    "PSF-2.0": (("python software foundation",), ()),
    # The GPL preamble itself mentions the Lesser GPL ("...covered by the GNU
    # Lesser General Public License instead"), so key on the LGPL *title*.
    "GPL-2.0-only": (("gnu general public license", "version 2"), _LGPL_TITLES),
    "GPL-2.0-or-later": (("gnu general public license", "version 2"), _LGPL_TITLES),
    "GPL-3.0-only": (("gnu general public license", "version 3"), _LGPL_TITLES),
    "GPL-3.0-or-later": (("gnu general public license", "version 3"), _LGPL_TITLES),
    "LGPL-2.1-only": (("gnu lesser general public license", "2.1"), ()),
    "LGPL-2.1-or-later": (("gnu lesser general public license", "2.1"), ()),
    "LGPL-3.0-only": (("gnu lesser general public license", "version 3"), ()),
    "LGPL-3.0-or-later": (("gnu lesser general public license", "version 3"), ()),
    "Unlicense": (("this is free and unencumbered software",), ()),
}


def fold(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def words(text: str) -> str:
    """Lower-case words only: punctuation, braces and line breaks do not matter."""

    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def fingerprint_supports(spdx_id: str, text: str) -> bool | None:
    """True/False when a fingerprint exists for ``spdx_id``; None when we cannot judge."""

    rule = FINGERPRINTS.get(spdx_id.strip())
    if rule is None:
        return None
    required, forbidden = rule
    folded = fold(text)
    if not all(phrase in folded for phrase in required):
        return False
    return not any(phrase in folded for phrase in forbidden)


def base_id(spdx_id: str) -> str:
    """Group ids that are variants of one license text (BSD-2/3, -only/-or-later)."""

    ident = spdx_id.strip()
    if ident.startswith("BSD-"):
        return "BSD"
    for suffix in ("-only", "-or-later"):
        if ident.endswith(suffix):
            return ident[: -len(suffix)]
    return ident


# License texts that name other licenses without granting them: MPL-2.0 lists
# the GPL family as "Secondary Licenses".
MENTIONS = {"MPL-2.0": {"GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0"}}


def also_matches(ids: list[str], text: str) -> list[str]:
    """Licenses whose fingerprint the text matches but the answer leaves out."""

    have = {base_id(i) for i in ids}
    found: dict[str, str] = {}
    for ident in FINGERPRINTS:
        group = base_id(ident)
        if group in have or group in found:
            continue
        if fingerprint_supports(ident, text):
            found[group] = ident
    explained = set().union(*(MENTIONS.get(g, set()) for g in have | set(found)))
    return [ident for group, ident in found.items() if group not in explained]


def explain_mismatch(spdx_id: str, text: str) -> str:
    """Say why a text fails a fingerprint, in words a model can act on."""

    required, forbidden = FINGERPRINTS[spdx_id.strip()]
    folded = fold(text)
    for phrase in required:
        if phrase not in folded:
            return f"a {spdx_id} text contains '{phrase}'; this one does not"
    for phrase in forbidden:
        if phrase in folded:
            return f"a {spdx_id} text does not contain '{phrase}'; this one does"
    return "fingerprint mismatch"
