from pathlib import Path

import pytest

from clearance import policy, spdx
from clearance.agent import LicenseCall, retryable, verify_call
from clearance.evidence import Evidence
from clearance.pipeline import check_advice
from clearance.report import Result, Row, render_markdown

BSD3 = (
    "Copyright (c) 2014, Jonathan Slenders\nAll rights reserved.\n\n"
    "Redistribution and use in source and binary forms, with or without modification,\n"
    "are permitted provided that the following conditions are met:\n"
    "* Neither the name of the {organization} nor the names of its contributors may be used"
)


def ev(text: str = BSD3) -> Evidence:
    return Evidence(package="prompt_toolkit", version="3.0.52", classifiers=["BSD License"], license_text=text)


# --- verification of the model's answer ------------------------------------


def test_verified_answer():
    ok, why = verify_call(LicenseCall(spdx="BSD-3-Clause", quote="Neither the name of the"), ev())
    assert ok, why


def test_wrong_variant_rejected():
    ok, why = verify_call(LicenseCall(spdx="BSD-2-Clause", quote="Neither the name of the"), ev())
    assert not ok and "fingerprint" in why


def test_invented_quote_rejected():
    ok, why = verify_call(LicenseCall(spdx="BSD-3-Clause", quote="licensed under the BSD license"), ev())
    assert not ok and "quoted phrase" in why


def test_quote_matching_ignores_whitespace_and_case():
    ok, _ = verify_call(
        LicenseCall(spdx="BSD-3-Clause", quote="redistribution and use in source   and binary\nforms"), ev()
    )
    assert ok


def test_unknown_license_goes_to_human():
    ok, why = verify_call(LicenseCall(spdx="Artistic-1.0", quote="Neither the name of the"), ev())
    assert not ok and "needs a human" in why


def test_compound_answer_needs_every_fingerprint():
    text = BSD3 + "\nLicensed under the Apache License, Version 2.0"
    assert verify_call(LicenseCall(spdx="Apache-2.0 AND BSD-3-Clause", quote="Apache License, Version 2.0"), ev(text))[0]
    assert not verify_call(LicenseCall(spdx="Apache-2.0 AND MIT", quote="Apache License, Version 2.0"), ev(text))[0]


# --- policy ------------------------------------------------------------------


@pytest.mark.parametrize(
    "family,scope,expected",
    [
        ("permissive", "runtime", policy.CLEAR),
        ("weak-copyleft", "runtime", policy.CONDITIONS),
        ("strong-copyleft", "runtime", policy.BLOCKED),
        ("strong-copyleft", "optional:cli", policy.BLOCKED),
        ("strong-copyleft", "dev", policy.CLEAR),
        ("unknown", "runtime", policy.REVIEW),
    ],
)
def test_verdicts(family, scope, expected):
    assert policy.verdict_for(family, scope, "pkg", policy.Policy())[0] == expected


def test_accept_list_from_clearance_toml(tmp_path: Path):
    (tmp_path / "clearance.toml").write_text(
        '[clearance]\ntarget = "Apache-2.0"\n[[clearance.accept]]\npackage = "Unidecode"\nreason = "replaced in v0.4"\n'
    )
    pol = policy.Policy.load(tmp_path)
    assert pol.target == "Apache-2.0"
    assert policy.verdict_for("strong-copyleft", "runtime", "unidecode", pol) == (policy.ACCEPTED, "replaced in v0.4")


def test_overall():
    assert policy.overall(["clear", "conditions"]) == "clear to ship"
    assert policy.overall(["clear", "review"]) == "needs review"
    assert policy.overall(["review", "blocked"]) == "blocked"


# --- the application vetoes advice the facts do not allow ------------------------


def row(family: str, scope: str = "runtime") -> Row:
    return Row("pkg", "1.0", scope, True, None, [], "X", "license-field", family, "blocked", "")


def test_dev_only_rejected_for_runtime_dependency():
    ok, why = check_advice(row("strong-copyleft"), "dev-only")
    assert not ok and "runtime" in why


def test_dev_only_allowed_for_dev_dependency():
    assert check_advice(row("strong-copyleft", "dev"), "dev-only")[0]


def test_keep_with_notice_rejected_for_gpl():
    assert not check_advice(row("strong-copyleft"), "keep-with-notice")[0]
    assert check_advice(row("weak-copyleft"), "keep-with-notice")[0]


def test_replace_always_allowed_for_gpl():
    assert check_advice(row("strong-copyleft"), "replace")[0]


# --- report --------------------------------------------------------------------------


def test_markdown_lists_flagged_and_tables():
    rows = [
        Row("Unidecode", "1.4.0", "runtime", True, None, ["src/slug.py"], "GPL-2.0-or-later", "classifier",
            "strong-copyleft", "blocked", "Strong copyleft.", advice="replace", advice_reason="Use a permissive transliterator."),
        Row("certifi", "2026.11.20", "runtime", False, "requests", [], "MPL-2.0", "license-field",
            "weak-copyleft", "conditions", "Use it unmodified."),
        Row("prompt_toolkit", "3.0.52", "runtime", True, None, [], "BSD-3-Clause", "agent-verified",
            "permissive", "clear", "Keep notice.", note='quote: "Neither the name"'),
    ]
    md = render_markdown(Result("linkcard", "MIT", "blocked", rows, model="m"), "2026-12-12")
    assert "**Verdict: blocked.** 3 packages" in md
    assert "## Needs attention" in md and "Suggested action: **replace**" in md
    assert "## Conditions to follow" in md and "certifi" in md
    assert "| prompt_toolkit | 3.0.52 | runtime | BSD-3-Clause | agent, verified against license text |" in md
    assert "| certifi | 2026.11.20 | runtime | MPL-2.0 | metadata (License field) | conditions | requests |" in md
    assert "not legal advice" in md


GPL2_HEAD = (
    "GNU GENERAL PUBLIC LICENSE\nVersion 2, June 1991\n\nPreamble\n\nThe licenses for most software are "
    "designed to take away your freedom to share and change it. By contrast, the GNU General Public "
    "License is intended to guarantee your freedom to share and change free software. (Some other Free "
    "Software Foundation software is covered by the GNU Lesser General Public License instead.)"
)
LGPL21_HEAD = (
    "GNU LESSER GENERAL PUBLIC LICENSE\nVersion 2.1, February 1999\n\nThis is the first released version "
    "of the Lesser GPL. It also counts as the successor of the GNU Library Public License, version 2."
)
DATEUTIL_LIKE = (
    "Copyright 2017- Paul Ganssle\n\nLicensed under the Apache License, Version 2.0 (the \"License\"); "
    "you may not use this file except in compliance with the License.\n\nThe above license applies to "
    "all contributions after 2017-12-01.\n\nCopyright (c) 2003-2011 - Gustavo Niemeyer\n\nRedistribution "
    "and use in source and binary forms, with or without modification, are permitted provided that ... "
    "Neither the name of the copyright holder nor the names of its contributors may be used to endorse"
)


def test_gpl2_preamble_mentioning_lesser_gpl_still_matches_gpl2():
    assert spdx.fingerprint_supports("GPL-2.0-or-later", GPL2_HEAD) is True
    assert spdx.fingerprint_supports("LGPL-2.1-or-later", LGPL21_HEAD) is True
    assert spdx.fingerprint_supports("GPL-2.0-or-later", LGPL21_HEAD) is False


def test_incomplete_answer_is_rejected_and_retryable():
    text = Evidence(package="python-dateutil", version="2.9.0", license_text=DATEUTIL_LIKE)
    ok, why = verify_call(LicenseCall(spdx="Apache-2.0", quote="Licensed under the Apache License, Version 2.0"), text)
    assert not ok and "BSD-3-Clause" in why and retryable(why)
    ok, why = verify_call(
        LicenseCall(spdx="Apache-2.0 AND BSD-3-Clause", quote="Licensed under the Apache License, Version 2.0"), text
    )
    assert ok, why


def test_excerpt_keeps_head_and_tail():
    from clearance.agent import excerpt

    text = "HEAD " * 200 + "Neither the name of the copyright holder" + " TAIL"
    out = excerpt(text, limit=300)
    assert out.startswith("HEAD") and "omitted" in out and out.endswith("TAIL")
    assert "Neither the name" in out and len(out) < 400
    assert excerpt("short text", limit=300) == "short text"


def test_fingerprint_rejection_says_why():
    ok, why = verify_call(LicenseCall(spdx="MIT", quote="Neither the name of the"), ev())
    assert not ok and "'permission is hereby granted, free of charge'; this one does not" in why
    assert spdx.explain_mismatch("BSD-2-Clause", BSD3) == "a BSD-2-Clause text does not contain 'neither the name'; this one does"
