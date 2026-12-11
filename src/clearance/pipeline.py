"""The Clearance workflow: inventory -> evidence -> agent -> verdicts -> approved write."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import evidence as ev_mod
from . import inventory, policy, spdx
from .report import Result, Row, render_markdown

DISCLOSURE = "DEPENDENCIES.md"
RETRY_TEMPERATURE = 0.8

# The rendered disclosure, exposed so an approval prompt can preview it.
PREVIEW: dict[str, str] = {}

Say = Callable[[str], None]


@dataclass
class Scan:
    project: Path
    packages: list[inventory.Package]
    evidence: dict[str, ev_mod.Evidence]
    rows: list[Row]
    ambiguous: list[str]  # package names (canonical) the metadata could not settle


def _row_from(pkg: inventory.Package, ev: ev_mod.Evidence | None, pol: policy.Policy) -> Row:
    if ev is None:
        norm = spdx.Normalized(None, "none", True, "package is not installed and no metadata was found")
    else:
        norm = spdx.normalize(ev.license_expression, ev.license_field, ev.classifiers)
    if norm.spdx and not norm.ambiguous:
        fam = spdx.expression_family(norm.spdx)
        verdict, reason = policy.verdict_for(fam, pkg.scope, pkg.display_name, pol)
        return Row(pkg.display_name, pkg.version, pkg.scope, pkg.direct, pkg.via, pkg.used_in,
                   norm.spdx, norm.basis, fam, verdict, reason)
    verdict, reason = policy.verdict_for("unknown", pkg.scope, pkg.display_name, pol)
    return Row(pkg.display_name, pkg.version, pkg.scope, pkg.direct, pkg.via, pkg.used_in,
               norm.spdx, "none", "unknown", verdict, reason, note=norm.note)


def scan(project: Path, env: Path | None = None, online: bool = False) -> Scan:
    """Deterministic part: no model involved."""

    project = project.resolve()
    pol = policy.Policy.load(project)
    declared = inventory.load_declared(project)
    dists = inventory.installed_distributions(inventory.find_site_packages(project, env))
    packages = inventory.resolve(declared, dists)
    inventory.attach_usage(packages, project)
    evidence: dict[str, ev_mod.Evidence] = {}
    for pkg in packages:
        if pkg.dist is not None:
            evidence[pkg.name] = ev_mod.from_distribution(pkg.dist)
        elif online:
            found = ev_mod.from_pypi(pkg.display_name, None)
            if found:
                evidence[pkg.name] = found
    rows = [_row_from(p, evidence.get(p.name), pol) for p in packages]
    ambiguous = [
        p.name
        for p, r in zip(packages, rows)
        if r.basis == "none" and p.name in evidence and evidence[p.name].license_text
    ]
    return Scan(project, packages, evidence, rows, ambiguous)


# ---------------------------------------------------------------------------
# Cache of verified agent answers, keyed by package, version and license text.


def _cache_key(ev: ev_mod.Evidence) -> str:
    digest = hashlib.sha256(ev.license_text.encode()).hexdigest()[:16]
    return f"{ev.package.lower()}=={ev.version}:{digest}"


def load_cache(state_dir: Path) -> dict[str, Any]:
    path = state_dir / "cache.json"
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def save_cache(state_dir: Path, cache: dict[str, Any]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "cache.json").write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


# ---------------------------------------------------------------------------


def apply_license(row: Row, spdx_id: str, basis: str, pol: policy.Policy, note: str) -> None:
    fam = spdx.expression_family(spdx_id)
    row.spdx = spdx_id
    row.basis = basis
    row.family = fam
    row.verdict, row.reason = policy.verdict_for(fam, row.scope, row.package, pol)
    row.note = note


ALLOWED_ACTIONS = {
    "strong-copyleft": {"replace", "make-optional", "ask-maintainer", "legal-review"},
    "weak-copyleft": {"keep-with-notice", "replace", "make-optional", "ask-maintainer", "legal-review"},
    "permissive": {"keep-with-notice", "ask-maintainer", "legal-review"},
    "unknown": {"replace", "make-optional", "ask-maintainer", "legal-review"},
}


def check_advice(row: Row, action: str) -> tuple[bool, str]:
    if action == "dev-only":
        if row.scope == "dev":
            return True, ""
        return False, f"dev-only rejected: {row.package} is a {row.scope} dependency"
    allowed = ALLOWED_ACTIONS.get(row.family, ALLOWED_ACTIONS["unknown"])
    if action not in allowed:
        return False, f"{action} rejected: the license family is {row.family}"
    return True, ""


@dataclass
class RunOutcome:
    result: Result
    markdown: str
    written: bool
    summary: str
    receipts: list[dict[str, Any]] = field(default_factory=list)
    receipt_path: Path | None = None


def run(
    project: Path,
    *,
    state_dir: Path,
    agent_factory: Callable[[], Any] | None,
    approval: Callable[[str, dict[str, Any], str], bool] | None,
    env: Path | None = None,
    online: bool = False,
    model_label: str | None = None,
    say: Say = print,
    receipts_dir: Path | None = None,
    call_source: Any = None,
) -> RunOutcome:
    """Run the full workflow. ``agent_factory=None`` skips every model step."""

    started = time.time()
    sc = scan(project, env=env, online=online)
    pol = policy.Policy.load(sc.project)
    row_of = {p.name: r for p, r in zip(sc.packages, sc.rows)}
    cache = load_cache(state_dir)
    named = sum(r.basis != "none" for r in sc.rows)
    say(
        f"inventory: {len(sc.rows)} packages ({sum(r.direct for r in sc.rows)} direct); "
        f"metadata names {named}, {len(sc.ambiguous)} need the agent"
    )

    receipts: list[Any] = []
    agent_used = False
    written = False
    summary = ""
    md = ""
    pending = []
    for name in sc.ambiguous:
        ev = sc.evidence[name]
        row = row_of[name]
        hit = cache.get(_cache_key(ev))
        if hit and hit.get("needs_human"):
            # Same text, already judged beyond the checker: do not ask the model again.
            row.note = f"agent said {hit['said']!r}, rejected: {hit['reason']} (cached)"
            say(f"  {row.package}: needs a human (cache)")
        elif hit:
            apply_license(row, hit["spdx"], "cache", pol, f"cached agent answer, quote: \"{hit['quote']}\"")
            say(f"  {row.package}: {hit['spdx']} (cache)")
        else:
            pending.append((row, ev))

    ctx = agent_factory() if agent_factory else None
    try:
        if ctx is not None:
            ctx.__enter__()
            agent_used = True
        if pending and ctx is None:
            for row, _ev in pending:
                say(f"  {row.package}: left for review (agent disabled)")
        elif pending:
            from .agent import retryable, verify_call  # local import keeps scan() model-free

            calls, receipt = ctx.identify([ev for _row, ev in pending])
            if not calls:
                say(f"  license-reader turn failed ({receipt.outcome}) after {receipt.seconds}s -> review")
            retry: dict[str, str] = {}
            for attempt in (1, 2):
                checks = []
                for row, ev in pending:
                    if attempt == 2 and ev.package not in retry:
                        continue
                    call = calls.get(ev.package.lower())
                    if call is None:
                        row.note = f"no agent answer ({receipt.outcome})"
                        if calls:
                            say(f"  {row.package}: no answer from the agent -> review")
                        continue
                    ok, why = verify_call(call, ev)
                    checks.append(f"{row.package}:{'ok' if ok else 'rejected'}")
                    if ok:
                        apply_license(row, call.spdx.strip(), "agent-verified", pol, f"quote: \"{call.quote.strip()}\"")
                        cache[_cache_key(ev)] = {
                            "spdx": call.spdx.strip(),
                            "quote": call.quote.strip(),
                            "model": model_label,
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        }
                        say(f"  {row.package}: agent says {call.spdx} -> verified")
                        retry.pop(ev.package, None)
                    else:
                        row.note = f"agent said {call.spdx!r}, rejected: {why}"
                        say(f"  {row.package}: agent says {call.spdx} -> rejected ({why})")
                        if attempt == 1 and retryable(why):
                            retry[ev.package] = f"you said {call.spdx!r}; rejected because {why}"
                        else:
                            retry.pop(ev.package, None)
                            if not retryable(why):
                                cache[_cache_key(ev)] = {
                                    "needs_human": True,
                                    "said": call.spdx.strip(),
                                    "reason": why,
                                    "model": model_label,
                                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                }
                if checks:
                    receipt.detail += " | verify: " + ", ".join(checks)
                if attempt == 1 and retry:
                    # The retry is a second, independent sample: at a low
                    # temperature a small model repeats its first answer.
                    temp = RETRY_TEMPERATURE if hasattr(call_source, "temperature") else None
                    previous = getattr(call_source, "temperature", None)
                    if temp is not None:
                        call_source.temperature = temp
                    try:
                        calls, receipt = ctx.retry_identify(dict(retry), receipt.thread_id, temperature=temp)
                    finally:
                        if temp is not None:
                            call_source.temperature = previous
                else:
                    break
        save_cache(state_dir, cache)

        flagged = [r for r in sc.rows if r.verdict in (policy.BLOCKED, policy.REVIEW)]
        if flagged and ctx is not None:
            items = [
                {
                    "package": r.package,
                    "license": r.spdx or "unknown",
                    "family": r.family,
                    "scope": r.scope,
                    "used_in": ", ".join(r.used_in[:3]),
                }
                for r in flagged
            ]
            advice, _receipt = ctx.advise(items, pol.target)
            got = {a.package.lower(): a for a in (advice.items if advice else [])}
            for r in flagged:
                a = got.get(r.package.lower())
                if a is None:
                    r.advice, r.advice_reason = "legal-review", "No advice returned by the agent."
                    continue
                ok, why = check_advice(r, a.action)
                if ok:
                    r.advice, r.advice_reason = a.action, a.reason.strip()
                else:
                    r.advice, r.advice_reason = "legal-review", f"Agent suggested {why}."
                say(f"  advice {r.package}: {r.advice}")
        elif flagged:
            for r in flagged:
                r.advice, r.advice_reason = "legal-review", "Agent disabled."

        verdicts = [r.verdict for r in sc.rows]
        overall = policy.overall(verdicts)
        result = Result(
            project=sc.project.name,
            target=pol.target,
            overall=overall,
            rows=sc.rows,
            model=model_label,
            agent_used=agent_used,
        )
        generated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        md = render_markdown(result, generated)
        PREVIEW["content"] = md
        say(f"verdict: {overall} ({', '.join(f'{v} {n}' for v, n in sorted(result.counts.items()))})")

        if ctx is not None and approval is not None:
            written, summary, fin = ctx.finalize(sc.project, DISCLOSURE, md, approval)
            if not written and not fin.approval_requested:
                # forced_tools is not enforced (F2): the writer can end without
                # calling the tool. The operator still decides.
                say("  writer agent ended without calling write_disclosure; asking the operator directly")
                if approval("write_disclosure", {"filename": DISCLOSURE}, "direct"):
                    (sc.project / DISCLOSURE).write_text(md, encoding="utf-8")
                    written = True
                fin.outcome += " (fallback: operator asked directly)"
        elif approval is not None:
            if approval("write_disclosure", {"filename": DISCLOSURE}, "local"):
                (sc.project / DISCLOSURE).write_text(md, encoding="utf-8")
                written = True
        receipts = [r for r in (ctx.receipts if ctx is not None else [])]
    finally:
        if ctx is not None:
            ctx.__exit__(None, None, None)

    outcome = RunOutcome(result, md, written, summary)
    outcome.receipts = []
    for r in receipts:
        entry = dict(r.__dict__)
        if call_source is not None:
            calls = call_source.calls_between(r.started, r.started + r.seconds)
            entry["model_calls"] = [c.as_dict() for c in calls]
        outcome.receipts.append(entry)
    if receipts_dir is not None:
        receipts_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = receipts_dir / f"{sc.project.name}-{stamp}.json"
        path.write_text(
            json.dumps(
                {
                    "tool": "clearance",
                    "project": sc.project.name,
                    "model": model_label,
                    "agent_used": agent_used,
                    "overall": result.overall,
                    "counts": result.counts,
                    "written": written,
                    "summary": summary,
                    "seconds": round(time.time() - started, 1),
                    "model_calls_total": len(call_source.calls) if call_source is not None else None,
                    "turns": outcome.receipts,
                    "rows": [r.as_dict() for r in sc.rows],
                },
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        outcome.receipt_path = path
    return outcome
