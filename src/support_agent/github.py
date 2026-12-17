import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .mirror import LocalMirror, MirrorError

API = "https://api.github.com"
MAX_FILE_LINES = 400
MAX_PATCH_CHARS = 4000
AGENT_PREFIX = "support-agent/"


class GitHubError(RuntimeError):
    pass


class BranchMoved(GitHubError):
    pass


@dataclass(frozen=True)
class RepoRef:
    owner: str
    name: str

    @classmethod
    def parse(cls, value: str) -> "RepoRef":
        value = value.strip().removeprefix("https://github.com/").strip("/").removesuffix(".git")
        parts = value.split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Expected owner/name, got {value!r}")
        return cls(*parts)

    def __str__(self) -> str:
        return f"{self.owner}/{self.name}"


class GitHubRepo:
    def __init__(
        self,
        repo: RepoRef,
        token: str,
        transport: httpx.BaseTransport | None = None,
        mirror: LocalMirror | None = None,
    ):
        self.repo = repo
        cache = Path(os.getenv("AGENT_CACHE_DIR", Path.home() / ".cache" / "ai-support-agent"))
        self.mirror = mirror or LocalMirror(str(repo), token, cache, lambda: self.default_branch)
        self.http = httpx.Client(
            base_url=API,
            transport=transport,
            timeout=30,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ai-support-agent",
            },
        )
        self._default_branch: str | None = None

    def request(self, method: str, path: str, **kwargs) -> Any:
        response = self.http.request(method, path, **kwargs)
        if response.status_code >= 400:
            message = response.json().get("message", response.text) if response.content else response.reason_phrase
            raise GitHubError(f"{method} {path}: {response.status_code} {message}")
        return response.json() if response.content else None

    def get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", url, params={k: v for k, v in (params or {}).items() if v is not None})

    @property
    def base(self) -> str:
        return f"/repos/{self.repo}"

    def blob_url(self, path: str, line: int | None = None) -> str:
        url = f"https://github.com/{self.repo}/blob/{self.default_branch}/{path}"
        return f"{url}#L{line}" if line else url

    @property
    def default_branch(self) -> str:
        if self._default_branch is None:
            self._default_branch = self.get(self.base)["default_branch"]
        return self._default_branch

    def info(self) -> dict[str, Any]:
        data = self.get(self.base)
        self._default_branch = data["default_branch"]
        return {k: data.get(k) for k in ("full_name", "description", "language", "default_branch", "pushed_at")}

    def list_dir(self, path: str = "") -> list[dict[str, Any]]:
        data = self.get(f"{self.base}/contents/{path.strip('/')}")
        if isinstance(data, dict):
            return [{"path": data["path"], "type": data["type"], "size": data.get("size")}]
        return [{"path": d["path"], "type": d["type"], "size": d.get("size")} for d in data]

    def file_text(self, path: str, ref: str | None = None) -> tuple[str, str]:
        data = self.get(f"{self.base}/contents/{path.strip('/')}", {"ref": ref})
        if isinstance(data, list) or data.get("type") != "file":
            raise GitHubError(f"{path} is not a file")
        return base64.b64decode(data["content"]).decode("utf-8", errors="replace"), data["sha"]

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> dict[str, Any]:
        text, _ = self.file_text(path)
        lines = text.splitlines()
        start = max(start_line, 1)
        end = min(end_line or len(lines), len(lines), start + MAX_FILE_LINES - 1)
        numbered = "\n".join(f"{n:>5}  {lines[n - 1]}" for n in range(start, end + 1))
        return {
            "path": path,
            "total_lines": len(lines),
            "shown": [start, end],
            "url": self.blob_url(path, start),
            "content": numbered,
        }

    def search_code(self, query: str, path: str | None = None) -> list[dict[str, Any]]:
        try:
            matches = self.mirror.grep(query, path)
        except (MirrorError, FileNotFoundError):
            return self.search_code_api(query)
        for m in matches:
            m["url"] = self.blob_url(m["path"], m["line"])
        return matches

    def search_code_api(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        data = self.request(
            "GET",
            "/search/code",
            params={"q": f"{query} repo:{self.repo}", "per_page": limit},
            headers={"Accept": "application/vnd.github.text-match+json"},
        )
        return [
            {"path": item["path"], "matches": [m["fragment"] for m in item.get("text_matches", [])][:3]}
            for item in data.get("items", [])
        ]

    def recent_commits(self, path: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        data = self.get(f"{self.base}/commits", {"path": path, "per_page": limit})
        return [
            {
                "sha": c["sha"][:10],
                "date": c["commit"]["author"]["date"],
                "author": c["commit"]["author"]["name"],
                "message": c["commit"]["message"].splitlines()[0],
            }
            for c in data
        ]

    def get_commit(self, sha: str) -> dict[str, Any]:
        data = self.get(f"{self.base}/commits/{sha}")
        return {
            "sha": data["sha"][:10],
            "message": data["commit"]["message"],
            "url": data["html_url"],
            "files": [
                {
                    "path": f["filename"],
                    "status": f["status"],
                    "patch": (f.get("patch") or "")[:MAX_PATCH_CHARS],
                }
                for f in data.get("files", [])
            ],
        }

    def search_issues(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        data = self.get("/search/issues", {"q": f"{query} repo:{self.repo}", "per_page": limit})
        return [
            {
                "number": i["number"],
                "title": i["title"],
                "state": i["state"],
                "kind": "pull_request" if "pull_request" in i else "issue",
                "url": i["html_url"],
            }
            for i in data.get("items", [])
        ]

    def get_issue(self, number: int) -> dict[str, Any]:
        issue = self.get(f"{self.base}/issues/{number}")
        comments = self.get(f"{self.base}/issues/{number}/comments", {"per_page": 20})
        return {
            "number": issue["number"],
            "title": issue["title"],
            "state": issue["state"],
            "body": (issue.get("body") or "")[:4000],
            "comments": [{"author": c["user"]["login"], "body": c["body"][:1500]} for c in comments],
        }

    def open_draft_pr(self, branch: str, title: str, body: str, files: dict[str, str], message: str) -> dict[str, Any]:
        if not branch.startswith(AGENT_PREFIX):
            raise GitHubError("The agent only pushes to support-agent/ branches")
        base = self.default_branch
        head = self.get(f"{self.base}/git/ref/heads/{base}")["object"]["sha"]
        base_tree = self.get(f"{self.base}/git/commits/{head}")["tree"]["sha"]
        tree = [{"path": path, "mode": "100644", "type": "blob", "content": content} for path, content in files.items()]
        new_tree = self.request("POST", f"{self.base}/git/trees", json={"base_tree": base_tree, "tree": tree})["sha"]
        commit = self.request(
            "POST", f"{self.base}/git/commits", json={"message": message, "tree": new_tree, "parents": [head]}
        )["sha"]
        self.request("POST", f"{self.base}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": commit})
        pr = self.request(
            "POST",
            f"{self.base}/pulls",
            json={"title": title, "head": branch, "base": base, "body": body, "draft": True},
        )
        return {"number": pr["number"], "url": pr["html_url"], "branch": branch}

    def list_issues(self, labels: str, state: str = "all", page: int = 1) -> list[dict[str, Any]]:
        params = {"labels": labels, "state": state, "per_page": 100, "page": page}
        return self.get(f"{self.base}/issues", params)

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict[str, Any]:
        return self.request("POST", f"{self.base}/issues", json={"title": title, "body": body, "labels": labels})

    def comment_issue(self, number: int, body: str) -> dict[str, Any]:
        return self.request("POST", f"{self.base}/issues/{number}/comments", json={"body": body})

    def add_labels(self, number: int, labels: list[str]) -> None:
        self.request("POST", f"{self.base}/issues/{number}/labels", json={"labels": labels})

    def reopen_issue(self, number: int) -> None:
        self.request("PATCH", f"{self.base}/issues/{number}", json={"state": "open"})

    @property
    def pr_base(self) -> str:
        return f"{self.base}/pulls"

    def agent_pull_requests(self) -> list[dict[str, Any]]:
        pulls = self.get(self.pr_base, {"state": "open", "per_page": 50})
        return [p for p in pulls if p["head"]["ref"].startswith(AGENT_PREFIX)]

    def pull_files(self, number: int) -> list[dict[str, Any]]:
        files = self.get(f"{self.pr_base}/{number}/files", {"per_page": 50})
        return [{"path": f["filename"], "patch": (f.get("patch") or "")[:MAX_PATCH_CHARS]} for f in files]

    def review_comments(self, number: int) -> list[dict[str, Any]]:
        return self.get(f"{self.pr_base}/{number}/comments", {"per_page": 100})

    def reviews(self, number: int) -> list[dict[str, Any]]:
        return self.get(f"{self.pr_base}/{number}/reviews", {"per_page": 100})

    def issue_comments(self, number: int) -> list[dict[str, Any]]:
        return self.get(f"{self.base}/issues/{number}/comments", {"per_page": 100})

    def reply_review_comment(self, number: int, comment_id: int, body: str) -> None:
        self.request("POST", f"{self.pr_base}/{number}/comments/{comment_id}/replies", json={"body": body})

    def push_commit(self, branch: str, expected_head: str, files: dict[str, str], message: str) -> str:
        if not branch.startswith(AGENT_PREFIX):
            raise GitHubError("The agent only pushes to support-agent/ branches")
        head = self.get(f"{self.base}/git/ref/heads/{branch}")["object"]["sha"]
        if head != expected_head:
            raise BranchMoved(f"{branch} moved from {expected_head[:7]} to {head[:7]}")
        base_tree = self.get(f"{self.base}/git/commits/{head}")["tree"]["sha"]
        tree = [{"path": path, "mode": "100644", "type": "blob", "content": content} for path, content in files.items()]
        new_tree = self.request("POST", f"{self.base}/git/trees", json={"base_tree": base_tree, "tree": tree})["sha"]
        commit = self.request(
            "POST", f"{self.base}/git/commits", json={"message": message, "tree": new_tree, "parents": [head]}
        )["sha"]
        self.request("PATCH", f"{self.base}/git/refs/heads/{branch}", json={"sha": commit, "force": False})
        return commit
