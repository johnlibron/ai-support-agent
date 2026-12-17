import logging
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
    def __init__(self, investigator=None, link=None):
        self.investigator = investigator
        self.link = link or (lambda path, line=None: path)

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
        client.chat_update(
            channel=channel, ts=placeholder["ts"], text=report_text(report), blocks=report_blocks(report, self.link)
        )
        react(client, event, DONE_REACTION)


def build_app(bot_token: str, handler: MentionHandler | None = None, **app_kwargs) -> App:
    app = App(token=bot_token, **app_kwargs)
    app.event("app_mention")(handler or MentionHandler())
    return app
