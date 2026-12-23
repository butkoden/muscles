from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal


class PackagePortKind(str, Enum):
    """Role of a contribution accepted by a package port."""

    UI = "ui"
    HANDLER = "handler"
    DATA_PROVIDER = "data_provider"
    POLICY = "policy"
    CAPABILITY = "capability"


@dataclass(frozen=True)
class PackagePort:
    """Versioned extension contract with contribution roles and an owning package."""

    id: str
    version: int = 1
    cardinality: Literal["single", "many"] = "many"
    owner: str | None = None
    kinds: frozenset[PackagePortKind] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Package port id is required")
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("Package port version must be a positive integer")
        if self.cardinality not in {"single", "many"}:
            raise ValueError("Package port cardinality must be 'single' or 'many'")
        if self.owner is not None and (not isinstance(self.owner, str) or not self.owner.strip()):
            raise ValueError("Package port owner must be a non-empty package name")
        if self.owner is not None:
            object.__setattr__(self, "owner", self.owner.strip())
        try:
            normalized = frozenset(PackagePortKind(kind) for kind in self.kinds)
        except (TypeError, ValueError) as exc:
            raise ValueError("Package port kinds must be known contribution kinds") from exc
        object.__setattr__(self, "kinds", normalized)
