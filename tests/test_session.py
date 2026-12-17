import json

from support_agent.investigator import Investigator
from support_agent.llm.openai_compatible import OpenAICompatibleProvider
from support_agent.session import SUBMIT, Budget, Session
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub
from .fake_llm import ScriptedOpenAI, completion, tool_call


def session(**budget):
    return Session(Toolbox(FakeGitHub().repo()), "checkout 500", Budget(**budget))


def evidence_of(result: str) -> str:
    return json.loads(result)["evidence_id"]


def good_report(ev: str, **extra):
    return {
        "summary": "Checkout fails without a discount.",
        "root_cause": "total() reads discount.amount without a None check.",
        "confidence": "high",
        "evidence": [{"id": ev, "path": "app/checkout.py", "line": 3, "note": "dereferences discount"}],
        **extra,
    }


def test_tool_results_carry_a_stable_evidence_id():
    s = session()
    first = s.call("read_file", {"path": "app/checkout.py"})
    again = s.call("read_file", '{"path": "app/checkout.py"}')
    assert evidence_of(first) == evidence_of(again)
    assert json.loads(first)["result"]["path"] == "app/checkout.py"
    assert s.calls == 2 and SUBMIT in [t["function"]["name"] for t in s.specs()]


def test_report_citing_unknown_or_unrelated_evidence_is_rejected():
    s = session()
    ev = evidence_of(s.call("recent_commits", {}))
    report = good_report(ev)
    report["evidence"].append({"id": "ev-made-up", "path": "app/x.py"})
    answer = json.loads(s.call(SUBMIT, report))
    assert answer["error"] == "report rejected"
    assert any("does not mention 'app/checkout.py'" in p for p in answer["problems"])
    assert any("ev-made-up" in p for p in answer["problems"])
    assert not s.finished and s.rejections == 1


def test_confident_report_needs_evidence_and_a_read_fix_file():
    s = session()
    ev = evidence_of(s.call("search_code", {"query": "discount"}))
    problems = json.loads(s.call(SUBMIT, {**good_report(ev), "evidence": []}))["problems"]
    assert "a high or medium confidence report must cite evidence" in problems
    fix = {"summary": "guard", "files": ["app/checkout.py"]}
    problems = json.loads(s.call(SUBMIT, good_report(ev, fix=fix)))["problems"]
    assert any("read_file" in p for p in problems)
    s.call("read_file", {"path": "app/checkout.py"})
    assert json.loads(s.call(SUBMIT, good_report(ev, fix=fix)))["ok"]
    assert s.report.evidence[0].id == ev and s.report.fix.files == ["app/checkout.py"]


def test_three_rejections_end_the_session():
    s = session()
    for _ in range(3):
        s.call(SUBMIT, {})
    assert s.exhausted


def test_budget_stops_tool_calls():
    s = session(max_tool_calls=1)
    s.call("recent_commits", {})
    assert s.exhausted
    assert "budget is used up" in s.call("recent_commits", {})
    t = session(max_tokens=100)
    t.charge(150)
    assert t.exhausted


def test_time_budget_uses_the_clock():
    now = [0.0]
    s = Session(Toolbox(FakeGitHub().repo()), "q", Budget(max_seconds=10), clock=lambda: now[0])
    assert not s.exhausted
    now[0] = 11
    assert s.exhausted


def test_loop_stops_as_soon_as_the_report_is_accepted():
    client = ScriptedOpenAI(
        completion(calls=[tool_call("c1", "search_code", query="discount")]),
        completion(calls=[tool_call("c2", SUBMIT, **good_report("PLACEHOLDER"))]),
    )

    def fill_in(**kwargs):
        last = kwargs["messages"][-1]
        if last.get("role") == "tool":
            ev = json.loads(last["content"])["evidence_id"]
            client.responses[0].choices[0].message.tool_calls[0].function.arguments = json.dumps(good_report(ev))
        return original(**kwargs)

    original = client.create
    client.chat.completions.create = fill_in
    provider = OpenAICompatibleProvider("m", "http://x", "", client=client)
    report = Investigator(provider, Toolbox(FakeGitHub().repo()), "acme/shop").investigate("checkout 500")
    assert report.confidence == "high" and report.evidence[0].id.startswith("ev-")
    assert client.responses == []
    assert report.steps[0] == "search_code(query='discount')"


def test_budget_exhaustion_forces_a_text_answer_and_caps_confidence():
    client = ScriptedOpenAI(
        completion(calls=[tool_call("c1", "search_code", query="discount")]),
        completion(
            content='{"summary": "s", "root_cause": "r", "confidence": "high", '
            '"evidence": [{"path": "app/checkout.py"}, {"path": "never/seen.py"}]}'
        ),
    )
    provider = OpenAICompatibleProvider("m", "http://x", "", client=client)
    agent = Investigator(provider, Toolbox(FakeGitHub().repo()), "acme/shop", budget=Budget(max_tool_calls=1))
    report = agent.investigate("q")
    assert report.confidence == "medium"
    assert [e.path for e in report.evidence] == ["app/checkout.py"]
    assert "tools" not in client.requests[-1]
