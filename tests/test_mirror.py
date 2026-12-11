import subprocess

from support_agent.mirror import LocalMirror


def test_grep_on_a_real_local_repo(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=origin, check=True)
    (origin / "app.py").write_text("def pay():\n    raise ValueError('card declined')\n")
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init"], cwd=origin, check=True
    )
    mirror = LocalMirror("acme/shop", "secret", tmp_path / "cache", lambda: "main")
    mirror.path.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(mirror.path)], check=True)
    mirror.fetched_at = float("inf")
    assert mirror.grep("CARD declined") == [{"path": "app.py", "line": 2, "text": "raise ValueError('card declined')"}]
    assert mirror.grep("nothing-here") == []
