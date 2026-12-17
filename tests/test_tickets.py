import json

import httpx
import pytest

from support_agent import connectors
from support_agent.connectors import helpdesk, jira
from support_agent.connectors.base import ConnectorError
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub


def transport(routes, seen):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for key, payload in routes.items():
            if request.url.path.endswith(key):
                return httpx.Response(200, json=payload)
        return httpx.Response(404, text="nope")

    return httpx.MockTransport(handle)


ZENDESK_ENV = {"HELPDESK": "zendesk", "ZENDESK_SUBDOMAIN": "acme", "ZENDESK_EMAIL": "me@acme.io",
               "ZENDESK_API_TOKEN": "zd-token"}  # fmt: skip


def test_zendesk_ticket_with_comments_and_search():
    seen = []
    routes = {
        "/tickets/42.json": {"ticket": {"id": 42, "subject": "Checkout 500", "status": "open", "tags": ["vip"]}},
        "/tickets/42/comments.json": {
            "comments": [{"created_at": "t", "public": True, "plain_body": "It fails, call +61 412 345 678"}]
        },
        "/search.json": {"results": [{"id": 43, "subject": "Same here", "status": "new"}]},
    }
    tools = {t.name: t for t in helpdesk.build(ZENDESK_ENV, transport(routes, seen))}
    ticket = tools["helpdesk_get_ticket"].fn(ticket_id=42)
    assert ticket["subject"] == "Checkout 500" and ticket["comments"][0]["public"]
    assert tools["helpdesk_search"].fn(query="checkout 500")[0]["id"] == 43
    assert seen[0].url.host == "acme.zendesk.com"
    assert seen[0].headers["Authorization"].startswith("Basic ")
    assert seen[-1].url.params["query"] == "type:ticket checkout 500"
    box = Toolbox(FakeGitHub().repo(), list(tools.values()))
    assert "[phone]" in json.loads(box.call("helpdesk_get_ticket", {"ticket_id": 42}))["comments"][0]["text"]


def test_freshdesk_ticket_maps_status_and_private_notes():
    seen = []
    routes = {
        "/tickets/7": {
            "id": 7, "subject": "Refund stuck", "status": 3, "description_text": "help",
            "conversations": [{"body_text": "internal", "private": True}],
        }
    }  # fmt: skip
    env = {"HELPDESK": "freshdesk", "FRESHDESK_DOMAIN": "acme", "FRESHDESK_API_KEY": "fd-key"}
    [get_ticket, _] = helpdesk.build(env, transport(routes, seen))
    ticket = get_ticket.fn(ticket_id=7)
    assert ticket["status"] == "pending" and ticket["comments"] == [{"at": None, "public": False, "text": "internal"}]
    assert seen[0].url.params["include"] == "conversations"


def test_helpdesk_settings_are_checked():
    with pytest.raises(ConnectorError, match="zendesk or freshdesk"):
        helpdesk.build({"HELPDESK": "other"})
    with pytest.raises(ConnectorError, match="ZENDESK_SUBDOMAIN"):
        helpdesk.build({"HELPDESK": "zendesk"})


def adf(*paragraphs):
    return {
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": p}]} for p in paragraphs],
    }


JIRA_ENV = {"JIRA_BASE_URL": "https://acme.atlassian.net/", "JIRA_EMAIL": "me@acme.io", "JIRA_API_TOKEN": "j"}


def test_jira_issue_flattens_documents_and_search_uses_jql():
    seen = []
    routes = {
        "/rest/api/3/issue/OPS-9": {
            "key": "OPS-9",
            "fields": {
                "summary": "Checkout 500",
                "status": {"name": "In Progress"},
                "description": adf("Since Monday.", "Only with discounts."),
                "comment": {"comments": [{"created": "t", "author": {"displayName": "Ana"}, "body": adf("Me too")}]},
            },
        },
        "/rest/api/3/search/jql": {
            "issues": [{"key": "OPS-1", "fields": {"summary": "Old", "status": {"name": "Done"}}}]
        },
    }
    tools = {t.name: t for t in jira.build(JIRA_ENV, transport(routes, seen))}
    issue = tools["jira_get_issue"].fn(key="ops-9")
    assert issue["description"] == "Since Monday.\nOnly with discounts."
    assert issue["comments"] == [{"at": "t", "author": "Ana", "text": "Me too"}]
    assert tools["jira_search"].fn(jql='text ~ "checkout"') == [
        {"key": "OPS-1", "summary": "Old", "status": "Done", "updated": None}
    ]
    assert json.loads(seen[-1].content)["jql"] == 'text ~ "checkout"'


def test_jira_needs_https_and_all_three_settings():
    with pytest.raises(ConnectorError, match="https"):
        jira.build({**JIRA_ENV, "JIRA_BASE_URL": "acme.atlassian.net"})
    _, statuses = connectors.load({"JIRA_BASE_URL": "https://x.atlassian.net"})
    assert next(s for s in statuses if s.name == "jira").missing == ("JIRA_EMAIL", "JIRA_API_TOKEN")
