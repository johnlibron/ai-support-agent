import argparse
import logging
import sys

from .config import ConfigError, Settings


def run(_: argparse.Namespace) -> int:
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from .slack_app import build_app

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = build_app(settings.slack_bot_token)
    SocketModeHandler(app, settings.slack_app_token).start()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="support-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="Connect to Slack over Socket Mode and answer mentions").set_defaults(func=run)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
