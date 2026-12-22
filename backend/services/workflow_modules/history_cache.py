"""Reusable bounded LRU cache compatible with OrderedDict / dict interfaces."""

from __future__ import annotations

from collections import OrderedDict
from typing import Generic, Optional, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class BoundedLRUCache(OrderedDict[K, V], Generic[K, V]):
    """OrderedDict subclass enforcing a maximum entry cap with LRU eviction."""

    def __init__(self, max_size: int = 128) -> None:
        super().__init__()
        self.max_size = max(1, int(max_size))

    def get_touch(self, key: K, default: Optional[V] = None) -> Optional[V]:
        if key in self:
            self.move_to_end(key)
            return super().__getitem__(key)
        return default

    def put(self, key: K, value: V, *, max_size: Optional[int] = None) -> None:
        limit = max(1, int(max_size if max_size is not None else self.max_size))
        self[key] = value
        self.move_to_end(key)
        while len(self) > limit:
            self.popitem(last=False)
