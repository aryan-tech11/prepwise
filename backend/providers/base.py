"""Provider abstraction layer.

Concrete providers (e.g. Gemini) implement BaseProvider so that the rest of
the application depends on an interface, not a vendor SDK. This keeps API
routes free of provider-specific logic and makes adding new providers a matter
of dropping in a new module.
"""
from __future__ import annotations

import abc
from typing import Iterator, List, Sequence


class LLMError(Exception):
    """Raised for any provider failure, carrying an HTTP-like status code."""

    def __init__(
        self,
        message: str,
        status_code: int = 500,
        *,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


class BaseProvider(abc.ABC):
    """Interface every AI provider must implement."""

    name: str = "base"

    @abc.abstractmethod
    def generate(
        self,
        *,
        system: str,
        contents: str,
        model: str | None = None,
    ) -> str:
        """Return a complete text response."""

    @abc.abstractmethod
    def stream(
        self,
        *,
        system: str,
        contents: str,
        model: str | None = None,
    ) -> Iterator[str]:
        """Yield text chunks as they are produced."""

    @abc.abstractmethod
    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        """Return one embedding vector per input text."""