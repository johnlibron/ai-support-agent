from collections.abc import Callable
from typing import Any

from .report import Report

BADGE = {"high": "🟢 High confidence", "medium": "🟡 Medium confidence", "low": "🔴 Low confidence"}
SECTION_LIMIT = 2900


def clip(text: str, limit: int = SECTION_LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def section(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": clip(text)}}


def evidence_lines(report: Report, link: Callable[[str, int | None], str]) -> str:
    lines = []
    for e in report.evidence[:8]:
        label = f"{e.path}:{e.line}" if e.line else e.path
        note = f" {e.note}" if e.note else ""
        lines.append(f"• <{link(e.path, e.line)}|`{label}`>{note}")
    return "\n".join(lines)


def report_blocks(report: Report, link: Callable[[str, int | None], str]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": BADGE[report.confidence]}},
        section(report.summary),
        section(f"*Root cause*\n{report.root_cause}"),
    ]
    if report.evidence:
        blocks.append(section(f"*Evidence*\n{evidence_lines(report, link)}"))
    for title, plan in (("Suggested fix", report.fix), ("Workaround", report.workaround)):
        if plan:
            files = f"\n_Files: {', '.join(f'`{f}`' for f in plan.files)}_" if plan.files else ""
            blocks.append(section(f"*{title}*\n{plan.summary}{files}"))
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Checked with {len(report.steps)} tool calls. I can be wrong: verify before acting.",
                }
            ],
        }
    )
    return blocks


def report_text(report: Report) -> str:
    return f"{BADGE[report.confidence]}: {report.summary}"
