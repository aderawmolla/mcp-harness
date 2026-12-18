"""Strip secrets from errors and notes before they are stored."""

from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"whsec_[A-Za-z0-9+/=]+"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
]


def redact(text: str, limit: int = 500) -> str:
    cleaned = text
    for pattern in _PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned[:limit]
