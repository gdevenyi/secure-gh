"""Core data models and protocols for repository compromise auditing."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class RepoTarget:
    owner: str | None = None
    name: str | None = None
    local_path: Path | None = None
    remote_name: str | None = None
    skip_reason: str | None = None
    discovery_error: str | None = None

    @property
    def slug(self) -> str | None:
        if self.owner and self.name:
            return f"{self.owner}/{self.name}"
        return None

    @property
    def url(self) -> str | None:
        return f"https://github.com/{self.slug}" if self.slug else None

    @property
    def identifier(self) -> str:
        if self.local_path is not None:
            return str(self.local_path)
        return self.slug or ""


class TargetSource(Protocol):
    def discover(self) -> list[RepoTarget]: ...


class ContentScanner(Protocol):
    def scan(self, target: RepoTarget, timeout: float) -> dict: ...
