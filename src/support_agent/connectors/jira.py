from collections.abc import Mapping
from typing import Any

import httpx

from ..tools import STRING, Tool, params
from .base import ConnectorError, setting

SUMMARY = "Jira issues (Jira Cloud REST API)"
REQUIRED = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")
FIELDS = "summary,status,priority,labels,components,created,updated,description,comment,issuetype"
MAX_TEXT = 3000


def adf_text(node: Any) -> str:
    """Flatten Atlassian Document Format to plain text."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") in ("mention", "emoji"):
        return node.get("attrs", {}).get("text", "")
    inner = "".join(adf_text(child) for child in node.get("content", []))
    block = node.get("type") in ("paragraph", "heading", "listItem", "codeBlock", "blockquote", "tableRow")
    return inner + "\n" if block else inner


class Jira:
    def __init__(self, env: Mapping[str, str], transport=None):
        base = setting(env, "JIRA_BASE_URL").rstrip("/")
        if not base.startswith("https://"):
            raise ConnectorError("JIRA_BASE_URL must be https://your-site.atlassian.net")
        self.http = httpx.Client(
            base_url=f"{base}/rest/api/3",
            auth=(setting(env, "JIRA_EMAIL"), setting(env, "JIRA_API_TOKEN")),
            headers={"Accept": "application/json"},
            transport=transport,
            timeout=30,
        )

    def call(self, method: str, url: str, **kwargs) -> Any:
        response = self.http.request(method, url, **kwargs)
        if response.status_code >= 400:
            raise ConnectorError(f"Jira {url}: {response.status_code} {response.text[:300]}")
        return response.json()

    def issue(self, key: str) -> dict[str, Any]:
        data = self.call("GET", f"/issue/{key.strip().upper()}", params={"fields": FIELDS})
        f = data["fields"]
        comments = (f.get("comment") or {}).get("comments", [])[-15:]
        return {
            "key": data["key"],
            "type": (f.get("issuetype") or {}).get("name"),
            "summary": f.get("summary"),
            "status": (f.get("status") or {}).get("name"),
            "priority": (f.get("priority") or {}).get("name"),
            "labels": f.get("labels", []),
            "components": [c.get("name") for c in f.get("components", [])],
            "created": f.get("created"),
            "updated": f.get("updated"),
            "description": adf_text(f.get("description")).strip()[:MAX_TEXT],
            "comments": [
                {"at": c.get("created"), "author": (c.get("author") or {}).get("displayName"),
                 "text": adf_text(c.get("body")).strip()[:1500]}
                for c in comments
            ],
        }  # fmt: skip

    def search(self, jql: str) -> list[dict[str, Any]]:
        body = {"jql": jql, "maxResults": 10, "fields": ["summary", "status", "updated"]}
        data = self.call("POST", "/search/jql", json=body)
        return [
            {
                "key": i["key"],
                "summary": i["fields"].get("summary"),
                "status": (i["fields"].get("status") or {}).get("name"),
                "updated": i["fields"].get("updated"),
            }
            for i in data.get("issues", [])
        ]


def build(env: Mapping[str, str], transport: httpx.BaseTransport | None = None) -> list[Tool]:
    jira = Jira(env, transport)
    return [
        Tool("jira_get_issue", "A Jira issue with its description and latest comments, by key (e.g. OPS-123).",
             params(("key",), key=STRING), jira.issue, data=True),
        Tool("jira_search",
             'Search Jira with JQL, e.g. text ~ "checkout 500" AND created >= -30d ORDER BY updated DESC.',
             params(("jql",), jql=STRING), jira.search, data=True),
    ]  # fmt: skip
