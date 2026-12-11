from clearance import spdx


def test_license_expression_wins():
    n = spdx.normalize("Apache-2.0 OR BSD-3-Clause", "MIT", ["MIT License"])
    assert n.spdx == "Apache-2.0 OR BSD-3-Clause"
    assert n.basis == "license-expression" and not n.ambiguous


def test_classifier_alias():
    n = spdx.normalize(None, None, ["MIT License"])
    assert (n.spdx, n.basis, n.ambiguous) == ("MIT", "classifier", False)


def test_vague_field_resolved_by_specific_classifier():
    # Unidecode: License "GPL" + "GPLv2+" classifier
    n = spdx.normalize(None, "GPL", ["GNU General Public License v2 or later (GPLv2+)"])
    assert n.spdx == "GPL-2.0-or-later" and not n.ambiguous


def test_exact_field_beats_same_family_classifier():
    # yamllint: License "GPL-3.0-or-later" + "GPLv3" classifier
    n = spdx.normalize(None, "GPL-3.0-or-later", ["GNU General Public License v3 (GPLv3)"])
    assert n.spdx == "GPL-3.0-or-later" and n.basis == "license-field"


def test_bsd_classifier_alone_is_ambiguous():
    n = spdx.normalize(None, None, ["BSD License"])
    assert n.ambiguous and n.spdx == "BSD"


def test_disagreeing_metadata_is_ambiguous():
    # python-dateutil: "Dual License" + BSD + Apache classifiers
    n = spdx.normalize(None, "Dual License", ["BSD License", "Apache Software License"])
    assert n.ambiguous and n.spdx is None


def test_free_text_field_is_ambiguous():
    n = spdx.normalize(None, "Copyright (c) 2020\n\nPermission is hereby granted, free of charge, " * 3, [])
    assert n.ambiguous and "free text" in n.note


def test_no_metadata():
    n = spdx.normalize(None, None, [])
    assert n.ambiguous and n.note == "no license metadata"


def test_families():
    assert spdx.family("MIT") == "permissive"
    assert spdx.family("MPL-2.0") == "weak-copyleft"
    assert spdx.family("LGPL-2.1-or-later") == "weak-copyleft"
    assert spdx.family("GPL-3.0-only") == "strong-copyleft"
    assert spdx.family("AGPL-3.0-or-later") == "strong-copyleft"
    assert spdx.family("Artistic-1.0") == "unknown"


def test_expression_family_or_takes_best_and_takes_worst():
    assert spdx.expression_family("GPL-2.0-or-later OR MIT") == "permissive"
    assert spdx.expression_family("MIT AND GPL-3.0-only") == "strong-copyleft"
    assert spdx.expression_family("(MIT OR GPL-2.0-only) AND MPL-2.0") == "weak-copyleft"
    assert spdx.expression_family("GPL-2.0-or-later WITH Classpath-exception-2.0") == "strong-copyleft"
    assert spdx.expression_family("") == "unknown"


BSD3 = """Copyright (c) 2014, Someone
Redistribution and use in source and binary forms, with or without modification,
are permitted provided that the following conditions are met:
* Neither the name of the copyright holder nor the names of its contributors may
  be used to endorse or promote products derived from this software."""

MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software")"""


def test_fingerprints():
    assert spdx.fingerprint_supports("BSD-3-Clause", BSD3) is True
    assert spdx.fingerprint_supports("BSD-2-Clause", BSD3) is False
    assert spdx.fingerprint_supports("MIT", MIT) is True
    assert spdx.fingerprint_supports("MIT", BSD3) is False
    assert spdx.fingerprint_supports("Artistic-1.0", MIT) is None


def test_mpl_secondary_licenses_are_not_extra_licenses():
    text = (
        "Mozilla Public License Version 2.0\n1.12. \"Secondary License\" means either the GNU General "
        "Public License, Version 2.0, the GNU Lesser General Public License, Version 2.1, the GNU Affero "
        "General Public License, Version 3.0, or any later versions of those licenses."
    )
    assert spdx.also_matches(["MPL-2.0"], text) == []
