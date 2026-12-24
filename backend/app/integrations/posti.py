"""Posti integration. Only a fake for now; a real client would call Posti's API."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ReturnLabel:
    tracking_code: str


class PostiClient(Protocol):
    def create_return_label(self, order_id: str, idempotency_key: str) -> ReturnLabel: ...


class FakePostiClient:
    """Behaves like a real API with idempotency keys: same key -> same label."""

    def __init__(self) -> None:
        self._labels: dict[str, ReturnLabel] = {}
        self.calls = 0  # tests use this to prove Posti was called only once

    def create_return_label(self, order_id: str, idempotency_key: str) -> ReturnLabel:
        self.calls += 1
        if idempotency_key not in self._labels:
            number = len(self._labels) + 1
            self._labels[idempotency_key] = ReturnLabel(f"JJFIRET{number:08d}")
        return self._labels[idempotency_key]
