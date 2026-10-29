from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import TypeVar

T = TypeVar("T")


class SeriesMemo:
    """An LRU of computed series, so configurations that share one compute it once.

    Callers must not mutate what get returns: the same object is handed to every caller.
    """

    def __init__(self, max_entries: int = 64):
        self._max_entries = max_entries
        self._entries: OrderedDict[Hashable, object] = OrderedDict()

    def get(self, key: tuple, compute: Callable[[], T]) -> T:
        if key in self._entries:
            self._entries.move_to_end(key)
            return self._entries[key]  # type: ignore[return-value]
        value = compute()
        self._entries[key] = value
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return value

    def discard(self, predicate: Callable[[tuple], bool]) -> None:
        """Drop every entry whose key satisfies predicate."""
        for key in [key for key in self._entries if predicate(key)]:
            del self._entries[key]
