import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    slack_bot_token: str
    slack_app_token: str
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        missing = [name for name in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN") if not os.getenv(name)]
        if missing:
            raise ConfigError(f"Set {', '.join(missing)} in .env (see .env.example)")
        bot, app = os.environ["SLACK_BOT_TOKEN"], os.environ["SLACK_APP_TOKEN"]
        if not bot.startswith("xoxb-"):
            raise ConfigError("SLACK_BOT_TOKEN must be a bot token (xoxb-...)")
        if not app.startswith("xapp-"):
            raise ConfigError("SLACK_APP_TOKEN must be an app-level token (xapp-...)")
        return cls(
            slack_bot_token=bot,
            slack_app_token=app,
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
