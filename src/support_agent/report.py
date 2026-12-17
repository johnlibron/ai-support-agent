import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

CONFIDENCE = ("high", "medium", "low")
JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


@dataclass
class Evidence:
    path: str
    line: int | None = None
    note: str = ""
    id: str = ""


@dataclass
class Plan:
    summary: str
    files: list[str] = field(default_factory=list)


@dataclass
class Report:
    question: str
    summary: str
    root_cause: str
    confidence: str
    evidence: list[Evidence] = field(default_factory=list)
    fix: Plan | None = None
    workaround: Plan | None = None
    steps: list[str] = field(default_factory=list)
    fault_path: str = ""
    fault_symbol: str = ""
    issue: int | None = None
    issue_url: str = ""
    issue_status: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def last_json_object(text: str) -> dict[str, Any] | None:
    for candidate in reversed(JSON_BLOCK.findall(text or "")):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


def plan_from(value: Any) -> Plan | None:
    if isinstance(value, str) and value.strip():
        return Plan(value.strip())
    if isinstance(value, dict) and str(value.get("summary", "")).strip():
        return Plan(str(value["summary"]).strip(), [str(f) for f in value.get("files") or []])
    return None


def parse_report(question: str, text: str, steps: list[str]) -> Report:
    data = last_json_object(text)
    if not data:
        return Report(
            question=question,
            summary=(text or "The model gave no answer.").strip()[:1500],
            root_cause="Unknown: the model did not return a structured report.",
            confidence="low",
            steps=steps,
        )
    confidence = str(data.get("confidence", "low")).lower()
    evidence = []
    for item in data.get("evidence") or []:
        if isinstance(item, dict) and item.get("path"):
            line = item.get("line")
            evidence.append(
                Evidence(
                    str(item["path"]),
                    int(line) if str(line).isdigit() else None,
                    str(item.get("note", "")),
                    str(item.get("id", "")),
                )
            )
    return Report(
        question=question,
        summary=str(data.get("summary", "")).strip() or "No summary given.",
        root_cause=str(data.get("root_cause", "")).strip() or "Not identified.",
        confidence=confidence if confidence in CONFIDENCE else "low",
        evidence=evidence,
        fix=plan_from(data.get("fix")),
        workaround=plan_from(data.get("workaround")),
        steps=steps,
        **fault_from(data.get("fault_location")),
    )


def fault_from(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not str(value.get("path") or "").strip():
        return {}
    return {"fault_path": str(value["path"]).strip(), "fault_symbol": str(value.get("symbol") or "").strip()}
