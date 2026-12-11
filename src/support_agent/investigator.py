import logging

from .llm import Provider, ToolExecutor
from .report import Report, parse_report

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a support engineer investigating a problem reported in production.
The code on the repository's default branch ({repo}) is what is running in production.

Investigate before you answer:
1. Search the code for the error message, route, function or feature the report mentions.
2. Read the relevant files around the matches.
3. Check recent commits that touched those files; a recent change is a common cause.
4. Search issues and pull requests for earlier reports of the same problem.

Rules:
- Base every claim on something a tool returned. Cite files with paths and line numbers.
- If the evidence is thin, say so and set confidence to low. Do not guess a cause.
- A fix is a code change that removes the cause. A workaround gets users unblocked without
  the fix (a config or feature-flag change, a data correction script, a guard). Either may be null.
- Never include secrets, tokens or personal data in the report.

When you are done, answer with only a JSON object in a ```json block:
{{
  "summary": "two or three sentences for the person who reported it",
  "root_cause": "what is wrong and why, citing the code",
  "confidence": "high | medium | low",
  "evidence": [{{"path": "app/x.py", "line": 42, "note": "what this line shows"}}],
  "fix": {{"summary": "the code change", "files": ["app/x.py"]}} or null,
  "workaround": {{"summary": "how to unblock users now", "files": []}} or null
}}"""


class Investigator:
    def __init__(self, provider: Provider, tools: ToolExecutor, repo: str, max_steps: int = 12):
        self.provider = provider
        self.tools = tools
        self.repo = repo
        self.max_steps = max_steps

    def investigate(self, question: str) -> Report:
        log.info("Investigating with %s: %s", self.provider.name, question)
        run = self.provider.run(
            SYSTEM_PROMPT.format(repo=self.repo),
            f"Reported problem:\n{question}",
            self.tools,
            self.max_steps,
        )
        report = parse_report(question, run.text, run.steps)
        if run.stopped_early and report.confidence == "high":
            report.confidence = "medium"
        return report
