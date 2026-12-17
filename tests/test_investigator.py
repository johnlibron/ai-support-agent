from types import SimpleNamespace

from support_agent.investigator import Investigator
from support_agent.llm.anthropic_provider import AnthropicProvider
from support_agent.llm.openai_compatible import OpenAICompatibleProvider
from support_agent.report import parse_report
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub
from .fake_llm import FINAL, ScriptedOpenAI, completion, tool_call


def toolbox():
    return Toolbox(FakeGitHub().repo())


def test_openai_loop_runs_tools_then_parses_the_report():
    client = ScriptedOpenAI(
        completion(calls=[tool_call("c1", "search_code", query="discount")]),
        completion(calls=[tool_call("c2", "read_file", path="app/checkout.py")]),
        completion(content=FINAL),
    )
    provider = OpenAICompatibleProvider("m", "http://x", "", client=client)
    report = Investigator(provider, toolbox(), "acme/shop").investigate("checkout 500")
    assert report.confidence == "high"
    assert report.fix.files == ["app/checkout.py"]
    assert report.workaround.summary.startswith("Turn off")
    assert report.steps == ["search_code(query='discount')", "read_file(path='app/checkout.py')"]
    tool_message = client.requests[1]["messages"][-1]
    assert tool_message["role"] == "tool" and "discount.amount" in tool_message["content"]
    assert "acme/shop" in client.requests[0]["messages"][0]["content"]


def test_step_limit_forces_a_report_and_caps_confidence():
    endless = [completion(calls=[tool_call(f"c{i}", "search_code", query=f"discount{i}?")]) for i in range(2)]
    client = ScriptedOpenAI(*endless, completion(content=FINAL))
    provider = OpenAICompatibleProvider("m", "http://x", "", client=client)
    report = Investigator(provider, toolbox(), "acme/shop", max_steps=2).investigate("slow")
    assert report.confidence == "medium"
    assert "tools" not in client.requests[-1]


def test_unstructured_answer_becomes_a_low_confidence_report():
    report = parse_report("q", "I think it is the database.", [])
    assert report.confidence == "low" and report.summary == "I think it is the database."


def test_bad_confidence_and_evidence_are_cleaned():
    report = parse_report(
        "q", '{"summary": "s", "confidence": "certain", "evidence": [{"line": 3}, {"path": "a.py", "line": "x"}]}', []
    )
    assert report.confidence == "low"
    assert [(e.path, e.line) for e in report.evidence] == [("a.py", None)]


class FakeAnthropic:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def block(type_, **fields):
    return SimpleNamespace(type=type_, **fields)


def test_anthropic_loop_returns_tool_results_and_uses_fallbacks():
    client = FakeAnthropic(
        SimpleNamespace(
            stop_reason="tool_use",
            content=[block("tool_use", id="t1", name="search_code", input={"query": "discount"})],
        ),
        SimpleNamespace(stop_reason="end_turn", content=[block("text", text=FINAL)]),
    )
    report = Investigator(AnthropicProvider(client=client), toolbox(), "acme/shop").investigate("checkout 500")
    assert report.confidence == "high"
    first, second = client.requests
    assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
    assert first["tools"][0]["input_schema"]["type"] == "object"
    result = second["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "t1"


def test_anthropic_refusal_is_reported_not_raised():
    client = FakeAnthropic(SimpleNamespace(stop_reason="refusal", content=[]))
    report = Investigator(AnthropicProvider(client=client), toolbox(), "acme/shop").investigate("x")
    assert report.confidence == "low" and "declined" in report.summary
