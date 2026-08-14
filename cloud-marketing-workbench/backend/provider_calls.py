from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProviderCall:
    value: Any
    raw_response: str
    model: str
    parsed: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ProviderCallError(RuntimeError):
    def __init__(self, message: str, *, raw_response: str = "", error_type: str = "PROVIDER_ERROR"):
        super().__init__(message)
        self.raw_response = raw_response
        self.error_type = error_type
