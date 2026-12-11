from support_agent.text import clean_question


def test_strips_mentions_and_extra_space():
    assert clean_question("<@U123ABC>   checkout   returns 500 <@U9>") == "checkout returns 500"


def test_empty_text():
    assert clean_question("") == ""
    assert clean_question("<@U1>") == ""
