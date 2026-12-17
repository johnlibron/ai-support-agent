from typing import Any

from .base import AgentRun, ToolExecutor, charge, clip, describe_call

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
OUT_OF_BUDGET = "You are out of budget for tools. Answer now with the report as JSON in a ```json block."


def anthropic_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "name": s["function"]["name"],
            "description": s["function"]["description"],
            "input_schema": s["function"]["parameters"],
        }
        for s in specs
    ]


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", client: Any = None):
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.client = client
        self.model = model
        self.effort = effort

    def create(self, **kwargs) -> Any:
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            output_config={"effort": self.effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
            **kwargs,
        )

    def run(self, system: str, prompt: str, tools: ToolExecutor, max_steps: int) -> AgentRun:
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        steps: list[str] = []
        specs = anthropic_tools(tools.specs())
        for _ in range(max_steps):
            response = self.create(system=system, tools=specs, messages=messages)
            usage = getattr(response, "usage", None)
            charge(tools, getattr(usage, "input_tokens", 0) + getattr(usage, "output_tokens", 0))
            if response.stop_reason == "refusal":
                return AgentRun("The model declined to investigate this request.", steps)
            text = "".join(b.text for b in response.content if b.type == "text")
            uses = [b for b in response.content if b.type == "tool_use"]
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue
            if not uses:
                return AgentRun(text, steps)
            results = []
            for use in uses:
                steps.append(describe_call(use.name, use.input))
                result = tools.call(use.name, use.input)
                results.append({"type": "tool_result", "tool_use_id": use.id, "content": clip(result)})
            messages.append({"role": "user", "content": results})
            if getattr(tools, "finished", False):
                return AgentRun(text, steps)
            if getattr(tools, "exhausted", False):
                break
        messages.append({"role": "user", "content": OUT_OF_BUDGET})
        response = self.create(system=system, messages=messages, tools=specs, tool_choice={"type": "none"})
        text = "".join(b.text for b in response.content if b.type == "text")
        return AgentRun(text, steps, stopped_early=True)
