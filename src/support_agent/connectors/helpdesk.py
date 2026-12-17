from collections.abc import Mapping
from typing import Any

import httpx

from ..tools import INTEGER, STRING, Tool, params
from .base import ConnectorError, setting

SUMMARY = "Helpdesk tickets: Zendesk or Freshdesk"
REQUIRED = ("HELPDESK",)
MAX_COMMENTS = 20
MAX_TEXT = 1500
FRESHDESK_STATUS = {2: "open", 3: "pending", 4: "resolved", 5: "closed"}


def get(http: httpx.Client, url: str, **params) -> Any:
    response = http.get(url, params=params or None)
    if response.status_code >= 400:
        raise ConnectorError(f"Helpdesk {url}: {response.status_code} {response.text[:300]}")
    return response.json()


class Zendesk:
    def __init__(self, env: Mapping[str, str], transport=None):
        sub, email, token = (setting(env, k) for k in ("ZENDESK_SUBDOMAIN", "ZENDESK_EMAIL", "ZENDESK_API_TOKEN"))
        if not (sub and email and token):
            raise ConnectorError("set ZENDESK_SUBDOMAIN, ZENDESK_EMAIL and ZENDESK_API_TOKEN")
        self.http = httpx.Client(
            base_url=f"https://{sub}.zendesk.com/api/v2",
            auth=(f"{email}/token", token),
            transport=transport,
            timeout=30,
        )

    def ticket(self, ticket_id: int) -> dict[str, Any]:
        t = get(self.http, f"/tickets/{int(ticket_id)}.json")["ticket"]
        comments = get(self.http, f"/tickets/{int(ticket_id)}/comments.json")["comments"][-MAX_COMMENTS:]
        return {
            "id": t["id"],
            "subject": t.get("subject"),
            "status": t.get("status"),
            "priority": t.get("priority"),
            "tags": t.get("tags", []),
            "created_at": t.get("created_at"),
            "comments": [
                {
                    "at": c.get("created_at"),
                    "public": c.get("public"),
                    "text": (c.get("plain_body") or c.get("body") or "")[:MAX_TEXT],
                }
                for c in comments
            ],
        }

    def search(self, query: str) -> list[dict[str, Any]]:
        results = get(self.http, "/search.json", query=f"type:ticket {query}", per_page=10)["results"]
        return [
            {"id": r["id"], "subject": r.get("subject"), "status": r.get("status"), "updated_at": r.get("updated_at")}
            for r in results
        ]


class Freshdesk:
    def __init__(self, env: Mapping[str, str], transport=None):
        domain, key = setting(env, "FRESHDESK_DOMAIN"), setting(env, "FRESHDESK_API_KEY")
        if not (domain and key):
            raise ConnectorError("set FRESHDESK_DOMAIN and FRESHDESK_API_KEY")
        self.http = httpx.Client(
            base_url=f"https://{domain}.freshdesk.com/api/v2", auth=(key, "X"), transport=transport, timeout=30
        )

    def ticket(self, ticket_id: int) -> dict[str, Any]:
        t = get(self.http, f"/tickets/{int(ticket_id)}", include="conversations")
        return {
            "id": t["id"],
            "subject": t.get("subject"),
            "status": FRESHDESK_STATUS.get(t.get("status"), t.get("status")),
            "priority": t.get("priority"),
            "tags": t.get("tags", []),
            "created_at": t.get("created_at"),
            "description": (t.get("description_text") or "")[:MAX_TEXT],
            "comments": [
                {
                    "at": c.get("created_at"),
                    "public": not c.get("private"),
                    "text": (c.get("body_text") or "")[:MAX_TEXT],
                }
                for c in t.get("conversations", [])[-MAX_COMMENTS:]
            ],
        }

    def search(self, query: str) -> list[dict[str, Any]]:
        results = get(self.http, "/search/tickets", query=f'"{query}"')["results"][:10]
        return [
            {
                "id": r["id"],
                "subject": r.get("subject"),
                "status": FRESHDESK_STATUS.get(r.get("status"), r.get("status")),
            }
            for r in results
        ]


def build(env: Mapping[str, str], transport: httpx.BaseTransport | None = None) -> list[Tool]:
    kind = setting(env, "HELPDESK").lower()
    if kind == "zendesk":
        desk, how = Zendesk(env, transport), "Zendesk search syntax, e.g. checkout 500 status<solved"
    elif kind == "freshdesk":
        desk, how = Freshdesk(env, transport), "a Freshdesk filter, e.g. status:2 AND tag:'checkout'"
    else:
        raise ConnectorError("HELPDESK must be zendesk or freshdesk")
    return [
        Tool(
            "helpdesk_get_ticket",
            "A helpdesk ticket with its latest comments: what the customer reported, in their words.",
            params(("ticket_id",), ticket_id=INTEGER),
            desk.ticket,
            data=True,
        ),
        Tool(
            "helpdesk_search",
            f"Search helpdesk tickets for other customers with the same problem. query is {how}.",
            params(("query",), query=STRING),
            desk.search,
            data=True,
        ),
    ]
