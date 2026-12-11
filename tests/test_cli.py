"""CLI paths that need no model: replaying recorded receipts and --no-agent prompts."""

from __future__ import annotations

from pathlib import Path

import pytest

from clearance.cli import main, make_approval

ROOT = Path(__file__).resolve().parents[1]
RECEIPTS = sorted((ROOT / "receipts").rglob("*.json"))


@pytest.mark.parametrize("receipt", RECEIPTS, ids=lambda p: str(p.relative_to(ROOT / "receipts")))
def test_replay_reads_every_shipped_receipt(receipt: Path, capsys) -> None:
    assert main(["replay", str(receipt)]) == 0
    out = capsys.readouterr().out
    assert "no model is called" in out
    assert "verdict:" in out


def test_replay_demo_receipt_shows_retry_and_writer_turn(capsys) -> None:
    assert main(["replay", str(ROOT / "receipts/demo/linkcard-agent-approved.json")]) == 0
    out = capsys.readouterr().out
    assert "identify-retry (license-reader)" in out
    assert "prompt_toolkit:ok" in out
    assert "error_code=act_closure_unverified" in out
    assert "DEPENDENCIES.md written in that run: True" in out


def test_replay_missing_file_fails_cleanly(tmp_path: Path, capsys) -> None:
    assert main(["replay", str(tmp_path / "nope.json")]) == 2
    assert "cannot read receipt" in capsys.readouterr().out


@pytest.mark.parametrize("approval_id,header", [
    ("local", "Clearance asks before writing"),
    ("direct", "Clearance asks before writing"),
    ("SuVlahPP03XLUZ0TyMs4XVmhlGdPwFb3", "OpenMinion asks for approval"),
])
def test_approval_header_names_who_is_asking(approval_id: str, header: str, capsys) -> None:
    decide = make_approval("no", {"content": "# Dependencies\n"})
    assert decide("write_disclosure", {"filename": "DEPENDENCIES.md"}, approval_id) is False
    out = capsys.readouterr().out
    assert header in out
    if approval_id in {"local", "direct"}:
        assert "OpenMinion asks" not in out
