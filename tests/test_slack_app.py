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
