import json

import pytest

from support_agent.pull_requests import ChangeError, build_change, shape_problems
from support_agent.redaction import MARK, has_secret, redact
from support_agent.session import Session
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub

GITHUB_TOKEN = "ghp_" + "a1B2" * 9
SLACK_TOKEN = "xoxb-" + "1234567890-abcdefghij"


@pytest.mark.parametrize(
    "secret",
    [
        GITHUB_TOKEN,
        SLACK_TOKEN,
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "sk-ant-" + "x" * 30,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlLXZhbHVl",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_token_patterns_are_masked(secret):
    assert redact(f"value: {secret} end") == f"value: {MARK} end"


def test_passwords_in_urls_and_bearer_headers():
    assert redact("postgres://app:hunter22@db:5432/x") == f"postgres://app:{MARK}@db:5432/x"
    assert redact("Authorization: Bearer abcdefghijklmnop1234") == f"Authorization: Bearer {MARK}"


def test_env_secret_values_are_masked(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "plain-looking-value")
    monkeypatch.setenv("LOG_LEVEL", "INFO-INFO-INFO")
    assert redact("key plain-looking-value level INFO-INFO-INFO") == f"key {MARK} level INFO-INFO-INFO"


def test_source_code_keeps_assignments_but_data_loses_them():
    code = 'token = request.headers.get("x")'
    assert redact(code) == code
    line = "user=ana@example.com password=s3cretpass phone +61 412 345 678"
    assert redact(line, data=True) == f"user=[email] password={MARK} phone [phone]"


def test_session_hides_secrets_from_the_model(monkeypatch):
    repo = FakeGitHub().repo()
    monkeypatch.setattr(repo, "read_file", lambda path, **_: {"path": path, "content": f"KEY = '{GITHUB_TOKEN}'"})
    result = Session(Toolbox(repo), "q").call("read_file", {"path": "app/checkout.py"})
    assert GITHUB_TOKEN not in result and MARK in result


def test_edits_carrying_secrets_or_redacted_text_are_refused():
    repo = FakeGitHub().repo()
    for content in (f"TOKEN = '{GITHUB_TOKEN}'", f"TOKEN = '{MARK}'"):
        text = json.dumps({"edits": [{"path": "app/new.py", "create": content}]})
        with pytest.raises(ChangeError, match="secret"):
            build_change(repo, text)
    assert has_secret(SLACK_TOKEN) and not has_secret("plain text")


def test_fix_needs_code_and_a_test(monkeypatch):
    code = {"app/x.py": "new"}
    test = {"tests/test_x.py": "assert x"}
    assert shape_problems("fix", {"app/x.py": "old"}, code) == ["a fix must add or update a test that fails without it"]
    assert shape_problems("fix", {}, test) == ["a fix must change application code, not only tests"]
    assert shape_problems("fix", {"app/x.py": "old"}, {**code, **test}) == []
    monkeypatch.setenv("AGENT_FIX_REQUIRES_TEST", "false")
    assert shape_problems("fix", {"app/x.py": "old"}, code) == []


@pytest.mark.parametrize(
    ("before", "after", "problem"),
    [
        ("assert a\nassert b\n", "assert a\n", "loses assertions"),
        ("def test_a():\n    assert a\n", "@pytest.mark.skip\ndef test_a():\n    assert a\n", "skips tests"),
        ("it('a', () => expect(a))", "it.skip('a', () => expect(a))", "skips tests"),
    ],
)
def test_tests_may_not_be_weakened(before, after, problem):
    problems = shape_problems(
        "fix", {"src/a.js": "x", "spec/a.spec.js": before}, {"src/a.js": "y", "spec/a.spec.js": after}
    )
    assert any(problem in p for p in problems)


def test_workaround_rules():
    assert shape_problems("workaround", {"tests/test_a.py": "assert a"}, {"tests/test_a.py": "assert a\nassert b"}) == [
        "a workaround must not change the existing test tests/test_a.py"
    ]
    assert shape_problems("workaround", {}, {"scripts/fix_orders.py": "update()"}) == [
        "the script scripts/fix_orders.py must be a dry run unless run with --apply"
    ]
    assert shape_problems("workaround", {}, {"scripts/fix_orders.py": "if '--apply' in sys.argv: update()"}) == []
    assert shape_problems("workaround", {"app/flags.py": "ON"}, {"app/flags.py": "OFF"}) == []
