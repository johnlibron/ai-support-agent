import base64
import subprocess
import time
from pathlib import Path

MAX_MATCHES = 40
REFRESH_SECONDS = 60


class MirrorError(RuntimeError):
    pass


class LocalMirror:
    def __init__(self, repo: str, token: str, root: Path, branch_fn):
        self.repo = repo
        self.token = token
        self.path = root / repo.replace("/", "__")
        self.branch_fn = branch_fn
        self.fetched_at = 0.0

    def git(self, *args: str, cwd: Path | None = None, auth: bool = False) -> str:
        cmd = ["git"]
        if auth:
            basic = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
            cmd += ["-c", f"http.extraHeader=Authorization: Basic {basic}"]
        result = subprocess.run(cmd + list(args), cwd=cwd, capture_output=True, text=True, timeout=300)
        if result.returncode not in (0, 1):
            raise MirrorError(result.stderr.strip().replace(self.token, "***"))
        return result.stdout

    def refresh(self) -> Path:
        if time.monotonic() - self.fetched_at < REFRESH_SECONDS and self.path.exists():
            return self.path
        branch = self.branch_fn()
        url = f"https://github.com/{self.repo}.git"
        if not (self.path / ".git").exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.git("clone", "--quiet", "--depth", "1", "--branch", branch, url, str(self.path), auth=True)
        else:
            self.git("fetch", "--quiet", "--depth", "1", "origin", branch, cwd=self.path, auth=True)
            self.git("checkout", "--quiet", "--force", "--detach", "FETCH_HEAD", cwd=self.path)
        self.fetched_at = time.monotonic()
        return self.path

    def grep(self, pattern: str, path: str | None = None, ignore_case: bool = True) -> list[dict]:
        root = self.refresh()
        args = ["grep", "-n", "-I", "--full-name", "-E"]
        if ignore_case:
            args.append("-i")
        args += ["-e", pattern]
        if path:
            args += ["--", path]
        matches = []
        for line in self.git(*args, cwd=root).splitlines()[:MAX_MATCHES]:
            file, number, text = line.split(":", 2)
            matches.append({"path": file, "line": int(number), "text": text.strip()[:200]})
        return matches
