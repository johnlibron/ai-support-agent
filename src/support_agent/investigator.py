import logging

from .llm import Provider, ToolExecutor
from .redaction import redact
from .report import Report, parse_report
from .session import SUBMIT, Budget, Session

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a support engineer investigating a problem reported in production.
The code on the repository's default branch ({repo}) is what is running in production.

Investigate before you answer:
1. Search the code for the error message, route, function or feature the report mentions.
2. Read the relevant files around the matches.
3. Check recent commits that touched those files; a recent change is a common cause.
4. Search issues and pull requests for earlier reports of the same problem.
5. When production tools are available (database, logs, tickets, deployments), use them to check the
   data, errors and deployed version behind the report. They are read-only and their results are real
   customer data: quote only what the diagnosis needs.

Rules:
- Every tool result starts with an evidence_id. Base every claim on a tool result and cite its
  evidence_id with the path it shows. Claims you cannot cite do not go in the report.
- If the evidence is thin, say so and set confidence to low. Do not guess a cause.
- A fix is a code change that removes the cause; read the files it changes first. A workaround gets
  users unblocked without the fix (a config or feature-flag change, a data correction script, a guard).
  Leave either out when there is none.
- Never include secrets, tokens or personal data in the report.
- You have a limited budget of tool calls and time. Stop investigating once the cause is clear.

Finish by calling {submit}. If it is rejected, fix the problems it lists and call it again.
If you cannot call tools, answer instead with only a JSON object in a ```json block:
{{
  "summary": "two or three sentences for the person who reported it",
  "root_cause": "what is wrong and why, citing the code",
  "confidence": "high | medium | low",
  "evidence": [{{"id": "ev-...", "path": "app/x.py", "line": 42, "note": "what this line shows"}}],
  "fix": {{"summary": "the code change", "files": ["app/x.py"]}},
  "workaround": {{"summary": "how to unblock users now", "files": []}},
  "fault_location": {{"path": "app/x.py", "symbol": "function, class or route"}}
}}"""


def scrub(report: Report) -> None:
    report.summary = redact(report.summary)
    report.root_cause = redact(report.root_cause)
    for e in report.evidence:
        e.note = redact(e.note)
    for plan in (report.fix, report.workaround):
        if plan:
            plan.summary = redact(plan.summary)


class Investigator:
    def __init__(
        self,
        provider: Provider,
        tools: ToolExecutor,
        repo: str,
        max_steps: int = 20,
        budget: Budget | None = None,
    ):
        self.provider = provider
        self.tools = tools
        self.repo = repo
        self.max_steps = max_steps
        self.budget = budget or Budget()

    def investigate(self, question: str) -> Report:
        log.info("Investigating with %s: %s", self.provider.name, question)
        session = Session(self.tools, question, self.budget)
        run = self.provider.run(
            SYSTEM_PROMPT.format(repo=self.repo, submit=SUBMIT),
            f"Reported problem:\n{question}",
            session,
            self.max_steps,
        )
        report = session.report or session.check_unsubmitted(parse_report(question, run.text, run.steps))
        report.steps = [redact(step) for step in run.steps]
        scrub(report)
        if (run.stopped_early or session.exhausted) and report.confidence == "high":
            report.confidence = "medium"
        log.info("Done: %s confidence, %d tool calls, %d tokens", report.confidence, session.calls, session.tokens)
        return report
