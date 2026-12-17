import os
from dataclasses import dataclass

from dotenv import load_dotenv

from .github import RepoRef


class ConfigError(RuntimeError):
    pass


def required(name: str, prefix: str | None = None) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"Set {name} in .env (see .env.example)")
    if prefix and not value.startswith(prefix):
        raise ConfigError(f"{name} should start with {prefix}")
    return value


@dataclass(frozen=True)
class SlackSettings:
    bot_token: str
    app_token: str

    @classmethod
    def from_env(cls) -> "SlackSettings":
        return cls(required("SLACK_BOT_TOKEN", "xoxb-"), required("SLACK_APP_TOKEN", "xapp-"))


@dataclass(frozen=True)
class GitHubSettings:
    token: str
    repo: RepoRef

    @classmethod
    def from_env(cls) -> "GitHubSettings":
        try:
            repo = RepoRef.parse(required("GITHUB_REPO"))
        except ValueError as exc:
            raise ConfigError(f"GITHUB_REPO: {exc}") from exc
        return cls(required("GITHUB_TOKEN"), repo)


def load_env() -> str:
    load_dotenv()
    return os.getenv("LOG_LEVEL", "INFO").upper()
