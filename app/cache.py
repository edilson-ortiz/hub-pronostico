import time
from typing import Any, Awaitable, Callable, Dict, Hashable, Tuple


class TTLCache:
    """Caché en memoria con expiración. Solo guarda resultados exitosos."""

    def __init__(self, ttl_seconds: int, max_items: int = 2000):
        self.ttl = ttl_seconds
        self.max_items = max_items
        self._data: Dict[Hashable, Tuple[float, Any]] = {}

    async def get_or_set(self, key: Hashable, factory: Callable[[], Awaitable[Any]]) -> Any:
        now = time.monotonic()
        hit = self._data.get(key)
        if hit and now - hit[0] < self.ttl:
            return hit[1]

        value = await factory()
        self._data[key] = (now, value)

        if len(self._data) > self.max_items:
            self._data = {k: v for k, v in self._data.items() if now - v[0] < self.ttl}
        return value
