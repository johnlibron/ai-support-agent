import json
import logging
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .github import BranchMoved, GitHubError, GitHubRepo
from .llm import Provider
from .pull_requests import ChangeError, apply_edits, shape_problems
from .redaction import redact
from .report import last_json_object
from .tools import STRING, Tool, params

log = logging.getLogger(__name__)

MARKER = "<!-- support-agent:"
ROUND = re.compile(r"<!-- support-agent:revision round=(\d+) handled=([\w,-]*) -->")
HANDOFF = "<!-- support-agent:handoff -->"
REVIEWERS = {"OWNER", "MEMBER", "COLLABORATOR"}
MENTION = re.compile(r"@support-agent\b", re.I)
ACTIONS = ("answer", "changed", "declined", "question")

REVISER_PROMPT = """You revise a draft pull request you opened on {repo} after people reviewed it.
The pull request is a {kind}. Branch: {branch}.

Answer every ask exactly once, with one of these actions:
- answer: reply to a question, no code change
- changed: you changed the code for it (then "edits" must make that change)
- declined: you disagree; say why in one or two sentences
- question: you need more information before you can act

Read the files at the pull request's head with read_pull_file before editing them, so every "find" is copied
exactly. Keep changes small. Never delete, skip or loosen tests.

Answer with only a JSON object in a ```json block:
{{
  "replies": [{{"ask": "rc-123", "action": "answer | changed | declined | question", "text": "your reply"}}],
  "edits": [{{"path": "app/x.py", "find": "exact text at the head", "replace": "new text"}}],
  "commit_message": "short imperative summary of the edits"
}}"""


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass
class Ask:
    id: str
    source: str
    author: str
    body: str
    path: str = ""
    line: int | None = None
    comment_id: int | None = None


@dataclass
class Revision:
    pr: int
    round: int
    head: str
    branch: str
    replies: list[dict[str, str]]
    asks: list[dict[str, Any]]
    files: dict[str, str] = field(default_factory=dict)
    message: str = ""
    pushed: bool = False


class RevisionStore:
    """Holds a revision between asking the model and posting the replies, so a crash never re-asks the model."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, pr: int) -> Path:
        return self.root / f"pr-{int(pr)}.json"

    def load(self, pr: int) -> Revision | None:
        path = self.path(pr)
        return Revision(**json.loads(path.read_text())) if path.exists() else None

    def save(self, revision: Revision) -> None:
        self.path(revision.pr).write_text(json.dumps(asdict(revision)))

    def clear(self, pr: int) -> None:
        self.path(pr).unlink(missing_ok=True)


def is_reviewer(item: dict[str, Any]) -> bool:
    return item.get("author_association") in REVIEWERS and MARKER not in (item.get("body") or "")


def history(comments: list[dict[str, Any]]) -> tuple[int, set[str], bool]:
    rounds, handled, handed_off = 0, set(), False
    for c in comments:
        body = c.get("body") or ""
        for number, ids in ROUND.findall(body):
            rounds = max(rounds, int(number))
            handled.update(i for i in ids.split(",") if i)
        handed_off = handed_off or HANDOFF in body
    return rounds, handled, handed_off


def collect_asks(repo: GitHubRepo, pr: int, comments: list[dict[str, Any]], handled: set[str]) -> list[Ask]:
    asks = []
    for c in repo.review_comments(pr):
        if is_reviewer(c):
            asks.append(
                Ask(
                    f"rc-{c['id']}",
                    "review_comment",
                    c["user"]["login"],
                    c["body"],
                    c.get("path") or "",
                    c.get("line"),
                    c["id"],
                )
            )
    for r in repo.reviews(pr):
        if is_reviewer(r) and (r.get("body") or "").strip():
            asks.append(Ask(f"rv-{r['id']}", "review", r["user"]["login"], r["body"]))
    for c in comments:
        if is_reviewer(c) and MENTION.search(c.get("body") or ""):
            asks.append(Ask(f"ic-{c['id']}", "comment", c["user"]["login"], c["body"]))
    return [a for a in asks if a.id not in handled]


def check_replies(data: dict[str, Any], asks: list[Ask], has_edits: bool) -> list[str]:
    problems = []
    replies = data.get("replies") if isinstance(data.get("replies"), list) else []
    seen = [str(r.get("ask")) for r in replies if isinstance(r, dict)]
    for ask in asks:
        if seen.count(ask.id) != 1:
            problems.append(f"reply to {ask.id} exactly once (found {seen.count(ask.id)})")
    for ask_id in set(seen) - {a.id for a in asks}:
        problems.append(f"{ask_id} is not one of the asks")
    actions = [r.get("action") for r in replies if isinstance(r, dict)]
    if any(a not in ACTIONS for a in actions):
        problems.append(f"action must be one of {', '.join(ACTIONS)}")
    if "changed" in actions and not has_edits:
        problems.append("a 'changed' reply needs edits that make the change")
    if has_edits and "changed" not in actions:
        problems.append("edits need at least one 'changed' reply that explains them")
    return problems


class PullTools:
    def __init__(self, base, repo: GitHubRepo, head: str):
        self.base = base
        self.read = Tool(
            "read_pull_file",
            "Read a file as it is at the pull request's head, with line numbers.",
            params(("path",), path=STRING),
            lambda path: self.numbered(repo.file_text(path, head)[0]),
        )

    @staticmethod
    def numbered(text: str) -> dict[str, str]:
        return {"content": "\n".join(f"{n:>5}  {line}" for n, line in enumerate(text.splitlines()[:400], 1))}

    def specs(self) -> list[dict[str, Any]]:
        return [*self.base.specs(), self.read.spec()]

    def call(self, name: str, arguments) -> str:
        if name != self.read.name:
            return redact(self.base.call(name, arguments))
        args = json.loads(arguments) if isinstance(arguments, str) else arguments or {}
        try:
            return redact(json.dumps(self.read.fn(str(args.get("path", "")))))
        except GitHubError as exc:
            return json.dumps({"error": str(exc)})


def kind_of(branch: str) -> str:
    return "workaround" if branch.removeprefix("support-agent/").startswith("workaround") else "fix"


class Reviser:
    def __init__(self, provider: Provider, tools, repo: GitHubRepo, store: RevisionStore, max_steps: int = 10):
        self.provider = provider
        self.tools = tools
        self.repo = repo
        self.store = store
        self.max_steps = max_steps
        self.max_rounds = env_int("AGENT_MAX_REVISION_ROUNDS", 6)

    def poll_once(self) -> int:
        done = 0
        for pull in self.repo.agent_pull_requests():
            try:
                done += self.revise(pull)
            except Exception:
                log.exception("Revising PR #%s failed", pull["number"])
        return done

    def revise(self, pull: dict[str, Any]) -> int:
        number = pull["number"]
        pending = self.store.load(number)
        if pending:
            return self.finish(pending)
        comments = self.repo.issue_comments(number)
        rounds, handled, handed_off = history(comments)
        asks = collect_asks(self.repo, number, comments, handled)
        if not asks:
            return 0
        if rounds >= self.max_rounds:
            if not handed_off:
                self.repo.comment_issue(
                    number,
                    f"{HANDOFF}\nI have revised this pull request {rounds} times, my limit. "
                    "It is over to a person now; I won't push to it again.",
                )
            return 0
        revision = self.write(pull, asks, rounds + 1)
        self.store.save(revision)
        return self.finish(revision)

    def write(self, pull: dict[str, Any], asks: list[Ask], round_: int) -> Revision:
        number, branch, head = pull["number"], pull["head"]["ref"], pull["head"]["sha"]
        kind = kind_of(branch)
        system = REVISER_PROMPT.format(repo=self.repo.repo, kind=kind, branch=branch)
        prompt = json.dumps(
            {
                "pull_request": {"number": number, "title": pull["title"], "body": (pull.get("body") or "")[:3000]},
                "changed_files": self.repo.pull_files(number),
                "asks": [asdict(a) for a in asks],
            },
            indent=1,
        )
        tools = PullTools(self.tools, self.repo, head)
        error = None
        for _ in range(2):
            text = self.provider.run(
                system, prompt + (f"\n\nFix this and answer again: {error}" if error else ""), tools, self.max_steps
            ).text
            try:
                return self.check(pull, asks, round_, last_json_object(text) or {})
            except ChangeError as exc:
                error = str(exc)
                log.info("Revision of #%s rejected: %s", number, error)
        replies = [
            {
                "ask": a.id,
                "action": "question",
                "text": "I couldn't work out a valid change for this. A person should take it from here.",
            }
            for a in asks
        ]
        return Revision(number, round_, head, branch, replies, [asdict(a) for a in asks])

    def check(self, pull: dict[str, Any], asks: list[Ask], round_: int, data: dict[str, Any]) -> Revision:
        edits = data.get("edits") if isinstance(data.get("edits"), list) else []
        problems = check_replies(data, asks, bool(edits))
        files: dict[str, str] = {}
        if edits and not problems:
            files, originals = apply_edits(self.repo, edits, pull["head"]["sha"])
            problems = shape_problems(kind_of(pull["head"]["ref"]), originals, files, revision=True)
        if problems:
            raise ChangeError("; ".join(problems))
        replies = [
            {"ask": str(r["ask"]), "action": r["action"], "text": redact(str(r.get("text", "")))}
            for r in data["replies"]
        ]
        message = redact(str(data.get("commit_message") or "Address review feedback"))[:72]
        return Revision(
            pull["number"],
            round_,
            pull["head"]["sha"],
            pull["head"]["ref"],
            replies,
            [asdict(a) for a in asks],
            files,
            message,
        )

    def finish(self, revision: Revision) -> int:
        if revision.files and not revision.pushed:
            message = f"{revision.message}\n\nSupport-Agent-Round: {revision.round}"
            try:
                self.repo.push_commit(revision.branch, revision.head, revision.files, message)
            except BranchMoved as exc:
                log.info("Not pushing to #%s: %s. Trying again on the new head next time.", revision.pr, exc)
                self.store.clear(revision.pr)
                return 0
            revision.pushed = True
            self.store.save(revision)
        self.post(revision)
        self.store.clear(revision.pr)
        return 1

    def post(self, revision: Revision) -> None:
        asks = {a["id"]: Ask(**a) for a in revision.asks}
        lines = []
        for reply in revision.replies:
            ask = asks.get(reply["ask"])
            if ask is None:
                continue
            text = f"**{reply['action']}**: {reply['text']}"
            if ask.source == "review_comment" and ask.comment_id:
                self.repo.reply_review_comment(revision.pr, ask.comment_id, f"{MARKER}reply -->\n{text}")
                lines.append(f"- `{ask.path}` ({ask.author}): {reply['action']}, replied in the thread")
            else:
                quote = ask.body.strip().splitlines()[0][:120]
                lines.append(f"- @{ask.author}: _{quote}_\n  {text}")
        pushed = "Pushed one commit with the changes." if revision.files else "No code changes."
        handled = ",".join(asks)
        body = (
            f"<!-- support-agent:revision round={revision.round} handled={handled} -->\n"
            f"**Revision round {revision.round}** of at most {self.max_rounds}. {pushed}\n\n" + "\n".join(lines)
        )
        self.repo.comment_issue(revision.pr, body)

    def run_forever(self, interval: float, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                count = self.poll_once()
                if count:
                    log.info("Revised %d pull request(s)", count)
            except Exception:
                log.exception("Polling pull requests failed")
            stop.wait(interval)
