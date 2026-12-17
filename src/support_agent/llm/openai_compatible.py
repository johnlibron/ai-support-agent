import json
from typing import Any

from .base import AgentRun, ToolExecutor, charge, clip, describe_call


class OpenAICompatibleProvider:
    def __init__(self, model: str, base_url: str, api_key: str, client: Any = None, name: str = "openai-compatible"):
        if client is None:
            from openai import OpenAI

            client = OpenAI(base_url=base_url, api_key=api_key or "not-needed")
        self.client = client
        self.model = model
        self.name = name

    def run(self, system: str, prompt: str, tools: ToolExecutor, max_steps: int) -> AgentRun:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        steps: list[str] = []
        for _ in range(max_steps):
            response = self.client.chat.completions.create(model=self.model, messages=messages, tools=tools.specs())
            charge(tools, getattr(getattr(response, "usage", None), "total_tokens", 0))
            message = response.choices[0].message
            calls = message.tool_calls or []
            if not calls:
                return AgentRun(message.content or "", steps)
            messages.append(
                {
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.function.name, "arguments": c.function.arguments},
                        }
                        for c in calls
                    ],
                }
            )
            for call in calls:
                try:
                    arguments = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                steps.append(describe_call(call.function.name, arguments))
                result = tools.call(call.function.name, call.function.arguments)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": clip(result)})
            if getattr(tools, "finished", False):
                return AgentRun(message.content or "", steps)
            if getattr(tools, "exhausted", False):
                break
        messages.append(
            {"role": "user", "content": "You are out of budget for tools. Answer now with the report as JSON."}
        )
        response = self.client.chat.completions.create(model=self.model, messages=messages)
        return AgentRun(response.choices[0].message.content or "", steps, stopped_early=True)
