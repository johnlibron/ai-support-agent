import hashlib
import logging
import re
from typing import Any

from .github import GitHubRepo
from .redaction import redact
from .report import Report

log = logging.getLogger(__name__)

LABEL = "support-agent"
MAX_PAGES = 3


def marker(fingerprint: str) -> str:
    return f"<!-- support-agent:fault={fingerprint} -->"


def headline(text: str, words: int = 8) -> str:
    first = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0].lower()
    first = re.sub(r"[`'\"]|\d+", "", first)
    return " ".join(re.findall(r"[a-z_]+", first)[:words])


def fingerprint(repo: str, report: Report) -> str:
    if report.fault_path:
        key = f"{repo}|{report.fault_path}|{report.fault_symbol.lower()}"
    else:
        where = report.evidence[0].path if report.evidence else ""
        key = f"{repo}|{where}|{headline(report.root_cause)}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def issue_body(report: Report, fp: str, link) -> str:
    location = f"`{report.fault_path}`" + (f" in `{report.fault_symbol}`" if report.fault_symbol else "")
    evidence = "\n".join(
        f"- [`{e.path}{f':{e.line}' if e.line else ''}`]({link(e.path, e.line)}) {e.note}".rstrip()
        for e in report.evidence
    )
    parts = [
        marker(fp),
        "> Opened by support-agent from a Slack report. Repeats of the same fault are added here as comments.",
        f"## Problem\n{report.question}",
        f"## Diagnosis ({report.confidence} confidence)\n{report.summary}\n\n**Root cause:** {report.root_cause}",
        f"**Where:** {location}" if report.fault_path else "",
        "## Evidence\n" + evidence if evidence else "",
        f"Fault fingerprint: `{fp}`",
    ]
    return redact("\n\n".join(p for p in parts if p))


class FaultTracker:
    def __init__(self, repo: GitHubRepo, label: str = LABEL):
        self.repo = repo
        self.label = label

    def find(self, fp: str) -> dict[str, Any] | None:
        needle = marker(fp)
        for page in range(1, MAX_PAGES + 1):
            issues = self.repo.list_issues(self.label, page=page)
            for issue in issues:
                if "pull_request" not in issue and needle in (issue.get("body") or ""):
                    return issue
            if len(issues) < 100:
                return None
        return None

    def track(self, report: Report) -> Report:
        fp = fingerprint(str(self.repo.repo), report)
        existing = self.find(fp)
        if existing is None:
            title = redact(f"Support: {report.summary}")[:120]
            issue = self.repo.create_issue(title, issue_body(report, fp, self.repo.blob_url), [self.label])
            report.issue, report.issue_url, report.issue_status = issue["number"], issue["html_url"], "new"
            return report
        number = existing["number"]
        again = redact(f"Seen again: {report.question}\n\n{report.summary}")
        if existing["state"] == "closed":
            self.repo.reopen_issue(number)
            self.repo.add_labels(number, ["recurred"])
            self.repo.comment_issue(number, f"Reopened: the fault came back after this issue was closed.\n\n{again}")
            report.issue_status = "reopened"
        else:
            self.repo.add_labels(number, ["recurring"])
            self.repo.comment_issue(number, again)
            report.issue_status = "recurring"
        report.issue, report.issue_url = number, existing["html_url"]
        return report
