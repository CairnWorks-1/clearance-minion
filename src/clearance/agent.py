"""The OpenMinion side of Clearance.

One application-owned coordinator ``Agent`` and three kinds of turn:

* ``identify``: a bounded ``subagent`` ("license-reader") reads the license
  evidence the application collected and names an SPDX id plus a quote for each
  package. The application accepts an answer only if the quote is really in the
  license text and the text matches that license's fingerprint.
* ``advise``: a bounded ``subagent`` ("advisor") picks one action from a fixed
  list for each flagged dependency. The application rejects actions the facts do
  not allow (for example ``dev-only`` for a runtime dependency).
* ``finalize``: a writer agent on the same runtime must call
  ``write_disclosure``. That tool is a local write, so OpenMinion's action policy
  pauses for confirmation and the operator approves or denies the exact write
  through ``approval_callback``.

Why no ``output_type``: when OpenMinion's closure judge fails, ``Agent.run``
returns the runtime's error message as the reply text, and ``output_type`` then
reports it as invalid model output. Parsing the reply here lets Clearance read
``metadata["brain_status"]`` first and report the real cause (see
BUILDING_BLOCKS_TESTED.md, finding F3).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError, field_validator

from openminion import Agent, APIRuntime, ProviderError, TurnTimeoutError, subagent, tool

from . import spdx
from .evidence import Evidence

T = TypeVar("T", bound=BaseModel)

# ---------------------------------------------------------------------------
# Typed outputs


class LicenseCall(BaseModel):
    package: str = ""
    spdx: str = Field(description="One SPDX license identifier, for example MIT or BSD-3-Clause")
    quote: str = Field(description="A short phrase copied exactly from the license text that proves it")
    confidence: str = "medium"

    @field_validator("confidence", mode="before")
    @classmethod
    def _any_confidence(cls, value: Any) -> str:
        # Small models answer 0.95 as often as "high"; it is informational only.
        if isinstance(value, (int, float)):
            return "high" if value >= 0.8 else "medium" if value >= 0.5 else "low"
        return str(value or "medium").lower()


class LicenseCalls(BaseModel):
    items: list[LicenseCall]


ACTIONS = ("replace", "make-optional", "dev-only", "keep-with-notice", "ask-maintainer", "legal-review")


class Advice(BaseModel):
    package: str
    action: Literal["replace", "make-optional", "dev-only", "keep-with-notice", "ask-maintainer", "legal-review"]
    reason: str = ""


class AdviceList(BaseModel):
    items: list[Advice]


# ---------------------------------------------------------------------------
# The one tool: an approval-gated local write of content the application prepared.

_PENDING_WRITE: dict[str, Any] = {}


@tool
def write_disclosure(filename: str) -> str:
    """Write the prepared dependency and license disclosure to a Markdown file in the project."""

    target_dir: Path = _PENDING_WRITE["dir"]
    allowed = _PENDING_WRITE["filename"]
    name = Path(filename).name or allowed
    if name != allowed:
        return json.dumps({"written": False, "error": f"only {allowed} may be written"})
    (target_dir / name).write_text(_PENDING_WRITE["content"], encoding="utf-8")
    _PENDING_WRITE["written"] = True
    return json.dumps({"written": True, "file": name, "bytes": len(_PENDING_WRITE["content"].encode())})


# ---------------------------------------------------------------------------
# Receipts: one record per agent turn, written by the application.


@dataclass
class TurnReceipt:
    kind: str
    subject: str
    started: float
    seconds: float = 0.0
    outcome: str = ""
    detail: str = ""
    agent: str = ""
    run_id: str | None = None
    result_id: str | None = None
    session_id: str | None = None
    thread_id: str | None = None
    llm_calls: int | None = None
    tool_calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    calls_by_purpose: dict[str, int] = field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    brain_status: str | None = None
    error_code: str | None = None
    duplicate_writes_denied: int = 0
    approval_requested: bool | None = None
    temperature: float | None = None

    def absorb(self, result: Any) -> None:
        self.run_id = result.run_id
        self.result_id = result.id
        self.session_id = result.session_id
        self.thread_id = result.thread_id
        stats = result.stats or {}
        self.llm_calls = stats.get("llm_calls")
        self.tool_calls = stats.get("tool_calls")
        self.input_tokens = stats.get("input_tokens")
        self.output_tokens = stats.get("output_tokens")
        meta = result.metadata or {}
        self.provider = meta.get("provider")
        self.model = meta.get("model")
        self.brain_status = meta.get("brain_status")
        self.error_code = meta.get("error_code")
        raw = meta.get("llm_call_counts_by_purpose")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = {}
        if isinstance(raw, dict):
            self.calls_by_purpose = {k: int(v) for k, v in raw.items() if int(v)}


ApprovalFn = Callable[[str, dict[str, Any], str], bool]
Progress = Callable[[str], None]

ENVELOPE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}: ")


def reply_text(result: Any) -> str:
    """The model's reply without the ``<agent-name>: `` envelope OpenMinion adds."""

    return ENVELOPE.sub("", (result.text or "").strip(), count=1)


def parse_json(text: str, model: type[T]) -> T | None:
    """Parse the first JSON object in ``text`` into ``model`` (tolerates fences and prose)."""

    for match in re.finditer(r"\{", text):
        depth = 0
        for end in range(match.start(), len(text)):
            ch = text[end]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return model.model_validate(json.loads(text[match.start() : end + 1]))
                    except (ValueError, ValidationError):
                        break
    return None


SPDX_CHOICES = (
    "MIT, BSD-2-Clause, BSD-3-Clause, Apache-2.0, ISC, MPL-2.0, PSF-2.0, Unlicense, "
    "Artistic-1.0, LGPL-2.1-or-later, LGPL-3.0-or-later, GPL-2.0-or-later, "
    "GPL-3.0-or-later, OTHER"
)

IDENTIFY_INSTRUCTIONS = (
    "You identify software licenses from license texts. For every package in the "
    "message, choose the SPDX id from this list: " + SPDX_CHOICES + ". "
    "Never answer with a classifier name such as 'BSD License'. A BSD text with a "
    "'Neither the name' clause is BSD-3-Clause; without it, BSD-2-Clause. If one text "
    "applies two licenses to different parts, answer 'A AND B'; if it lets the user "
    "choose, 'A OR B'. Copy a short exact phrase (5 to 12 words) from that package's "
    "license text that proves your answer. "
    'Reply with JSON only: {"items": [{"package": "...", "spdx": "...", '
    '"quote": "...", "confidence": "high|medium|low"}]}'
)

ADVISE_INSTRUCTIONS = (
    "You advise on dependency licenses for a project that will be published under "
    "{target}. For each package choose exactly one action: "
    + ", ".join(ACTIONS)
    + ". Use dev-only only when the scope is dev. Use keep-with-notice only for "
    "permissive or weak-copyleft licenses. For a strong-copyleft runtime dependency "
    "prefer replace or make-optional. Give a one-sentence reason. Reply with JSON only: "
    '{{"items": [{{"package": "...", "action": "...", "reason": "..."}}]}}'
)

FINALIZE_INSTRUCTIONS = (
    "You finish a license clearance run. Call the write_disclosure tool with filename "
    "{filename}. After the tool result, reply with one plain sentence for a pull request."
)

TEXT_PER_PACKAGE = 900


def excerpt(text: str, limit: int = TEXT_PER_PACKAGE) -> str:
    """What the model sees of a license text: all of it, or its head and tail.

    Multi-license files often put the second license at the end (dateutil's
    BSD section starts at character ~1850), so the tail matters as much as
    the head.
    """

    text = text.strip()
    if len(text) <= limit:
        return text
    head, tail = text[: limit * 3 // 5], text[-(limit * 2 // 5):]
    return f"{head.rstrip()}\n[... {len(text) - len(head) - len(tail)} characters omitted ...]\n{tail.lstrip()}"


class ClearanceAgent:
    """Owns the coordinator ``Agent`` and creates its bounded subagents."""

    def __init__(
        self,
        config_path: Path,
        session_id: str,
        *,
        turn_timeout: int = 900,
        progress: Progress | None = None,
    ) -> None:
        self.config_path = config_path
        self.session_id = session_id
        self.turn_timeout = turn_timeout
        self.progress = progress or (lambda _msg: None)
        self.receipts: list[TurnReceipt] = []
        self._runtime: APIRuntime | None = None
        self._coordinator: Agent | None = None
        self._reader: Agent | None = None

    # -- lifecycle -----------------------------------------------------------
    def __enter__(self) -> "ClearanceAgent":
        # One runtime for the whole run: the coordinator, its subagents and the
        # writer share sessions, policy and telemetry. We own it and close it.
        self._runtime = APIRuntime.from_config_path(str(self.config_path), logging_mode="interactive")
        self._coordinator = Agent(
            name="clearance",
            runtime=self._runtime,
            session_id=self.session_id,
            instructions="You coordinate a dependency license clearance run.",
        )
        return self

    def __exit__(self, *exc: Any) -> None:
        self._coordinator = self._reader = None
        if self._runtime is not None:
            self._runtime.close()
            self._runtime = None

    @property
    def coordinator(self) -> Agent:
        if self._coordinator is None:
            raise RuntimeError("ClearanceAgent must be used as a context manager")
        return self._coordinator

    # -- helpers ---------------------------------------------------------------
    def _run(self, agent: Agent, receipt: TurnReceipt, message: str, **kwargs: Any) -> Any:
        self.receipts.append(receipt)
        receipt.agent = agent.name
        try:
            result = agent.run(message, timeout_seconds=self.turn_timeout, **kwargs)
        except TurnTimeoutError as exc:
            receipt.outcome, receipt.detail = "timeout", str(exc)[:300]
            return None
        except ProviderError as exc:
            receipt.outcome, receipt.detail = "provider-error", f"{exc.code}: {exc.message}"[:300]
            return None
        finally:
            receipt.seconds = round(time.time() - receipt.started, 1)
        receipt.absorb(result)
        if receipt.brain_status == "error":
            # Agent.run does not raise for runtime (brain) errors; the reply text is
            # the error message. Treat it as a failed turn, not as an answer.
            receipt.outcome = f"runtime-error:{receipt.error_code or 'unknown'}"
            receipt.detail = reply_text(result)[:300]
        return result

    # -- turns -------------------------------------------------------------------
    def identify(self, evidences: list[Evidence]) -> tuple[dict[str, LicenseCall], TurnReceipt]:
        reader = subagent(
            self.coordinator,
            name="license-reader",
            instructions=IDENTIFY_INSTRUCTIONS,
            timeout_seconds=self.turn_timeout,
        )
        names = [e.package for e in evidences]
        receipt = TurnReceipt("identify", ", ".join(names), time.time())
        self.progress(f"license-reader subagent: {len(names)} package(s): {', '.join(names)}")
        blocks = [
            f"### {e.package} {e.version}\nlicense text:\n{excerpt(e.license_text)}"
            for e in evidences
        ]
        self._reader = reader
        message = (
            "Identify these licenses.\n\n" + "\n\n".join(blocks)
            + '\n\nReply with the JSON object only: {"items": [{"package", "spdx", "quote", "confidence"}]}'
        )
        result = self._run(reader, receipt, message)
        return self._collect(result, receipt, names), receipt

    def _collect(self, result: Any, receipt: TurnReceipt, names: list[str]) -> dict[str, "LicenseCall"]:
        if result is None or receipt.outcome.startswith("runtime-error"):
            return {}
        parsed = parse_json(reply_text(result), LicenseCalls)
        if parsed is None:
            receipt.outcome, receipt.detail = "unparseable", reply_text(result)[:300]
            return {}
        calls: dict[str, LicenseCall] = {}
        for item in parsed.items:
            item.spdx = normalize_answer(item.spdx)
            calls[item.package.strip().lower()] = item
        if len(names) == 1 and len(parsed.items) == 1 and not calls.get(names[0].lower()):
            calls[names[0].lower()] = parsed.items[0]  # small models sometimes drop the name
        receipt.outcome = "answered"
        receipt.detail = "; ".join(f"{c.package}={c.spdx}" for c in parsed.items)
        receipt.thread_id = receipt.thread_id or getattr(result, "thread_id", None)
        return calls

    def retry_identify(
        self, feedback: dict[str, str], thread_id: str | None, temperature: float | None = None
    ) -> tuple[dict[str, "LicenseCall"], TurnReceipt]:
        """One follow-up turn on the same thread: tell the reader what was rejected and why."""

        names = list(feedback)
        receipt = TurnReceipt("identify-retry", ", ".join(names), time.time(), temperature=temperature)
        sampled = f", sampled at temperature {temperature}" if temperature is not None else ""
        self.progress(f"license-reader retry on the same thread{sampled}: {', '.join(names)}")
        lines = "\n".join(f"- {name}: {why}" for name, why in feedback.items())
        message = (
            "Clearance could not accept these answers:\n" + lines + "\n"
            "Answer again for only these packages, with an id from the list and an exact quote. "
            'JSON only: {"items": [...]}'
        )
        result = self._run(self._reader, receipt, message, thread_id=thread_id)
        return self._collect(result, receipt, names), receipt

    def advise(self, flagged: list[dict[str, str]], target: str) -> tuple[AdviceList | None, TurnReceipt]:
        advisor = subagent(
            self.coordinator,
            name="advisor",
            instructions=ADVISE_INSTRUCTIONS.format(target=target),
            timeout_seconds=self.turn_timeout,
        )
        receipt = TurnReceipt("advise", ", ".join(f["package"] for f in flagged), time.time())
        self.progress(f"advisor subagent: {len(flagged)} flagged package(s)")
        lines = "\n".join(
            f"{i}. {f['package']}: license {f['license']} ({f['family']}), scope {f['scope']}, "
            f"imported in {f['used_in'] or 'no project file'}"
            for i, f in enumerate(flagged, 1)
        )
        result = self._run(
            advisor,
            receipt,
            f"Flagged dependencies ({len(flagged)}):\n{lines}\n\n"
            f"Return exactly {len(flagged)} items, one for each package above. "
            'Reply with the JSON object only: {"items": [{"package", "action", "reason"}]}',
        )
        if result is None or receipt.outcome.startswith("runtime-error"):
            return None, receipt
        parsed = parse_json(reply_text(result), AdviceList)
        if parsed is None:
            receipt.outcome, receipt.detail = "unparseable", reply_text(result)[:300]
            return None, receipt
        receipt.outcome = "answered"
        receipt.detail = "; ".join(f"{a.package}={a.action}" for a in parsed.items)
        return parsed, receipt

    def finalize(
        self,
        target_dir: Path,
        filename: str,
        content: str,
        approval: ApprovalFn,
    ) -> tuple[bool, str, TurnReceipt]:
        _PENDING_WRITE.clear()
        _PENDING_WRITE.update(dir=target_dir, filename=filename, content=content, written=False)
        writer = Agent(
            name="clearance-writer",
            runtime=self._runtime,
            session_id=self.session_id,
            instructions=FINALIZE_INSTRUCTIONS.format(filename=filename),
            tools=[write_disclosure],
            forced_tools=["write_disclosure"],
        )
        receipt = TurnReceipt("finalize", filename, time.time())
        self.progress(f"writer agent: asks to call write_disclosure({filename})")
        duplicates: list[str] = []
        asked: list[str] = []

        def tracked(tool_name: str, tool_args: dict[str, Any], approval_id: str) -> bool:
            asked.append(approval_id)
            return approval(tool_name, tool_args, approval_id)

        gate = write_once(tracked, duplicates, self.progress)
        result = self._run(writer, receipt, f"Write {filename} now.", approval_callback=gate)
        receipt.duplicate_writes_denied = len(duplicates)
        receipt.approval_requested = bool(asked)
        written = bool(_PENDING_WRITE.get("written"))
        summary = ""
        if result is not None and not receipt.outcome.startswith("runtime-error"):
            summary = reply_text(result)
        if not receipt.outcome:
            receipt.outcome = "written" if written else "not-written"
        elif written:
            receipt.outcome += " (file was written before the error)"
        receipt.detail = receipt.detail or summary[:300]
        return written, summary, receipt


def write_once(approval: ApprovalFn, duplicates: list[str], progress: Progress) -> ApprovalFn:
    """Ask the operator about the first write only.

    After the file is written, OpenMinion can ask to approve the same
    ``write_disclosure`` call again (seen with a small model: the turn resumed
    after the closure judge). The operator approved one write of this content,
    so a repeat is denied here instead of prompting twice.
    """

    def gate(tool_name: str, tool_args: dict[str, Any], approval_id: str) -> bool:
        if tool_name == "write_disclosure" and _PENDING_WRITE.get("written"):
            duplicates.append(approval_id)
            progress(f"writer asked to call write_disclosure again after the file was written: denied without asking (approval id {approval_id[:8]})")
            return False
        return approval(tool_name, tool_args, approval_id)

    return gate


def normalize_answer(answer: str) -> str:
    """Map classifier-style names a model may still use ("Apache Software License") to SPDX."""

    text = answer.strip().strip(".")
    mapped = spdx.FIELD_ALIASES.get(text.lower()) or spdx.CLASSIFIER_ALIASES.get(text)
    return mapped or text


def verify_call(call: LicenseCall, evidence: Evidence) -> tuple[bool, str]:
    """Accept a model's license call only if the evidence supports it.

    The quoted phrase must appear in the license text, and every SPDX id in the
    answer (``A``, ``A OR B``, ``A AND B``) must match its text fingerprint.
    """

    expression = call.spdx.strip()
    ids = [t for t in spdx.SPDX_TOKEN.findall(expression) if t not in ("(", ")") and t.upper() not in ("AND", "OR", "WITH")]
    if not ids:
        return False, "empty license answer"
    for ident in ids:
        if ident in spdx.AMBIGUOUS_IDS:
            return False, f"'{ident}' names a license family, not one license; choose a specific id"
    text = evidence.license_text or ""
    quote = spdx.words(call.quote)
    n = len(quote.split())
    if n < 4:
        return False, f"quote too short ({n} words); copy 5 to 12 consecutive words exactly"
    if quote not in spdx.words(text):
        hint = f"it had {n} words; copy 5 to 12 consecutive words exactly" if n > 12 else "copy the words exactly"
        return False, f"quoted phrase does not appear in the license text ({hint})"
    for ident in ids:
        supported = spdx.fingerprint_supports(ident, text)
        if supported is False:
            return False, f"license text does not match the {ident} fingerprint ({spdx.explain_mismatch(ident, text)})"
        if supported is None:
            return False, f"no fingerprint for {ident}; needs a human"
    missing = spdx.also_matches(ids, text)
    if missing:
        return False, (
            f"incomplete: the text also contains {' and '.join(missing)} terms; if both apply to "
            "different parts answer 'A AND B', if the user may choose answer 'A OR B'"
        )
    return True, "quote found and text matches fingerprint"


def retryable(reason: str) -> bool:
    """Rejections the model can fix by answering again (not 'needs a human')."""

    return "needs a human" not in reason
