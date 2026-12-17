import json

import httpx
import pytest

from support_agent import connectors
from support_agent.connectors.base import ConnectorError
from support_agent.connectors.logs import GB, build


def loki(stats_bytes=1000, requests=None):
    requests = [] if requests is None else requests

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/index/stats"):
            return httpx.Response(200, json={"bytes": stats_bytes})
        if path.endswith("/query_range"):
            result = [
                {
                    "stream": {"app": "checkout"},
                    "values": [["1700000000000000000", "old"], ["1700000002000000000", "new"]],
                },
                {"stream": {"app": "web"}, "values": [["1700000001000000000", "user ana@x.io failed"]]},
            ]
            return httpx.Response(200, json={"data": {"result": result}})
        if path.endswith("/labels"):
            return httpx.Response(200, json={"data": ["app", "pod"]})
        if path.endswith("/label/app/values"):
            return httpx.Response(200, json={"data": ["checkout", "web"]})
        return httpx.Response(404)

    env = {"LOGS_BACKEND": "loki", "LOKI_URL": "http://loki:3100/", "LOKI_TENANT": "prod", "LOKI_TOKEN": "t0ken-123"}
    return {t.name: t for t in build(env, httpx.MockTransport(handle))}, requests


def test_loki_search_is_newest_first_within_the_window():
    tools, requests = loki()
    result = tools["search_logs"].fn(query='{app="checkout"} |= "discount"', hours=1000)
    assert result["hours"] == 168
    assert [e["line"] for e in result["entries"]] == ["new", "user ana@x.io failed", "old"]
    stats, query = requests
    assert stats.url.params["query"] == '{app="checkout"}'
    assert query.url.params["direction"] == "backward" and query.headers["X-Scope-OrgID"] == "prod"
    assert query.headers["Authorization"] == "Bearer t0ken-123"
    span = int(query.url.params["end"]) - int(query.url.params["start"])
    assert span == pytest.approx(168 * 3600 * 1e9, rel=1e-6)


def test_loki_refuses_huge_or_selectorless_queries():
    tools, _ = loki(stats_bytes=50 * GB)
    with pytest.raises(ConnectorError, match="about 50.0 GB"):
        tools["search_logs"].fn(query='{app=~".+"}')
    with pytest.raises(ConnectorError, match="stream selector"):
        tools["search_logs"].fn(query='|= "error"')


def test_loki_labels_help_build_a_selector():
    tools, _ = loki()
    assert tools["list_log_labels"].fn() == {"labels": ["app", "pod"], "values": {"app": ["checkout", "web"]}}


def test_cloud_logging_adds_the_window_and_the_token():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        entry = {
            "timestamp": "2026-12-17T01:00:00Z",
            "severity": "ERROR",
            "resource": {"labels": {"service_name": "checkout"}},
            "httpRequest": {"status": 500, "requestUrl": "/cart"},
            "textPayload": "boom",
        }
        return httpx.Response(200, json={"entries": [entry]})

    env = {"LOGS_BACKEND": "gcp", "GCP_PROJECT": "my-prod", "LOGS_MAX_ENTRIES": "5"}
    [tool] = build(env, httpx.MockTransport(handle), token=lambda: "ya29.x")
    result = tool.fn(query="severity>=ERROR", limit=50)
    body = json.loads(seen[0].content)
    assert body["resourceNames"] == ["projects/my-prod"] and body["pageSize"] == 5
    assert body["filter"].startswith("(severity>=ERROR) AND timestamp>=")
    assert seen[0].headers["Authorization"] == "Bearer ya29.x"
    assert result["entries"][0]["line"] == "500 /cart boom"


def test_logs_settings_are_checked():
    _, statuses = connectors.load({"LOGS_BACKEND": "splunk"})
    assert "loki or gcp" in next(s for s in statuses if s.name == "logs").error
    _, statuses = connectors.load({"LOGS_BACKEND": "loki"})
    assert "LOKI_URL" in next(s for s in statuses if s.name == "logs").error
    _, statuses = connectors.load({})
    assert next(s for s in statuses if s.name == "logs").missing == ("LOGS_BACKEND",)
