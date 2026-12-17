import logging
import threading
from typing import Any

from slack_bolt import App
from slack_sdk.errors import SlackApiError

from .formatting import report_blocks, report_text
from .text import clean_question

log = logging.getLogger(__name__)

WORKING_REACTION = "eyes"
DONE_REACTION = "white_check_mark"


def thread_of(event: dict[str, Any]) -> str:
    return event.get("thread_ts") or event["ts"]


def react(client, event: dict[str, Any], name: str) -> None:
    try:
        client.reactions_add(channel=event["channel"], timestamp=event["ts"], name=name)
    except SlackApiError as exc:
        if exc.response.get("error") != "already_reacted":
            log.warning("Could not add :%s: (%s)", name, exc.response.get("error"))


EMPTY_REPLY = (
    "Tell me what is going wrong, for example "
    "`@support-agent checkout returns 500 when the cart has a discount code`, and I'll look into it."
)


class MentionHandler:
    def __init__(self, investigator=None, link=None, store=None, tracker=None):
        self.investigator = investigator
        self.link = link or (lambda path, line=None: path)
        self.store = store
        self.tracker = tracker

    def __call__(self, event: dict[str, Any], client, logger=log) -> None:
        question = clean_question(event.get("text", ""))
        channel, thread_ts = event["channel"], thread_of(event)
        if not question:
            client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=EMPTY_REPLY)
            return
        react(client, event, WORKING_REACTION)
        logger.info("Mention in %s: %s", channel, question)
        placeholder = client.chat_postMessage(
            channel=channel, thread_ts=thread_ts, text=f":mag: Looking into: _{question}_"
        )
        if self.investigator is None:
            react(client, event, DONE_REACTION)
            return
        try:
            report = self.investigator.investigate(question)
        except Exception:
            logger.exception("Investigation failed")
            client.chat_update(
                channel=channel,
                ts=placeholder["ts"],
                text=":warning: Something went wrong while investigating. The details are in the agent's log.",
            )
            return
        if self.tracker and report.confidence != "low":
            try:
                self.tracker.track(report)
            except Exception:
                logger.exception("Could not file or update the GitHub issue")
        report_id = self.store.save(report, channel, thread_ts) if self.store else None
        client.chat_update(
            channel=channel,
            ts=placeholder["ts"],
            text=report_text(report),
            blocks=report_blocks(report, self.link, report_id),
        )
        react(client, event, DONE_REACTION)


class PullRequestAction:
    def __init__(self, author, store):
        self.author = author
        self.store = store
        self.running: set[str] = set()
        self.lock = threading.Lock()

    def __call__(self, ack, body: dict[str, Any], client, logger=log) -> None:
        ack()
        report_id, _, kind = body["actions"][0]["value"].partition(":")
        channel = body["channel"]["id"]
        user = body["user"]["id"]
        try:
            record = self.store.load(report_id)
        except (KeyError, FileNotFoundError):
            client.chat_postEphemeral(
                channel=channel, user=user, text="I no longer have that report. Mention me again."
            )
            return
        thread_ts = record["thread_ts"]
        if kind in record["prs"]:
            client.chat_postMessage(
                channel=channel, thread_ts=thread_ts, text=f"The draft {kind} PR is already open: {record['prs'][kind]}"
            )
            return
        key = f"{report_id}:{kind}"
        with self.lock:
            if key in self.running:
                client.chat_postEphemeral(channel=channel, user=user, text=f"I'm already writing the {kind} PR.")
                return
            self.running.add(key)
        try:
            client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=f":writing_hand: <@{user}> asked for a draft {kind} PR. Writing it…",
            )
            pr = self.author.open(record["report"], kind, report_id)
            self.store.set_pr(report_id, kind, pr["url"])
            client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=f":white_check_mark: Draft {kind} PR #{pr['number']}: {pr['url']}\n"
                "It is a draft for a person to review; I never merge.",
            )
        except Exception as exc:
            logger.exception("Opening the %s PR failed", kind)
            client.chat_postMessage(
                channel=channel, thread_ts=thread_ts, text=f":warning: I couldn't open the {kind} PR: {exc}"
            )
        finally:
            with self.lock:
                self.running.discard(key)


def build_app(
    bot_token: str,
    handler: MentionHandler | None = None,
    pr_action: PullRequestAction | None = None,
    **app_kwargs,
) -> App:
    app = App(token=bot_token, **app_kwargs)
    app.event("app_mention")(handler or MentionHandler())
    if pr_action:
        app.action("open_fix_pr")(pr_action)
        app.action("open_workaround_pr")(pr_action)
    return app
