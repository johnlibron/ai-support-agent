import hashlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .redaction import redact
from .report import CONFIDENCE, Evidence, Report, fault_from, plan_from
from .tools import INTEGER, STRING, params

SUBMIT = "submit_report"
MAX_REJECTIONS = 3

PLAN = params(("summary",), summary=STRING, files={"type": "array", "items": STRING})
SUBMIT_SPEC = {
    "type": "function",
    "function": {
        "name": SUBMIT,
        "description": "Finish the investigation. Every evidence item must cite an evidence_id from a tool result "
        "in this session and a path that result mentions. Leave out fix or workaround when there is none. "
        "fault_location is the file and the function, class or route where the fault is.",
        "parameters": params(
            ("summary", "root_cause", "confidence", "evidence"),
            summary=STRING,
            root_cause=STRING,
            confidence={"type": "string", "enum": list(CONFIDENCE)},
            evidence={
                "type": "array",
                "items": params(("id", "path"), id=STRING, path=STRING, line=INTEGER, note=STRING),
            },
            fix=PLAN,
            workaround=PLAN,
            fault_location=params(("path",), path=STRING, symbol=STRING),
        ),
    },
}


def env_number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Budget:
    max_tool_calls: int = 30
    max_seconds: float = 300
    max_tokens: int = 400_000

    @classmethod
    def from_env(cls) -> "Budget":
        return cls(
            int(env_number("AGENT_MAX_TOOL_CALLS", cls.max_tool_calls)),
            env_number("AGENT_MAX_SECONDS", cls.max_seconds),
            int(env_number("AGENT_MAX_TOKENS", cls.max_tokens)),
        )


@dataclass
class Record:
    id: str
    tool: str
    arguments: dict[str, Any]
    result: str


def evidence_id(tool: str, arguments: dict[str, Any], result: str) -> str:
    raw = json.dumps([tool, arguments, result], sort_keys=True, default=str)
    return "ev-" + hashlib.sha256(raw.encode()).hexdigest()[:10]


def as_dict(arguments: dict[str, Any] | str | None) -> dict[str, Any] | None:
    if isinstance(arguments, dict) or arguments is None:
        return arguments or {}
    try:
        value = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


@dataclass
class Session:
    tools: Any
    question: str
    budget: Budget = field(default_factory=Budget)
    clock: Callable[[], float] = time.monotonic

    def __post_init__(self):
        self.started = self.clock()
        self.records: dict[str, Record] = {}
        self.calls = 0
        self.tokens = 0
        self.rejections = 0
        self.report: Report | None = None

    def specs(self) -> list[dict[str, Any]]:
        return [*self.tools.specs(), SUBMIT_SPEC]

    @property
    def finished(self) -> bool:
        return self.report is not None

    @property
    def exhausted(self) -> bool:
        return (
            self.calls >= self.budget.max_tool_calls
            or self.clock() - self.started >= self.budget.max_seconds
            or self.tokens >= self.budget.max_tokens
            or self.rejections >= MAX_REJECTIONS
        )

    def charge(self, tokens: int) -> None:
        self.tokens += tokens or 0

    def call(self, name: str, arguments: dict[str, Any] | str | None) -> str:
        args = as_dict(arguments)
        if args is None:
            return json.dumps({"error": "arguments were not valid JSON"})
        if name == SUBMIT:
            return self.submit(args)
        if self.exhausted:
            return json.dumps({"error": f"The budget is used up. Call {SUBMIT} now with what you have."})
        self.calls += 1
        result = redact(self.tools.call(name, args))
        record = Record(evidence_id(name, args, result), name, args, result)
        self.records[record.id] = record
        return f'{{"evidence_id": "{record.id}", "result": {result}}}'

    def seen(self, path: str) -> bool:
        return any(path in r.result for r in self.records.values())

    def read(self, path: str) -> bool:
        return any(r.tool == "read_file" and r.arguments.get("path") == path for r in self.records.values())

    def problems(self, data: dict[str, Any]) -> list[str]:
        found = []
        for key in ("summary", "root_cause"):
            if not str(data.get(key) or "").strip():
                found.append(f"{key} is empty")
        if data.get("confidence") not in CONFIDENCE:
            found.append(f"confidence must be one of {', '.join(CONFIDENCE)}")
        evidence = data.get("evidence") if isinstance(data.get("evidence"), list) else []
        for item in evidence:
            if not isinstance(item, dict):
                found.append("each evidence item must be an object")
                continue
            record = self.records.get(str(item.get("id")))
            if record is None:
                found.append(f"evidence id {item.get('id')!r} is not from a tool result in this session")
            elif str(item.get("path") or "") not in record.result:
                found.append(f"evidence {record.id} does not mention {item.get('path')!r}")
        if data.get("confidence") in ("high", "medium") and not evidence:
            found.append("a high or medium confidence report must cite evidence")
        fault = data.get("fault_location")
        if isinstance(fault, dict) and fault.get("path") and not self.seen(str(fault["path"])):
            found.append(f"fault_location {fault['path']!r} never appeared in a tool result")
        fix = data.get("fix")
        files = fix.get("files") if isinstance(fix, dict) else None
        if files and not any(self.read(str(f)) for f in files):
            found.append("read at least one of the fix's files with read_file before proposing the fix")
        return found

    def submit(self, data: dict[str, Any]) -> str:
        problems = self.problems(data)
        if problems:
            self.rejections += 1
            return json.dumps({"error": "report rejected", "problems": problems, "hint": "fix these and submit again"})
        self.report = Report(
            question=self.question,
            summary=str(data["summary"]).strip(),
            root_cause=str(data["root_cause"]).strip(),
            confidence=data["confidence"],
            evidence=[
                Evidence(
                    str(e["path"]),
                    e.get("line") if isinstance(e.get("line"), int) else None,
                    str(e.get("note") or ""),
                    str(e["id"]),
                )
                for e in data["evidence"]
            ],
            fix=plan_from(data.get("fix")),
            workaround=plan_from(data.get("workaround")),
            **fault_from(data.get("fault_location")),
        )
        return json.dumps({"ok": True, "message": "Report accepted. Stop here."})

    def check_unsubmitted(self, report: Report) -> Report:
        report.evidence = [e for e in report.evidence if self.seen(e.path)]
        if not report.evidence and report.confidence != "low":
            report.confidence = "low"
        return report
