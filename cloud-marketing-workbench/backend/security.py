from __future__ import annotations

import re


_SECRET_PATTERNS = (
    re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE),
    re.compile(r"(?i)((?:cookie|set-cookie)\s*[\"']?\s*[:=]\s*)[^\r\n]+"),
    re.compile(r"(?i)(authorization\s*[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s,;\"'}]+"),
    re.compile(r"(?i)((?:api[_-]?key|token)\s*[\"']?\s*[:=]\s*[\"']?)[^\"'\s,}]+"),
    re.compile(r"\b(?:sk|gh[opusr])-[A-Za-z0-9_-]{8,}\b"),
)


def redact_secrets(value: object) -> str:
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        if pattern.pattern.startswith("https?"):
            text = pattern.sub("[REDACTED_URL]", text)
        elif pattern.groups:
            text = pattern.sub(r"\1[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text
