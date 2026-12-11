"""Turn a license family and a dependency scope into a verdict.

The policy is deliberately simple and conservative. It is not legal advice:
anything it cannot place goes to ``review`` for a human.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CLEAR = "clear"
CONDITIONS = "conditions"
REVIEW = "review"
BLOCKED = "blocked"
ACCEPTED = "accepted"

VERDICT_ORDER = [BLOCKED, REVIEW, CONDITIONS, ACCEPTED, CLEAR]

OBLIGATIONS = {
    "permissive": "Keep the upstream copyright and license notice.",
    "weak-copyleft": (
        "Use it unmodified as a separate package; keep its license notice; "
        "share source for any files of it you change."
    ),
}


@dataclass
class Policy:
    target: str = "MIT"
    accept: dict[str, str] = field(default_factory=dict)  # package -> reason

    @classmethod
    def load(cls, project: Path) -> "Policy":
        path = project / "clearance.toml"
        if not path.is_file():
            return cls()
        data = tomllib.loads(path.read_text(encoding="utf-8")).get("clearance", {})
        accept = {
            str(item["package"]).lower(): str(item.get("reason", "accepted by maintainer"))
            for item in data.get("accept", [])
            if "package" in item
        }
        return cls(target=str(data.get("target", "MIT")), accept=accept)


def verdict_for(family: str, scope: str, package: str, policy: Policy) -> tuple[str, str]:
    """Return (verdict, reason)."""

    if package.lower() in policy.accept:
        return ACCEPTED, policy.accept[package.lower()]
    if family == "permissive":
        return CLEAR, OBLIGATIONS["permissive"]
    if family == "weak-copyleft":
        return CONDITIONS, OBLIGATIONS["weak-copyleft"]
    if family == "strong-copyleft":
        if scope == "dev":
            return CLEAR, "Strong copyleft, but only a development tool; it is not shipped."
        return BLOCKED, (
            f"Strong copyleft at {scope} scope conflicts with distributing this "
            f"project under {policy.target}."
        )
    return REVIEW, "License could not be identified with confidence."


def overall(verdicts: list[str]) -> str:
    for v in VERDICT_ORDER:
        if v in verdicts:
            return {BLOCKED: "blocked", REVIEW: "needs review"}.get(v, "clear to ship")
    return "clear to ship"
