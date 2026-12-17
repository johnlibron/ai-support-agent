import httpx

from support_agent.issues import FaultTracker, fingerprint, headline, marker
from support_agent.pull_requests import Change, pr_body
from support_agent.report import Evidence, Report
from support_agent.slack_app import MentionHandler

from .fake_github import REPO, FakeGitHub


def report(**extra):
    return Report(
        "checkout 500",
        "Checkout fails without a discount.",
        "total() reads discount.amount when discount is None.",
        "high",
        [Evidence("app/checkout.py", 3, "here")],
        **extra,
    )


def test_fingerprint_uses_the_fault_location_then_the_headline():
    located = fingerprint(REPO, report(fault_path="app/checkout.py", fault_symbol="Total"))
    assert located == fingerprint(REPO, report(fault_path="app/checkout.py", fault_symbol="total"))
    assert located != fingerprint(REPO, report(fault_path="app/checkout.py", fault_symbol="subtotal"))
    a = report()
    b = report()
    b.root_cause = "Total() reads `discount.amount` when discount is None, since v2. More text."
    assert fingerprint(REPO, a) == fingerprint(REPO, b) and len(fingerprint(REPO, a)) == 16
    assert headline("Order 123 fails. Then more") == "order fails"


def tracker_with(issues):
    github = FakeGitHub()
    github.routes[("GET", f"/repos/{REPO}/issues")] = lambda _: httpx.Response(200, json=issues)
    created = {"number": 30, "html_url": "https://github.com/acme/shop/issues/30"}
    github.routes[("POST", f"/repos/{REPO}/issues")] = lambda _: httpx.Response(201, json=created)
    for path in ("/issues/7/comments", "/issues/7/labels"):
        github.routes[("POST", f"/repos/{REPO}{path}")] = lambda _: httpx.Response(201, json={})
    github.routes[("PATCH", f"/repos/{REPO}/issues/7")] = lambda _: httpx.Response(200, json={})
    return github, FaultTracker(github.repo())


def writes(github):
    return [(m, p.removeprefix(f"/repos/{REPO}"), b) for m, p, b in github.calls if m != "GET"]


def test_new_fault_opens_one_labelled_issue():
    github, tracker = tracker_with([])
    r = tracker.track(report(fault_path="app/checkout.py", fault_symbol="total"))
    assert (r.issue, r.issue_status) == (30, "new")
    [(method, path, body)] = writes(github)
    assert (method, path) == ("POST", "/issues") and body["labels"] == ["support-agent"]
    assert marker(fingerprint(REPO, r)) in body["body"] and "`app/checkout.py` in `total`" in body["body"]


def existing(state):
    r = report()
    return {"number": 7, "state": state, "html_url": "u7", "body": "x " + marker(fingerprint(REPO, r))}


def test_repeat_is_a_comment_on_the_open_issue():
    github, tracker = tracker_with([{"number": 5, "pull_request": {}, "body": ""}, existing("open")])
    r = tracker.track(report())
    assert (r.issue, r.issue_status) == (7, "recurring")
    assert [(m, p) for m, p, _ in writes(github)] == [("POST", "/issues/7/labels"), ("POST", "/issues/7/comments")]


def test_repeat_after_close_reopens():
    github, tracker = tracker_with([existing("closed")])
    assert tracker.track(report()).issue_status == "reopened"
    calls = writes(github)
    assert calls[0] == ("PATCH", "/issues/7", {"state": "open"})
    assert calls[1][2] == {"labels": ["recurred"]}


def test_pr_body_links_the_issue():
    r = report(issue=7)
    change = Change("t", "b", {})
    assert "Fixes #7" in pr_body(change, r, "fix", lambda p, n=None: p)
    assert "Refs #7" in pr_body(change, r, "workaround", lambda p, n=None: p)


class Agent:
    def __init__(self, confidence):
        self.confidence = confidence

    def investigate(self, question):
        return report() if self.confidence == "high" else Report(question, "s", "r", "low")


class Tracker:
    def __init__(self, error=None):
        self.tracked, self.error = [], error

    def track(self, r):
        if self.error:
            raise self.error
        self.tracked.append(r)
        r.issue, r.issue_url, r.issue_status = 7, "u7", "recurring"
        return r


def test_slack_reply_names_the_issue_and_skips_low_confidence(slack, mention):
    tracker = Tracker()
    MentionHandler(Agent("high"), tracker=tracker)(mention("<@U1> checkout 500"), slack)
    assert "Seen before: <u7|#7>" in str(slack.updates[0]["blocks"])
    MentionHandler(Agent("low"), tracker=tracker)(mention("<@U1> vague"), slack)
    assert len(tracker.tracked) == 1


def test_issue_errors_do_not_lose_the_report(slack, mention):
    MentionHandler(Agent("high"), tracker=Tracker(RuntimeError("403")))(mention("<@U1> checkout 500"), slack)
    assert "Checkout fails" in slack.updates[0]["text"]
