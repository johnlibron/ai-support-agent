import importlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .base import ConnectorError

if TYPE_CHECKING:
    from ..tools import Tool

MODULES = ("database", "logs", "helpdesk", "jira", "cloudrun")


@dataclass(frozen=True)
class Status:
    name: str
    enabled: bool
    summary: str
    missing: tuple[str, ...] = ()
    error: str = ""


def load(env: Mapping[str, str] | None = None) -> tuple[list["Tool"], list[Status]]:
    env = os.environ if env is None else env
    tools: list[Tool] = []
    statuses: list[Status] = []
    for name in MODULES:
        module = importlib.import_module(f"{__name__}.{name}")
        missing = tuple(k for k in module.REQUIRED if not str(env.get(k, "")).strip())
        if missing:
            statuses.append(Status(name, False, module.SUMMARY, missing))
            continue
        try:
            built = module.build(env)
        except (ConnectorError, ImportError, ValueError) as exc:
            statuses.append(Status(name, False, module.SUMMARY, error=str(exc)))
            continue
        tools.extend(built)
        statuses.append(Status(name, True, module.SUMMARY))
    return tools, statuses


__all__ = ["ConnectorError", "Status", "load"]
