import httpx
import pytest

from support_agent import connectors
from support_agent.connectors.base import ConnectorError
from support_agent.connectors.cloudrun import build, commit_of

PARENT = "/v2/projects/shop-prod/locations/us-central1"


def revision(name, created, **extra):
    return {
        "name": f"projects/shop-prod/locations/us-central1/services/checkout/revisions/{name}",
        "createTime": created,
        "conditions": [{"type": "Ready", "state": "CONDITION_SUCCEEDED"}],
        **extra,
    }


def tools(env=None):
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == f"{PARENT}/services":
            services = [
                {"name": f"{PARENT[4:]}/services/checkout", "uri": "https://checkout.run.app",
                 "latestReadyRevision": "x/checkout-00042", "template": {"containers": [{"image": "img:abc1234"}]}},
                {"name": f"{PARENT[4:]}/services/internal-admin"},
            ]  # fmt: skip
            return httpx.Response(200, json={"services": services})
        if path == f"{PARENT}/services/checkout":
            traffic = [{"revision": "checkout-00042", "percent": 90}, {"revision": "checkout-00041", "percent": 10}]
            return httpx.Response(200, json={"uri": "https://checkout.run.app", "trafficStatuses": traffic})
        if path == f"{PARENT}/services/checkout/revisions":
            return httpx.Response(
                200,
                json={
                    "revisions": [
                        revision("checkout-00041", "2026-12-15T00:00:00Z", labels={"commit-sha": "1111111aaaa"}),
                        revision("checkout-00042", "2026-12-16T00:00:00Z",
                                 containers=[{"image": "us-docker.pkg.dev/shop/app/checkout:abc1234"}]),
                    ]
                },
            )  # fmt: skip
        return httpx.Response(404, text="no")

    env = env or {"CLOUD_RUN_REGION": "us-central1", "GCP_PROJECT": "shop-prod", "CLOUD_RUN_SERVICES": "checkout"}
    built = {t.name: t for t in build(env, httpx.MockTransport(handle), token=lambda: "ya29.t")}
    return built, seen


def test_deployments_show_traffic_and_the_built_commit():
    t, seen = tools()
    result = t["list_deployments"].fn(service="checkout")
    newest, older = result["revisions"]
    assert newest == {
        "revision": "checkout-00042",
        "created": "2026-12-16T00:00:00Z",
        "serving_percent": 90,
        "image": "us-docker.pkg.dev/shop/app/checkout:abc1234",
        "commit": "abc1234",
        "commit_from": "image tag",
        "ready": True,
    }
    assert (older["commit"], older["commit_from"], older["serving_percent"]) == ("1111111aaaa", "labels.commit-sha", 10)
    assert seen[0].headers["Authorization"] == "Bearer ya29.t"


def test_service_allow_list():
    t, _ = tools()
    assert [s["service"] for s in t["list_services"].fn()] == ["checkout"]
    with pytest.raises(ConnectorError, match="not in CLOUD_RUN_SERVICES"):
        t["list_deployments"].fn(service="internal-admin")
    t, _ = tools({"CLOUD_RUN_REGION": "us-central1", "CLOUD_RUN_PROJECT": "shop-prod"})
    with pytest.raises(ConnectorError, match="not a Cloud Run service name"):
        t["list_deployments"].fn(service="../../secrets")


def test_commit_from_env_or_nothing():
    env_commit = {"containers": [{"image": "img:latest", "env": [{"name": "GIT_SHA", "value": "deadbeef"}]}]}
    assert commit_of(env_commit) == ("deadbeef", "env.GIT_SHA")
    assert commit_of({"containers": [{"image": "img:latest"}]}) == (None, None)


def test_needs_a_project():
    _, statuses = connectors.load({"CLOUD_RUN_REGION": "us-central1"})
    status = next(s for s in statuses if s.name == "cloudrun")
    assert not status.enabled and "CLOUD_RUN_PROJECT" in status.error
