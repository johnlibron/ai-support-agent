from dataclasses import dataclass, field
from typing import Any, Protocol

MAX_TOOL_RESULT_CHARS = 8000


class ToolExecutor(Protocol):
    def specs(self) -> list[dict[str, Any]]: ...

    def call(self, name: str, arguments: dict[str, Any] | str | None) -> str: ...


@dataclass
class AgentRun:
    text: str
    steps: list[str] = field(default_factory=list)
    stopped_early: bool = False


class Provider(Protocol):
    name: str

    def run(self, system: str, prompt: str, tools: ToolExecutor, max_steps: int) -> AgentRun: ...


def clip(result: str, limit: int = MAX_TOOL_RESULT_CHARS) -> str:
    if len(result) <= limit:
        return result
    return result[:limit] + f"\n... [cut: {len(result) - limit} more characters; ask for a narrower range]"


def charge(tools: ToolExecutor, tokens: int | None) -> None:
    if tokens and hasattr(tools, "charge"):
        tools.charge(int(tokens))


def describe_call(name: str, arguments: dict[str, Any]) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in arguments.items())
    return f"{name}({args})"
