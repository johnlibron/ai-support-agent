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


def pr_buttons(report: Report, report_id: str) -> dict[str, Any] | None:
    buttons = []
    if report.fix:
        buttons.append(button("Open draft fix PR", "open_fix_pr", f"{report_id}:fix", primary=True))
    if report.workaround:
        buttons.append(button("Open draft workaround PR", "open_workaround_pr", f"{report_id}:workaround"))
    return {"type": "actions", "block_id": "pr_actions", "elements": buttons} if buttons else None


def button(text: str, action_id: str, value: str, primary: bool = False) -> dict[str, Any]:
    element = {"type": "button", "text": {"type": "plain_text", "text": text}, "action_id": action_id, "value": value}
    if primary:
        element["style"] = "primary"
    return element


def report_blocks(
    report: Report, link: Callable[[str, int | None], str], report_id: str | None = None
) -> list[dict[str, Any]]:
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
    actions = pr_buttons(report, report_id) if report_id else None
    if actions:
        blocks.append(actions)
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Checked with {len(report.steps)} tool calls.{issue_note(report)} "
                    "I can be wrong: verify before acting.",
                }
            ],
        }
    )
    return blocks


ISSUE_NOTE = {"new": "Filed as", "recurring": "Seen before:", "reopened": "Came back, reopened"}


def issue_note(report: Report) -> str:
    if not report.issue:
        return ""
    return f" {ISSUE_NOTE.get(report.issue_status, 'Tracked in')} <{report.issue_url}|#{report.issue}>."


def report_text(report: Report) -> str:
    return f"{BADGE[report.confidence]}: {report.summary}"
