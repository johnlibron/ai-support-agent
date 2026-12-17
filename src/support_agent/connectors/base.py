from collections.abc import Mapping


class ConnectorError(RuntimeError):
    pass


def setting(env: Mapping[str, str], name: str, default: str = "") -> str:
    return str(env.get(name, "") or default).strip()


def number(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(setting(env, name, str(default)))
    except ValueError as exc:
        raise ConnectorError(f"{name} must be a whole number") from exc
