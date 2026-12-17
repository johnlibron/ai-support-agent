from support_agent.cli import slack_handlers
from support_agent.slack_app import build_app


class Repo:
    def blob_url(self, path, line=None):
        return path


def test_slack_handlers_wire_the_store_and_pr_buttons(tmp_path):
    handler, pr_action = slack_handlers(Repo(), object(), object(), object(), tmp_path / "reports")
    assert handler.store is pr_action.store
    assert (tmp_path / "reports").is_dir()
    assert build_app("xoxb-test", handler, pr_action, token_verification_enabled=False) is not None
