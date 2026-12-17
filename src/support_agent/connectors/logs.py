import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from ..tools import INTEGER, STRING, Tool, params
from .base import ConnectorError, number, setting

SUMMARY = "Log search: Grafana Loki or Google Cloud Logging"
REQUIRED = ("LOGS_BACKEND",)
MAX_LINE = 1000
SELECTOR = re.compile(r"^\s*(\{[^}]*\})")
GB = 1024**3


def window(hours: int | None, default: int, most: int) -> tuple[datetime, datetime, int]:
    hours = max(1, min(int(hours or default), most))
    end = datetime.now(UTC)
    return end - timedelta(hours=hours), end, hours


def checked(response: httpx.Response, what: str) -> Any:
    if response.status_code >= 400:
        raise ConnectorError(f"{what}: {response.status_code} {response.text[:300]}")
    return response.json()


class Loki:
    def __init__(self, env: Mapping[str, str], transport: httpx.BaseTransport | None = None):
        url = setting(env, "LOKI_URL")
        if not url:
            raise ConnectorError("set LOKI_URL for the loki backend")
        headers = {"User-Agent": "ai-support-agent"}
        if setting(env, "LOKI_TENANT"):
            headers["X-Scope-OrgID"] = setting(env, "LOKI_TENANT")
        auth = None
        if setting(env, "LOKI_USER"):
            auth = (setting(env, "LOKI_USER"), setting(env, "LOKI_TOKEN"))
        elif setting(env, "LOKI_TOKEN"):
            headers["Authorization"] = f"Bearer {setting(env, 'LOKI_TOKEN')}"
        self.http = httpx.Client(base_url=url.rstrip("/"), headers=headers, auth=auth, transport=transport, timeout=30)
        self.max_bytes = number(env, "LOKI_MAX_GB", 10) * GB

    def labels(self) -> dict[str, Any]:
        names = checked(self.http.get("/loki/api/v1/labels"), "Loki labels").get("data", [])
        values = {}
        for name in [n for n in names if n in ("app", "service_name", "service", "job", "namespace", "container")]:
            values[name] = checked(self.http.get(f"/loki/api/v1/label/{name}/values"), "Loki values").get("data", [])
        return {"labels": names, "values": values}

    def size_check(self, query: str, start: datetime, end: datetime) -> None:
        match = SELECTOR.match(query)
        if not match:
            raise ConnectorError('A Loki query starts with a stream selector, e.g. {app="checkout"} |= "error"')
        ns = {"start": int(start.timestamp() * 1e9), "end": int(end.timestamp() * 1e9)}
        response = self.http.get("/loki/api/v1/index/stats", params={"query": match.group(1), **ns})
        if response.status_code >= 400:
            return
        size = response.json().get("bytes", 0)
        if size > self.max_bytes:
            raise ConnectorError(
                f"That query would read about {size / GB:.1f} GB (limit {self.max_bytes / GB:.0f} GB). "
                "Narrow the stream selector or the time window."
            )

    def search(self, query: str, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
        self.size_check(query, start, end)
        data = checked(
            self.http.get(
                "/loki/api/v1/query_range",
                params={
                    "query": query,
                    "start": int(start.timestamp() * 1e9),
                    "end": int(end.timestamp() * 1e9),
                    "limit": limit,
                    "direction": "backward",
                },
            ),
            "Loki query",
        )
        entries = [
            (int(ts), stream.get("stream", {}), line)
            for stream in data.get("data", {}).get("result", [])
            for ts, line in stream.get("values", [])
        ]
        entries.sort(key=lambda e: e[0], reverse=True)
        return [
            {"time": datetime.fromtimestamp(ts / 1e9, UTC).isoformat(), "labels": labels, "line": line[:MAX_LINE]}
            for ts, labels, line in entries[:limit]
        ]


class CloudLogging:
    URL = "https://logging.googleapis.com/v2/entries:list"

    def __init__(self, env: Mapping[str, str], token: Callable[[], str], transport: httpx.BaseTransport | None = None):
        self.project = setting(env, "GCP_PROJECT")
        if not self.project:
            raise ConnectorError("set GCP_PROJECT for the gcp backend")
        self.token = token
        self.http = httpx.Client(transport=transport, timeout=30)

    def search(self, query: str, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
        since = f'timestamp>="{start.isoformat()}" AND timestamp<="{end.isoformat()}"'
        body = {
            "resourceNames": [f"projects/{self.project}"],
            "filter": f"({query}) AND {since}" if query.strip() else since,
            "orderBy": "timestamp desc",
            "pageSize": limit,
        }
        headers = {"Authorization": f"Bearer {self.token()}"}
        data = checked(self.http.post(self.URL, json=body, headers=headers), "Cloud Logging")
        return [self.entry(e) for e in data.get("entries", [])]

    @staticmethod
    def entry(e: dict[str, Any]) -> dict[str, Any]:
        payload = e.get("textPayload") or e.get("jsonPayload") or e.get("protoPayload") or ""
        request = e.get("httpRequest")
        line = str(payload) if not request else f"{request.get('status')} {request.get('requestUrl')} {payload}"
        return {
            "time": e.get("timestamp"),
            "severity": e.get("severity"),
            "labels": e.get("resource", {}).get("labels", {}),
            "line": line[:MAX_LINE],
        }


def build(
    env: Mapping[str, str],
    transport: httpx.BaseTransport | None = None,
    token: Callable[[], str] | None = None,
) -> list[Tool]:
    backend = setting(env, "LOGS_BACKEND").lower()
    default_hours, most_hours = number(env, "LOGS_DEFAULT_HOURS", 24), number(env, "LOGS_MAX_HOURS", 168)
    most_entries = number(env, "LOGS_MAX_ENTRIES", 100)
    if backend == "loki":
        source = Loki(env, transport)
        how = 'LogQL: a stream selector then filters, e.g. {app="checkout"} |= "discount" |~ "(?i)error"'
    elif backend == "gcp":
        if token is None:
            from .gcp import default_token

            token = default_token()
        source = CloudLogging(env, token, transport)
        how = ('a Cloud Logging filter, e.g. resource.type="cloud_run_revision" AND severity>=ERROR '
               'AND textPayload:"discount"')  # fmt: skip
    else:
        raise ConnectorError("LOGS_BACKEND must be loki or gcp")

    def search_logs(query: str, hours: int | None = None, limit: int | None = None) -> dict[str, Any]:
        start, end, used = window(hours, default_hours, most_hours)
        count = max(1, min(int(limit or 50), most_entries))
        entries = source.search(query, start, end, count)
        return {"backend": backend, "hours": used, "count": len(entries), "entries": entries}

    tools = [
        Tool(
            "search_logs",
            f"Production logs, newest first. query is {how}. Default window {default_hours} hours, "
            f"at most {most_hours}; at most {most_entries} entries. Search for the error, route or ID in the report.",
            params(("query",), query=STRING, hours=INTEGER, limit=INTEGER),
            search_logs,
            data=True,
        )
    ]
    if backend == "loki":
        tools.append(
            Tool(
                "list_log_labels",
                "Loki: label names, and the values of app/service/job labels, to build a selector.",
                params(),
                source.labels,
                data=True,
            )  # fmt: skip
        )
    return tools
