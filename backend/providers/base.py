from __future__ import annotations

from dataclasses import dataclass
from abc import ABC, abstractmethod
from typing import Any


class ProviderError(Exception):
    def __init__(self, message: str, outcome: str = "unknown"):
        super().__init__(message)
        self.outcome = outcome  # failed is definitive; unknown must be reconciled.


@dataclass(frozen=True)
class RemoteTask:
    remote_id: str


@dataclass(frozen=True)
class RemoteStatus:
    state: str
    progress: int = 0
    result_url: str | None = None
    message: str | None = None
    result_urls: list[str] | None = None


class VideoProvider(ABC):
    name: str
    capabilities: dict[str, Any]

    @abstractmethod
    async def submit(self, request: dict) -> RemoteTask: ...

    @abstractmethod
    async def poll(self, remote_id: str) -> RemoteStatus: ...

    @abstractmethod
    async def download(self, url: str) -> tuple[bytes, str]: ...


def require_http_url(url: str) -> None:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ProviderError("Le fournisseur a renvoyé une adresse de résultat non sécurisée.", "unknown")
