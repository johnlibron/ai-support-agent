import json

import pytest

from support_agent.github import GitHubError
from support_agent.llm.openai_compatible import OpenAICompatibleProvider
from support_agent.pull_requests import ChangeError, PullRequestAuthor, build_change, slug
from support_agent.report import Evidence, Plan, Report
from support_agent.store import ReportStore
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub
from .fake_llm import ScriptedOpenAI, completion


def answer(edits, title="Treat a missing discount as zero"):
    return "```json\n" + json.dumps({"title": title, "body": "Guards the null discount.", "edits": edits}) + "\n```"


TEST_FILE = {"path": "tests/test_checkout.py", "create": "def test_no_discount():\n    assert total(Cart()) == 10\n"}
GOOD_EDIT = {"path": "app/checkout.py", "find": "discount.amount", "replace": "(discount.amount if discount else 0)"}


@pytest.fixture
def github():
    return FakeGitHub()


def report():
    return Report(
        "checkout 500 with a discount",
        "Null discount.",
        "total() dereferences discount.",
        "high",
        [Evidence("app/checkout.py", 3, "here")],
        fix=Plan("Guard the discount", ["app/checkout.py"]),
        workaround=Plan("Disable the banner"),
    )


def test_find_replace_applies_to_the_current_file(github):
    change = build_change(github.repo(), answer([GOOD_EDIT]))
    assert "(discount.amount if discount else 0)" in change.files["app/checkout.py"]
    assert change.files["app/checkout.py"].startswith("def total(cart):")


def test_new_files_and_several_edits_to_one_file(github):
    edits = [
        {"path": "app/checkout.py", "find": "def total(cart):", "replace": "def total(cart):  # guarded"},
        GOOD_EDIT,
        {"path": "scripts/fix.py", "create": "print('dry run')\n"},
    ]
    files = build_change(github.repo(), answer(edits)).files
    assert "# guarded" in files["app/checkout.py"] and "if discount else 0" in files["app/checkout.py"]
    assert files["scripts/fix.py"] == "print('dry run')\n"


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        ({"path": "app/checkout.py", "find": "nothing like this", "replace": "x"}, "appears 0 times"),
        ({"path": "app/checkout.py", "find": "discount", "replace": "x"}, "appears 3 times"),
        ({"path": ".github/workflows/ci.yml", "create": "x"}, "Refusing"),
        ({"path": "../etc/passwd", "create": "x"}, "Refusing"),
        ({"path": "missing.py", "find": "a", "replace": "b"}, "Cannot read"),
    ],
)
def test_unsafe_or_inexact_edits_are_refused(github, edit, message):
    with pytest.raises(ChangeError, match=message):
        build_change(github.repo(), answer([edit]))


def test_no_edits_is_an_error(github):
    with pytest.raises(ChangeError, match="did not return"):
        build_change(github.repo(), "I would change the checkout.")


def test_slug():
    assert slug("Treat a missing discount as zero!") == "treat-a-missing-discount-as-zero"


def test_author_opens_one_commit_draft_pr_after_a_retry(github):
    client = ScriptedOpenAI(
        completion(content=answer([{"path": "app/checkout.py", "find": "not there", "replace": "x"}])),
        completion(content=answer([GOOD_EDIT, TEST_FILE])),
    )
    repo = github.repo()
    author = PullRequestAuthor(OpenAICompatibleProvider("m", "http://x", "", client=client), Toolbox(repo), repo)
    pr = author.open(report(), "fix", "abc123def456")
    assert pr == {
        "number": 12,
        "url": "https://github.com/acme/shop/pull/12",
        "branch": "support-agent/fix-treat-a-missing-discount-as-zero-abc123",
    }
    assert "could not be applied" in client.requests[1]["messages"][1]["content"]
    posts = {path: body for method, path, body in github.calls if method == "POST"}
    assert posts["/repos/acme/shop/git/trees"]["base_tree"] == "tree1"
    assert posts["/repos/acme/shop/git/commits"]["parents"] == ["head1"]
    assert (
        posts["/repos/acme/shop/git/refs"]["ref"]
        == "refs/heads/support-agent/fix-treat-a-missing-discount-as-zero-abc123"
    )
    pull = posts["/repos/acme/shop/pulls"]
    assert pull["draft"] is True and pull["base"] == "main"
    assert pull["title"] == "Fix: Treat a missing discount as zero"
    assert "review before merging" in pull["body"] and "app/checkout.py:3" in pull["body"]


def test_refuses_branches_outside_the_agent_prefix(github):
    with pytest.raises(GitHubError):
        github.repo().open_draft_pr("main", "t", "b", {"a": "b"}, "m")


def test_report_store_round_trip(tmp_path):
    store = ReportStore(tmp_path)
    report_id = store.save(report(), "C1", "100.000")
    store.set_pr(report_id, "fix", "https://x/pull/1")
    record = store.load(report_id)
    assert record["report"].fix.files == ["app/checkout.py"]
    assert record["prs"] == {"fix": "https://x/pull/1"}
    with pytest.raises(KeyError):
        store.load("../../etc")
