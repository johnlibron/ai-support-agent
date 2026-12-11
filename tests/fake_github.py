import base64
import json
from collections.abc import Callable

import httpx

from support_agent.github import GitHubRepo, RepoRef

REPO = "acme/shop"
FILES = {
    "app/checkout.py": "def total(cart):\n    discount = cart.discount\n    return cart.subtotal - discount.amount\n",
    "README.md": "# Shop\n",
}


def default_routes() -> dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]]:
    def repo(_):
        return httpx.Response(200, json={"full_name": REPO, "default_branch": "main", "language": "Python"})

    def contents(request: httpx.Request):
        path = request.url.path.split("/contents/", 1)[1] if "/contents/" in request.url.path else ""
        if path in FILES:
            content = base64.b64encode(FILES[path].encode()).decode()
            return httpx.Response(200, json={"type": "file", "path": path, "sha": f"sha-{path}", "content": content})
        if path in ("", "app"):
            entries = sorted({p.split("/")[0] if not path else p for p in FILES if p.startswith(path)})
            kinds = [{"path": e, "type": "dir" if e == "app" else "file", "size": 1} for e in entries]
            return httpx.Response(200, json=kinds)
        return httpx.Response(404, json={"message": "Not Found"})

    def search_code(request: httpx.Request):
        assert f"repo:{REPO}" in request.url.params["q"]
        return httpx.Response(
            200, json={"items": [{"path": "app/checkout.py", "text_matches": [{"fragment": "discount.amount"}]}]}
        )

    def commits(_):
        commit = {
            "sha": "abc1234567890",
            "commit": {"author": {"name": "Dev", "date": "2026-01-02"}, "message": "Add discounts\n\nbody"},
        }
        return httpx.Response(200, json=[commit])

    def issues(_):
        return httpx.Response(
            200, json={"items": [{"number": 7, "title": "500 on checkout", "state": "open", "html_url": "u"}]}
        )

    def created(payload):
        return lambda request: httpx.Response(201, json=payload)

    return {
        ("GET", f"/repos/{REPO}/git/ref/heads/main"): lambda _: httpx.Response(200, json={"object": {"sha": "head1"}}),
        ("GET", f"/repos/{REPO}/git/commits/head1"): lambda _: httpx.Response(200, json={"tree": {"sha": "tree1"}}),
        ("POST", f"/repos/{REPO}/git/trees"): created({"sha": "tree2"}),
        ("POST", f"/repos/{REPO}/git/commits"): created({"sha": "commit2"}),
        ("POST", f"/repos/{REPO}/git/refs"): created({"ref": "x"}),
        ("POST", f"/repos/{REPO}/pulls"): created({"number": 12, "html_url": "https://github.com/acme/shop/pull/12"}),
        ("GET", f"/repos/{REPO}"): repo,
        ("GET", "contents"): contents,
        ("GET", "/search/code"): search_code,
        ("GET", f"/repos/{REPO}/commits"): commits,
        ("GET", "/search/issues"): issues,
    }


class FakeGitHub:
    def __init__(self):
        self.routes = default_routes()
        self.calls: list[tuple[str, str, dict | None]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        key = (request.method, request.url.path)
        if key in self.routes:
            return self.routes[key](request)
        if "/contents" in request.url.path and ("GET", "contents") in self.routes:
            return self.routes[("GET", "contents")](request)
        return httpx.Response(404, json={"message": f"no fake for {key}"})

    def repo(self, mirror=None) -> GitHubRepo:
        return GitHubRepo(
            RepoRef.parse(REPO), "test-token", transport=httpx.MockTransport(self.handle), mirror=mirror or FakeMirror()
        )


class FakeMirror:
    def __init__(self, files: dict[str, str] | None = None, broken: bool = False):
        self.files = files or FILES
        self.broken = broken

    def grep(self, pattern, path=None, ignore_case=True):
        import re

        from support_agent.mirror import MirrorError

        if self.broken:
            raise MirrorError("git not available")
        flags = re.I if ignore_case else 0
        return [
            {"path": p, "line": n, "text": line.strip()}
            for p, text in self.files.items()
            if not path or p.startswith(path)
            for n, line in enumerate(text.splitlines(), 1)
            if re.search(pattern, line, flags)
        ]
