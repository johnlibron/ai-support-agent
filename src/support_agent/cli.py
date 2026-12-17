import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .config import ConfigError, GitHubSettings, SlackSettings, load_env


def repo_and_toolbox():
    from . import connectors
    from .github import GitHubRepo
    from .tools import Toolbox

    gh = GitHubSettings.from_env()
    repo = GitHubRepo(gh.repo, gh.token)
    extra, _ = connectors.load()
    return repo, Toolbox(repo, extra)


def connectors_status(_: argparse.Namespace) -> int:
    from . import connectors

    for status in connectors.load()[1]:
        state = "on " if status.enabled else "off"
        why = (
            f"  (set {', '.join(status.missing)})" if status.missing else f"  ({status.error})" if status.error else ""
        )
        print(f"{state}  {status.name:12} {status.summary}{why}")
    return 0


def toolbox():
    return repo_and_toolbox()[1]


def investigator():
    from .investigator import Investigator
    from .llm import provider_from_env
    from .session import Budget

    repo, box = repo_and_toolbox()
    provider = provider_from_env()
    return repo, box, provider, Investigator(provider, box, str(repo.repo), budget=Budget.from_env())


def cache_dir() -> Path:
    return Path(os.getenv("AGENT_CACHE_DIR", Path.home() / ".cache" / "ai-support-agent"))


def slack_handlers(repo, box, provider, agent, store_root: Path):
    from .issues import FaultTracker
    from .pull_requests import PullRequestAuthor
    from .slack_app import MentionHandler, PullRequestAction
    from .store import ReportStore

    store = ReportStore(store_root)
    author = PullRequestAuthor(provider, box, repo)
    tracker = FaultTracker(repo) if track_issues() else None
    return MentionHandler(agent, repo.blob_url, store, tracker), PullRequestAction(author, store)


def track_issues() -> bool:
    return os.getenv("AGENT_TRACK_ISSUES", "true").strip().lower() not in ("0", "false", "no")


def reviser(repo, box, provider):
    from .reviser import Reviser, RevisionStore

    return Reviser(provider, box, repo, RevisionStore(cache_dir() / "revisions"))


def revise_enabled() -> bool:
    return os.getenv("AGENT_REVISE", "true").strip().lower() not in ("0", "false", "no")


def revise_interval() -> float:
    return float(os.getenv("AGENT_REVISE_INTERVAL", "120") or 120)


def start_reviser(repo, box, provider) -> None:
    import threading

    thread = threading.Thread(
        target=reviser(repo, box, provider).run_forever,
        args=(revise_interval(), threading.Event()),
        name="reviser",
        daemon=True,
    )
    thread.start()


def revise(args: argparse.Namespace) -> int:
    import threading

    repo, box, provider, _ = investigator()
    agent = reviser(repo, box, provider)
    if args.once:
        print(f"Revised {agent.poll_once()} pull request(s)")
        return 0
    agent.run_forever(revise_interval(), threading.Event())
    return 0


def run(_: argparse.Namespace) -> int:
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from .slack_app import build_app

    slack = SlackSettings.from_env()
    repo, box, provider, agent = investigator()
    if revise_enabled():
        start_reviser(repo, box, provider)
    handler, pr_action = slack_handlers(repo, box, provider, agent, cache_dir() / "reports")
    app = build_app(slack.bot_token, handler, pr_action)
    SocketModeHandler(app, slack.app_token).start()
    return 0


def tool(args: argparse.Namespace) -> int:
    box = toolbox()
    if not args.name:
        for spec in box.specs():
            print(f"{spec['function']['name']:16} {spec['function']['description']}")
        return 0
    kwargs = {}
    for pair in args.args:
        key, _, value = pair.partition("=")
        kwargs[key] = int(value) if value.isdigit() else value
    print(json.dumps(json.loads(box.call(args.name, kwargs)), indent=2))
    return 0


def ask(args: argparse.Namespace) -> int:
    agent = investigator()[3]
    report = agent.investigate(" ".join(args.question))
    print(json.dumps(report.to_dict(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    level = load_env()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="support-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="Connect to Slack over Socket Mode and answer mentions").set_defaults(func=run)
    tool_cmd = commands.add_parser("tool", help="Call one investigation tool by hand, e.g. tool read_file path=app.py")
    tool_cmd.add_argument("name", nargs="?", help="Tool name; leave out to list the tools")
    tool_cmd.add_argument("args", nargs="*", help="key=value arguments")
    tool_cmd.set_defaults(func=tool)
    ask_cmd = commands.add_parser("ask", help="Investigate a problem from the terminal, without Slack")
    ask_cmd.add_argument("question", nargs="+")
    ask_cmd.set_defaults(func=ask)
    commands.add_parser(
        "connectors", help="Show which production connectors are on and what each one still needs"
    ).set_defaults(func=connectors_status)
    revise_cmd = commands.add_parser("revise", help="Answer review comments on the agent's own draft PRs")
    revise_cmd.add_argument("--once", action="store_true", help="Check once and exit instead of polling")
    revise_cmd.set_defaults(func=revise)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
