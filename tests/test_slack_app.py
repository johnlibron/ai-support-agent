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
