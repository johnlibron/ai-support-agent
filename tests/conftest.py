from dataclasses import dataclass, field
from typing import Any

import pytest


@dataclass
class FakeSlackClient:
    posts: list[dict[str, Any]] = field(default_factory=list)
    updates: list[dict[str, Any]] = field(default_factory=list)
    reactions: list[str] = field(default_factory=list)
    ephemerals: list[dict[str, Any]] = field(default_factory=list)

    def chat_postMessage(self, **kwargs):
        self.posts.append(kwargs)
        return {"ok": True, "ts": f"9{len(self.posts)}.000"}

    def chat_update(self, **kwargs):
        self.updates.append(kwargs)
        return {"ok": True}

    def chat_postEphemeral(self, **kwargs):
        self.ephemerals.append(kwargs)
        return {"ok": True}

    def reactions_add(self, **kwargs):
        self.reactions.append(kwargs["name"])
        return {"ok": True}


@pytest.fixture
def slack():
    return FakeSlackClient()


@pytest.fixture
def mention():
    def make(text: str, thread_ts: str | None = None) -> dict[str, Any]:
        event = {"type": "app_mention", "channel": "C1", "ts": "100.000", "user": "U9", "text": text}
        if thread_ts:
            event["thread_ts"] = thread_ts
        return event

    return make
