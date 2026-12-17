import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from .connectors.base import ConnectorError
from .github import GitHubError, GitHubRepo
from .redaction import redact

DRIVER_ERRORS = {"psycopg", "google"}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., Any]
    data: bool = False

    def spec(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


def params(required: tuple[str, ...] = (), **properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


STRING = {"type": "string"}
INTEGER = {"type": "integer"}


class Toolbox:
    def __init__(self, repo: GitHubRepo, extra: list[Tool] | None = None):
        self.repo = repo
        self.tools = {
            t.name: t
            for t in [
                Tool("repo_info", "The repository's description, language and default branch.", params(), repo.info),
                Tool(
                    "list_dir",
                    "List files and folders at a path ('' for the root).",
                    params(path=STRING),
                    repo.list_dir,
                ),
                Tool(
                    "read_file",
                    "Read a file with line numbers. Use start_line and end_line for long files.",
                    params(("path",), path=STRING, start_line=INTEGER, end_line=INTEGER),
                    repo.read_file,
                ),
                Tool(
                    "search_code",
                    "Search the code on the default branch (git grep, case-insensitive, extended regex). "
                    "Use an error message, function name or route. Optional path limits it to a folder or glob.",
                    params(("query",), query=STRING, path=STRING),
                    repo.search_code,
                ),
                Tool(
                    "recent_commits",
                    "Latest commits, optionally only those touching a path. Recent changes often cause new bugs.",
                    params(path=STRING),
                    repo.recent_commits,
                ),
                Tool("get_commit", "A commit's message and diff.", params(("sha",), sha=STRING), repo.get_commit),
                Tool(
                    "search_issues",
                    "Search issues and pull requests, open or closed, for the same problem.",
                    params(("query",), query=STRING),
                    repo.search_issues,
                ),
                Tool(
                    "get_issue",
                    "An issue or pull request with its comments.",
                    params(("number",), number=INTEGER),
                    repo.get_issue,
                ),
            ]
        }
        for tool in extra or []:
            self.tools[tool.name] = tool

    def specs(self) -> list[dict[str, Any]]:
        return [t.spec() for t in self.tools.values()]

    def call(self, name: str, arguments: dict[str, Any] | str | None) -> str:
        tool = self.tools.get(name)
        if tool is None:
            return json.dumps({"error": f"unknown tool {name}"})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                return json.dumps({"error": "arguments were not valid JSON"})
        allowed = tool.parameters["properties"]
        kwargs = {k: v for k, v in (arguments or {}).items() if k in allowed and v is not None}
        missing = [k for k in tool.parameters["required"] if k not in kwargs]
        if missing:
            return json.dumps({"error": f"missing {', '.join(missing)}"})
        try:
            result = json.dumps(tool.fn(**kwargs), default=str)
        except (GitHubError, ConnectorError, httpx.HTTPError, ValueError, TypeError) as exc:
            return json.dumps({"error": str(exc)})
        except Exception as exc:
            if type(exc).__module__.split(".")[0] not in DRIVER_ERRORS:
                raise
            return json.dumps({"error": f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"})
        return redact(result, data=True) if tool.data else result
