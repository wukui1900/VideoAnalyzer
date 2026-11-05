"""Cancellation contract shared by the pure syntax scanners and parsers."""

from typing import Protocol


class Cancellation(Protocol):
    def raise_if_cancelled(self) -> None: ...
