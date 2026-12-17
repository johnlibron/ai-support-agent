import re

MENTION_PATTERN = re.compile(r"<@[A-Z0-9]+>")


def clean_question(text: str) -> str:
    return " ".join(MENTION_PATTERN.sub(" ", text or "").split())
