import os
import re

MARK = "[REDACTED]"
MIN_ENV_SECRET = 8
SECRET_ENV_NAME = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|PRIVATE_KEY|DATABASE_URL|DSN", re.I)

TOKENS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}|\bxapp-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/-]{16,}=*")
URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^:/\s@]+:)[^@\s/]+(@)")
KEY_VALUE = re.compile(
    r"(?i)\b([a-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)[a-z0-9_.-]*)"
    r"(\"?'?\s*[:=]\s*\"?'?)([^\s\"',;&]{6,})"
)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s().-]{8,}\d(?![\w.])")


def env_secrets() -> list[str]:
    values = [v for k, v in os.environ.items() if SECRET_ENV_NAME.search(k) and len(v) >= MIN_ENV_SECRET]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str, data: bool = False) -> str:
    """Mask secrets. Source code gets token patterns only, so the agent can still quote it exactly;
    data from logs, databases and tickets (data=True) also loses key=value secrets, emails and phone numbers."""
    if not text:
        return text
    for value in env_secrets():
        text = text.replace(value, MARK)
    for pattern in TOKENS:
        text = pattern.sub(MARK, text)
    text = BEARER.sub(rf"\1 {MARK}", text)
    text = URL_PASSWORD.sub(rf"\1{MARK}\2", text)
    if data:
        text = KEY_VALUE.sub(rf"\1\2{MARK}", text)
        text = EMAIL.sub("[email]", text)
        text = PHONE.sub("[phone]", text)
    return text


def has_secret(text: str) -> bool:
    return MARK in text or redact(text) != text
