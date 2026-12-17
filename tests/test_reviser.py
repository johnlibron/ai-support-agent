import json

import httpx
import pytest

from support_agent.llm.openai_compatible import OpenAICompatibleProvider
from support_agent.reviser import HANDOFF, Reviser, RevisionStore, check_replies, collect_asks, history
from support_agent.tools import Toolbox

from .fake_github import REPO, FakeGitHub
from .fake_llm import ScriptedOpenAI, completion

BRANCH = "support-agent/fix-guard-discount-abc123"
PULL = {"number": 12, "title": "Fix: guard", "body": "b", "head": {"ref": BRANCH, "sha": "head1"}}
INLINE = {
    "id": 501,
    "user": {"login": "ana"},
    "author_association": "OWNER",
    "body": "Use 0 rather than None here.",
    "path": "app/checkout.py",
    "line": 3,
}


def github_for(issue_comments=(), review_comments=(INLINE,), reviews=(), branch_head="head1"):
    github = FakeGitHub()
    routes = github.routes
    base = f"/repos/{REPO}"
    ok = lambda payload: lambda _: httpx.Response(200, json=payload)  # noqa: E731
    routes[("GET", f"{base}/pulls")] = ok([PULL, {**PULL, "number": 3, "head": {"ref": "dev/x", "sha": "s"}}])
    routes[("GET", f"{base}/pulls/12/files")] = ok([{"filename": "app/checkout.py", "patch": "@@ -1 +1 @@"}])
    routes[("GET", f"{base}/pulls/12/comments")] = ok(list(review_comments))
    routes[("GET", f"{base}/pulls/12/reviews")] = ok(list(reviews))
    routes[("GET", f"{base}/issues/12/comments")] = ok(list(issue_comments))
    routes[("GET", f"{base}/git/ref/heads/{BRANCH}")] = ok({"object": {"sha": branch_head}})
    routes[("PATCH", f"{base}/git/refs/heads/{BRANCH}")] = ok({})
    routes[("POST", f"{base}/pulls/12/comments/501/replies")] = ok({})
    routes[("POST", f"{base}/issues/12/comments")] = ok({})
    return github


def model_answer(**data):
    return completion(content="```json\n" + json.dumps(data) + "\n```")


CHANGE = {
    "replies": [{"ask": "rc-501", "action": "changed", "text": "Now uses 0."}],
    "edits": [
        {"path": "app/checkout.py", "find": "discount.amount", "replace": "(discount.amount if discount else 0)"}
    ],
    "commit_message": "Default a missing discount to 0",
}


def reviser(github, *answers, tmp_path):
    repo = github.repo()
    client = ScriptedOpenAI(*answers)
    provider = OpenAICompatibleProvider("m", "http://x", "", client=client)
    return Reviser(provider, Toolbox(repo), repo, RevisionStore(tmp_path)), client


def writes(github):
    return [(m, p.removeprefix(f"/repos/{REPO}"), b) for m, p, b in github.calls if m != "GET"]


def test_inline_review_gets_a_commit_and_a_threaded_reply(tmp_path):
    github = github_for()
    agent, client = reviser(github, model_answer(**CHANGE), tmp_path=tmp_path)
    assert agent.poll_once() == 1
    calls = writes(github)
    patch = next(b for m, p, b in calls if m == "PATCH")
    assert patch == {"sha": "commit2", "force": False}
    commit = next(b for m, p, b in calls if p == "/git/commits")
    assert commit["parents"] == ["head1"] and "Support-Agent-Round: 1" in commit["message"]
    reply = next(b for m, p, b in calls if p.endswith("/replies"))
    assert "**changed**: Now uses 0." in reply["body"]
    summary = next(b for m, p, b in calls if p == "/issues/12/comments")
    assert "round=1 handled=rc-501" in summary["body"]
    assert "read_pull_file" in str(client.requests[0]["tools"])
    assert not list(tmp_path.iterdir())


def test_handled_asks_and_own_comments_are_ignored(tmp_path):
    ours = {
        "id": 9,
        "user": {"login": "ana"},
        "author_association": "OWNER",
        "body": "<!-- support-agent:revision round=1 handled=rc-501 -->\nRound 1",
    }
    reply = {**INLINE, "id": 502, "body": "<!-- support-agent:reply -->\n**answer**: x"}
    github = github_for(issue_comments=[ours], review_comments=[INLINE, reply])
    agent, client = reviser(github, tmp_path=tmp_path)
    assert agent.poll_once() == 0 and client.requests == []


def test_only_members_and_mentions_count():
    outsider = {**INLINE, "id": 7, "author_association": "NONE"}
    chatter = {"id": 8, "user": {"login": "bo"}, "author_association": "MEMBER", "body": "nice"}
    mention = {"id": 9, "user": {"login": "bo"}, "author_association": "MEMBER", "body": "@support-agent why 0?"}
    review = {
        "id": 4,
        "user": {"login": "bo"},
        "author_association": "MEMBER",
        "body": "Rename it",
        "state": "COMMENTED",
    }
    empty = {**review, "id": 5, "body": ""}
    github = github_for(review_comments=[INLINE, outsider], reviews=[review, empty])
    asks = collect_asks(github.repo(), 12, [chatter, mention], set())
    assert [a.id for a in asks] == ["rc-501", "rv-4", "ic-9"]


def test_reply_rules():
    asks = collect_asks(github_for().repo(), 12, [], set())
    assert check_replies(CHANGE, asks, True) == []
    assert "a 'changed' reply needs edits that make the change" in check_replies(CHANGE, asks, False)
    answer_only = {"replies": [{"ask": "rc-501", "action": "answer", "text": "x"}]}
    assert "edits need at least one 'changed' reply that explains them" in check_replies(answer_only, asks, True)
    twice = {"replies": [{"ask": "rc-501", "action": "answer"}] * 2 + [{"ask": "rc-9", "action": "maybe"}]}
    problems = check_replies(twice, asks, False)
    assert any("exactly once (found 2)" in p for p in problems)
    assert any("rc-9 is not one of the asks" in p for p in problems)
    assert any("action must be one of" in p for p in problems)


def test_invalid_answers_end_in_a_question_without_a_push(tmp_path):
    bad = model_answer(replies=[], edits=[])
    agent, _ = reviser(github := github_for(), bad, bad, tmp_path=tmp_path)
    assert agent.poll_once() == 1
    calls = writes(github)
    assert not any(m == "PATCH" for m, _, _ in calls)
    assert "**question**" in next(b for m, p, b in calls if p.endswith("/replies"))["body"]


def test_weakening_tests_in_a_revision_is_refused(tmp_path, monkeypatch):
    weaken = {
        **CHANGE,
        "edits": [{"path": "tests/test_checkout.py", "find": "assert total(cart) == 10\n", "replace": ""}],
    }
    from . import fake_github

    monkeypatch.setitem(fake_github.FILES, "tests/test_checkout.py", "def test_a():\n    assert total(cart) == 10\n")
    github = github_for()
    agent, client = reviser(github, model_answer(**weaken), model_answer(**weaken), tmp_path=tmp_path)
    agent.poll_once()
    assert "loses assertions" in client.requests[1]["messages"][1]["content"]
    assert not any(m == "PATCH" for m, _, _ in writes(github))


def test_branch_moved_by_a_person_is_not_overwritten(tmp_path):
    github = github_for(branch_head="someone-else")
    agent, _ = reviser(github, model_answer(**CHANGE), tmp_path=tmp_path)
    assert agent.poll_once() == 0
    assert writes(github) == [] and not list(tmp_path.iterdir())


def test_pending_revision_is_posted_without_asking_the_model_again(tmp_path):
    github = github_for()
    first, _ = reviser(github, model_answer(**CHANGE), tmp_path=tmp_path)
    revision = first.write(PULL, collect_asks(github.repo(), 12, [], set()), 1)
    revision.pushed = True
    first.store.save(revision)
    again, client = reviser(github, tmp_path=tmp_path)
    assert again.poll_once() == 1 and client.requests == []
    assert not any(m == "PATCH" for m, _, _ in writes(github))


def test_hands_over_after_the_round_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MAX_REVISION_ROUNDS", "2")
    ours = {
        "id": 9,
        "user": {"login": "x"},
        "author_association": "OWNER",
        "body": "<!-- support-agent:revision round=2 handled=rc-1 -->",
    }
    github = github_for(issue_comments=[ours])
    agent, client = reviser(github, tmp_path=tmp_path)
    agent.poll_once()
    [(_, _, body)] = writes(github)
    assert HANDOFF in body["body"] and client.requests == []
    assert history([ours, {"body": HANDOFF}]) == (2, {"rc-1"}, True)


@pytest.mark.parametrize(("branch", "kind"), [("support-agent/workaround-x", "workaround"), (BRANCH, "fix")])
def test_kind_comes_from_the_branch(branch, kind):
    from support_agent.reviser import kind_of

    assert kind_of(branch) == kind
