import re
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from ..tools import INTEGER, STRING, Tool, params
from .base import ConnectorError, setting

SUMMARY = "Cloud Run deployments: which revision serves traffic, and the commit it was built from"
REQUIRED = ("CLOUD_RUN_REGION",)
API = "https://run.googleapis.com/v2"
SHA = re.compile(r"^[0-9a-f]{7,40}$")
COMMIT_KEYS = ("commit-sha", "commit_sha", "git-sha", "git_commit", "revision", "version")


def short(name: str) -> str:
    return name.rsplit("/", 1)[-1]


def commit_of(revision: dict[str, Any]) -> tuple[str | None, str | None]:
    for where in ("labels", "annotations"):
        for key, value in (revision.get(where) or {}).items():
            if key.rsplit("/", 1)[-1] in COMMIT_KEYS and SHA.match(str(value)):
                return str(value), f"{where}.{key}"
    for container in revision.get("containers", []):
        for env in container.get("env", []):
            named = env.get("name", "").upper() in ("COMMIT_SHA", "GIT_SHA", "GIT_COMMIT", "SOURCE_VERSION")
            if named and SHA.match(str(env.get("value", ""))):
                return env["value"], f"env.{env['name']}"
        tag = container.get("image", "").rsplit(":", 1)[-1] if ":" in container.get("image", "") else ""
        if SHA.match(tag):
            return tag, "image tag"
    return None, None


class CloudRun:
    def __init__(self, env: Mapping[str, str], token: Callable[[], str], transport=None):
        self.project = setting(env, "CLOUD_RUN_PROJECT") or setting(env, "GCP_PROJECT")
        if not self.project:
            raise ConnectorError("set CLOUD_RUN_PROJECT (or GCP_PROJECT)")
        self.region = setting(env, "CLOUD_RUN_REGION")
        self.allowed = {s.strip() for s in setting(env, "CLOUD_RUN_SERVICES").split(",") if s.strip()}
        self.token = token
        self.http = httpx.Client(base_url=API, transport=transport, timeout=30)

    @property
    def parent(self) -> str:
        return f"projects/{self.project}/locations/{self.region}"

    def get(self, url: str, **params) -> Any:
        response = self.http.get(url, params=params or None, headers={"Authorization": f"Bearer {self.token()}"})
        if response.status_code >= 400:
            raise ConnectorError(f"Cloud Run {url}: {response.status_code} {response.text[:300]}")
        return response.json()

    def check(self, service: str) -> str:
        if self.allowed and service not in self.allowed:
            raise ConnectorError(f"{service} is not in CLOUD_RUN_SERVICES: {', '.join(sorted(self.allowed))}")
        if not re.fullmatch(r"[a-z]([-a-z0-9]*[a-z0-9])?", service):
            raise ConnectorError(f"{service!r} is not a Cloud Run service name")
        return service

    def services(self) -> list[dict[str, Any]]:
        found = self.get(f"/{self.parent}/services").get("services", [])
        return [
            {
                "service": short(s["name"]),
                "url": s.get("uri"),
                "latest_ready_revision": short(s.get("latestReadyRevision", "")),
                "updated": s.get("updateTime"),
                "image": next((c.get("image") for c in s.get("template", {}).get("containers", [])), None),
            }
            for s in found
            if not self.allowed or short(s["name"]) in self.allowed
        ]

    def deployments(self, service: str, limit: int | None = None) -> dict[str, Any]:
        service = self.check(service)
        detail = self.get(f"/{self.parent}/services/{service}")
        serving = {short(t.get("revision", "")): t.get("percent", 0) for t in detail.get("trafficStatuses", [])}
        revisions = self.get(f"/{self.parent}/services/{service}/revisions", pageSize=50).get("revisions", [])
        revisions.sort(key=lambda r: r.get("createTime", ""), reverse=True)
        out = []
        for r in revisions[: max(1, min(int(limit or 5), 20))]:
            commit, source = commit_of(r)
            out.append(
                {
                    "revision": short(r["name"]),
                    "created": r.get("createTime"),
                    "serving_percent": serving.get(short(r["name"]), 0),
                    "image": next((c.get("image") for c in r.get("containers", [])), None),
                    "commit": commit,
                    "commit_from": source,
                    "ready": any(
                        c.get("type") == "Ready" and c.get("state") == "CONDITION_SUCCEEDED"
                        for c in r.get("conditions", [])
                    ),
                }
            )
        return {"service": service, "url": detail.get("uri"), "revisions": out}


def build(
    env: Mapping[str, str],
    transport: httpx.BaseTransport | None = None,
    token: Callable[[], str] | None = None,
) -> list[Tool]:
    if token is None:
        from .gcp import default_token

        token = default_token()
    run = CloudRun(env, token, transport)
    return [
        Tool("list_services", "Cloud Run services in production, with their URL, latest revision and image.",
             params(), run.services),
        Tool("list_deployments",
             "A Cloud Run service's latest revisions, newest first: when each was deployed, how much traffic it "
             "serves and the git commit it was built from. Use it to find what is really running, and whether "
             "the problem started with a deployment. Compare the commit with recent_commits and get_commit.",
             params(("service",), service=STRING, limit=INTEGER), run.deployments),
    ]  # fmt: skip
