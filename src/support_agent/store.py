import json
import uuid
from pathlib import Path
from typing import Any

from .report import Evidence, Plan, Report


def report_from_dict(data: dict[str, Any]) -> Report:
    return Report(
        question=data["question"],
        summary=data["summary"],
        root_cause=data["root_cause"],
        confidence=data["confidence"],
        evidence=[Evidence(**e) for e in data.get("evidence", [])],
        fix=Plan(**data["fix"]) if data.get("fix") else None,
        workaround=Plan(**data["workaround"]) if data.get("workaround") else None,
        steps=data.get("steps", []),
        **{k: data[k] for k in ("fault_path", "fault_symbol", "issue", "issue_url", "issue_status") if k in data},
    )


class ReportStore:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, report_id: str) -> Path:
        if not report_id.isalnum():
            raise KeyError(report_id)
        return self.root / f"{report_id}.json"

    def save(self, report: Report, channel: str, thread_ts: str) -> str:
        report_id = uuid.uuid4().hex[:12]
        record = {"report": report.to_dict(), "channel": channel, "thread_ts": thread_ts, "prs": {}}
        self.path(report_id).write_text(json.dumps(record))
        return report_id

    def load(self, report_id: str) -> dict[str, Any]:
        record = json.loads(self.path(report_id).read_text())
        record["report"] = report_from_dict(record["report"])
        return record

    def set_issue(self, report_id: str, report: Report) -> None:
        path = self.path(report_id)
        record = json.loads(path.read_text())
        record["report"] = report.to_dict()
        path.write_text(json.dumps(record))

    def set_pr(self, report_id: str, kind: str, url: str) -> None:
        path = self.path(report_id)
        record = json.loads(path.read_text())
        record["prs"][kind] = url
        path.write_text(json.dumps(record))
