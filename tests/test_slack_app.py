from support_agent.slack_app import MentionHandler, build_app


def test_empty_mention_asks_for_a_problem(slack, mention):
    MentionHandler()(mention("<@UBOT>"), slack)
    assert "what is going wrong" in slack.posts[0]["text"]
    assert slack.reactions == []


def test_replies_in_the_existing_thread(slack, mention):
    MentionHandler()(mention("<@UBOT> checkout returns 500", thread_ts="50.000"), slack)
    post = slack.posts[0]
    assert post["thread_ts"] == "50.000"
    assert "checkout returns 500" in post["text"]
    assert slack.reactions == ["eyes", "white_check_mark"]


def test_top_level_mention_starts_a_thread(slack, mention):
    MentionHandler()(mention("<@UBOT> login is slow"), slack)
    assert slack.posts[0]["thread_ts"] == "100.000"


def test_app_builds_without_calling_slack():
    assert build_app("xoxb-test", token_verification_enabled=False) is not None


class StubInvestigator:
    def __init__(self, report=None, error=None):
        self.report, self.error = report, error

    def investigate(self, question):
        if self.error:
            raise self.error
        return self.report


def test_report_replaces_the_placeholder(slack, mention):
    from support_agent.report import Evidence, Plan, Report

    report = Report(
        "q", "Discount is null.", "No None check.", "high", [Evidence("app/checkout.py", 3, "here")], Plan("Guard it")
    )
    handler = MentionHandler(StubInvestigator(report), lambda p, line=None: f"https://gh/{p}#L{line}")
    handler(mention("<@UBOT> checkout 500"), slack)
    update = slack.updates[0]
    assert update["ts"] == "91.000"
    rendered = str(update["blocks"])
    assert "High confidence" in rendered and "<https://gh/app/checkout.py#L3|`app/checkout.py:3`>" in rendered
    assert slack.reactions == ["eyes", "white_check_mark"]


def test_failure_is_reported_in_the_thread(slack, mention):
    MentionHandler(StubInvestigator(error=RuntimeError("boom")))(mention("<@UBOT> x"), slack)
    assert "went wrong" in slack.updates[0]["text"]
    assert slack.reactions == ["eyes"]


class StubAuthor:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def open(self, report, kind, report_id):
        self.calls.append((kind, report_id))
        if self.error:
            raise self.error
        return {"number": 12, "url": "https://github.com/acme/shop/pull/12"}


def click(value):
    return {"actions": [{"value": value}], "channel": {"id": "C1"}, "user": {"id": "U9"}}


def saved_report(tmp_path):
    from support_agent.report import Plan, Report
    from support_agent.store import ReportStore

    store = ReportStore(tmp_path)
    report = Report("q", "s", "r", "medium", fix=Plan("guard"), workaround=Plan("flag"))
    return store, store.save(report, "C1", "100.000"), report


def test_report_has_pr_buttons_when_stored(slack, mention, tmp_path):
    store, _, report = saved_report(tmp_path)
    MentionHandler(StubInvestigator(report), store=store)(mention("<@UBOT> q"), slack)
    actions = next(b for b in slack.updates[0]["blocks"] if b["type"] == "actions")
    assert [e["action_id"] for e in actions["elements"]] == ["open_fix_pr", "open_workaround_pr"]


def test_click_opens_a_pr_once(slack, tmp_path):
    from support_agent.slack_app import PullRequestAction

    store, report_id, _ = saved_report(tmp_path)
    author = StubAuthor()
    action = PullRequestAction(author, store)
    acks = []
    action(lambda: acks.append(1), click(f"{report_id}:fix"), slack)
    action(lambda: acks.append(1), click(f"{report_id}:fix"), slack)
    assert acks == [1, 1] and author.calls == [("fix", report_id)]
    assert "pull/12" in slack.posts[1]["text"] and slack.posts[1]["thread_ts"] == "100.000"
    assert "already open" in slack.posts[2]["text"]


def test_click_failure_is_posted(slack, tmp_path):
    from support_agent.slack_app import PullRequestAction

    store, report_id, _ = saved_report(tmp_path)
    PullRequestAction(StubAuthor(RuntimeError("no write access")), store)(
        lambda: None, click(f"{report_id}:workaround"), slack
    )
    assert "no write access" in slack.posts[-1]["text"]


def test_click_on_unknown_report(slack, tmp_path):
    from support_agent.slack_app import PullRequestAction
    from support_agent.store import ReportStore

    PullRequestAction(StubAuthor(), ReportStore(tmp_path))(lambda: None, click("deadbeef:fix"), slack)
    assert "no longer have" in slack.ephemerals[0]["text"]
