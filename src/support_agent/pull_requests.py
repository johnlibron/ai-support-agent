import json
import logging
import os
import re
from dataclasses import dataclass

from .github import GitHubError, GitHubRepo
from .llm import Provider, ToolExecutor
from .redaction import MARK, has_secret, redact
from .report import Report, last_json_object

log = logging.getLogger(__name__)

MAX_FILES = 5
BLOCKED_PREFIXES = (".github/", ".git/")
KINDS = {"fix": "Fix", "workaround": "Workaround"}

AUTHOR_PROMPT = """You write a small, reviewable pull request for {repo} from an investigation report.
Kind: {kind}. {kind_rule}

Read the files you will change first, so every "find" is copied exactly from the current code,
including indentation. Change as little as possible. Do not touch CI configuration or secrets.

Answer with only a JSON object in a ```json block:
{{
  "title": "short imperative title",
  "body": "what changes and why, and how a reviewer can check it",
  "edits": [
    {{"path": "app/x.py", "find": "exact current text, unique in the file", "replace": "new text"}},
    {{"path": "scripts/new_file.py", "create": "full content of a new file"}}
  ]
}}"""

KIND_RULES = {
    "fix": "Remove the root cause in the application code and add or update a test that fails without the fix. "
    "Never delete, skip or loosen existing tests or assertions.",
    "workaround": "Unblock users without fixing the root cause: a guard, a config or feature-flag change, "
    "or a one-off script that only reports what it would do unless run with --apply. "
    "Do not change existing tests. Keep it easy to revert.",
}
TEST_PATH = re.compile(r"(^|/)(tests?|specs?|__tests__)/|(^|/)test_[^/]+$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$", re.I)
SCRIPT_PATH = re.compile(r"(^|/)(scripts?|bin|tasks|jobs)/|\.(sh|bash)$", re.I)
ASSERTION = re.compile(r"\bassert\w*|\bexpect\(|\.should\b|\bt\.(Error|Fatal)\w*\(")
SKIP = re.compile(
    r"@pytest\.mark\.(skip|xfail)|pytest\.skip\(|\b(xit|xdescribe|xtest)\(|\.(skip|only)\(|@Disabled|@Ignore|t\.Skip\("
)


def is_test(path: str) -> bool:
    return bool(TEST_PATH.search(path))


def fix_requires_test() -> bool:
    return os.getenv("AGENT_FIX_REQUIRES_TEST", "true").strip().lower() not in ("0", "false", "no")


def shape_problems(
    kind: str, originals: dict[str, str | None], files: dict[str, str], revision: bool = False
) -> list[str]:
    problems = []
    tests = [p for p in files if is_test(p)]
    if kind == "fix" and not revision:
        if len(tests) == len(files):
            problems.append("a fix must change application code, not only tests")
        if not tests and fix_requires_test():
            problems.append("a fix must add or update a test that fails without it")
    for path in tests:
        before = originals.get(path)
        if before is None:
            continue
        if kind == "workaround":
            problems.append(f"a workaround must not change the existing test {path}")
        if len(ASSERTION.findall(files[path])) < len(ASSERTION.findall(before)):
            problems.append(f"{path} loses assertions; tests may not be weakened")
        if len(SKIP.findall(files[path])) > len(SKIP.findall(before)):
            problems.append(f"{path} skips tests; tests may not be weakened")
    if kind == "workaround":
        for path, text in files.items():
            if originals.get(path) is None and SCRIPT_PATH.search(path) and "--apply" not in text:
                problems.append(f"the script {path} must be a dry run unless run with --apply")
    return problems


class ChangeError(RuntimeError):
    pass


@dataclass
class Change:
    title: str
    body: str
    files: dict[str, str]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "change"


def apply_edits(
    repo: GitHubRepo, edits: list[dict], ref: str | None = None
) -> tuple[dict[str, str], dict[str, str | None]]:
    files: dict[str, str] = {}
    originals: dict[str, str | None] = {}
    for edit in edits:
        if not isinstance(edit, dict):
            raise ChangeError("Each edit must be an object.")
        path = str(edit.get("path", "")).strip().lstrip("/")
        if not path or ".." in path.split("/") or path.startswith(BLOCKED_PREFIXES):
            raise ChangeError(f"Refusing to edit {path!r}.")
        if has_secret(json.dumps(edit)):
            raise ChangeError(f"The edit to {path} contains a secret or {MARK} text.")
        if "create" in edit:
            files[path] = str(edit["create"])
            originals.setdefault(path, None)
            continue
        find, replace = edit.get("find"), edit.get("replace")
        if not isinstance(find, str) or not isinstance(replace, str) or not find:
            raise ChangeError(f"Edit for {path} needs find and replace text.")
        if path not in files:
            try:
                files[path] = repo.file_text(path, ref)[0]
                originals[path] = files[path]
            except GitHubError as exc:
                raise ChangeError(f"Cannot read {path}: {exc}") from exc
        count = files[path].count(find)
        if count != 1:
            raise ChangeError(f"The text to replace in {path} appears {count} times; it must appear exactly once.")
        files[path] = files[path].replace(find, replace)
    if len(files) > MAX_FILES:
        raise ChangeError(f"The change touches {len(files)} files; the limit is {MAX_FILES}.")
    return files, originals


def build_change(repo: GitHubRepo, text: str, kind: str | None = None) -> Change:
    data = last_json_object(text)
    if not data or not isinstance(data.get("edits"), list) or not data["edits"]:
        raise ChangeError("The model did not return any edits.")
    files, originals = apply_edits(repo, data["edits"])
    problems = shape_problems(kind, originals, files) if kind else []
    if problems:
        raise ChangeError("The change breaks the pull request rules: " + "; ".join(problems) + ".")
    title = str(data.get("title", "")).strip() or "Support agent change"
    return Change(title[:100], str(data.get("body", "")).strip(), files)


def pr_body(change: Change, report: Report, kind: str, link) -> str:
    evidence = "\n".join(
        f"- [`{e.path}{f':{e.line}' if e.line else ''}`]({link(e.path, e.line)}) {e.note}".rstrip()
        for e in report.evidence
    )
    return redact(
        "\n\n".join(
            part
            for part in [
                f"> Draft opened by support-agent from a Slack report. "
                f"A {kind} written by an AI model: review before merging.",
                change.body,
                "## Reported problem\n" + report.question,
                f"## Investigation ({report.confidence} confidence)\n{report.summary}\n\n"
                f"**Root cause:** {report.root_cause}",
                "## Evidence\n" + evidence if evidence else "",
                issue_link(report, kind),
            ]
            if part
        )
    )


def issue_link(report: Report, kind: str) -> str:
    if not report.issue:
        return ""
    return f"{'Fixes' if kind == 'fix' else 'Refs'} #{report.issue}"


class PullRequestAuthor:
    def __init__(self, provider: Provider, tools: ToolExecutor, repo: GitHubRepo, max_steps: int = 10):
        self.provider = provider
        self.tools = tools
        self.repo = repo
        self.max_steps = max_steps

    def write(self, report: Report, kind: str) -> Change:
        plan = getattr(report, kind)
        if kind not in KINDS or plan is None:
            raise ChangeError(f"The report has no {kind} plan.")
        system = AUTHOR_PROMPT.format(repo=self.repo.repo, kind=kind, kind_rule=KIND_RULES[kind])
        prompt = (
            f"Problem: {report.question}\nRoot cause: {report.root_cause}\n"
            f"{KINDS[kind]} plan: {plan.summary}\nFiles named in the plan: {', '.join(plan.files) or 'none'}"
        )
        run = self.provider.run(system, prompt, self.tools, self.max_steps)
        try:
            return build_change(self.repo, run.text, kind)
        except ChangeError as first:
            log.info("Retrying %s after: %s", kind, first)
            retry = f"{prompt}\n\nYour previous answer could not be applied: {first} Read the file again and fix it."
            return build_change(self.repo, self.provider.run(system, retry, self.tools, self.max_steps).text, kind)

    def open(self, report: Report, kind: str, report_id: str) -> dict:
        change = self.write(report, kind)
        branch = f"support-agent/{kind}-{slug(change.title)}-{report_id[:6]}"
        title = f"{KINDS[kind]}: {change.title}"
        body = pr_body(change, report, kind, self.repo.blob_url)
        return self.repo.open_draft_pr(branch, title, body, change.files, title)
