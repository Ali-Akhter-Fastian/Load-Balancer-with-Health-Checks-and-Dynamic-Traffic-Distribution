"""Traffic-distribution (backend selection) algorithms.

Both algorithms only consider backends that are *available* (health state UP
and administratively enabled). ``exclude`` lets the proxy skip backends that
already failed for the current request when it retries.

The selection and the ``active += 1`` that follows it run without an
``await`` in between, so in asyncio's single-threaded event loop they are
atomic and no locking is needed.
"""

from __future__ import annotations

from typing import Collection, Sequence

from .backends import Backend


class Algorithm:
    name = "base"

    def select(self, backends: Sequence[Backend], exclude: Collection[Backend] = ()) -> Backend | None:
        raise NotImplementedError


class RoundRobin(Algorithm):
    """Hand requests to backends in a fixed rotation: b1, b2, b3, b1, ...

    A pointer walks over *all* backends and skips unavailable ones, so the
    order stays stable when a backend leaves and re-joins the farm
    (b1, b3, b1, b3 while b2 is down).
    """

    name = "roundrobin"

    def __init__(self) -> None:
        self._next = 0

    def select(self, backends, exclude=()):
        n = len(backends)
        for offset in range(n):
            index = (self._next + offset) % n
            backend = backends[index]
            if backend.available and backend not in exclude:
                self._next = index + 1
                return backend
        return None


class LeastConnections(Algorithm):
    """Pick the backend with the fewest requests currently in flight.

    A slow backend keeps its requests open for longer, so its active count
    stays high and it automatically receives a smaller share of new traffic.
    Ties are broken in round-robin order (as HAProxy does), so at low load the
    traffic is still spread over all backends instead of always hitting b1.
    """

    name = "leastconn"

    def __init__(self) -> None:
        self._tie_breaker = 0

    def select(self, backends, exclude=()):
        candidates = [b for b in backends if b.available and b not in exclude]
        if not candidates:
            return None
        fewest = min(b.active for b in candidates)
        tied = [b for b in candidates if b.active == fewest]
        backend = tied[self._tie_breaker % len(tied)]
        self._tie_breaker += 1
        return backend


ALGORITHMS: dict[str, type[Algorithm]] = {
    "roundrobin": RoundRobin,
    "leastconn": LeastConnections,
}

_ALIASES = {
    "rr": "roundrobin",
    "round-robin": "roundrobin",
    "round_robin": "roundrobin",
    "lc": "leastconn",
    "least-connections": "leastconn",
    "least_connections": "leastconn",
    "leastconnections": "leastconn",
}


def canonical_name(name: str) -> str:
    key = name.strip().lower()
    key = _ALIASES.get(key, key)
    if key not in ALGORITHMS:
        raise ValueError(f"unknown algorithm {name!r}; choose from: roundrobin (rr), leastconn (lc)")
    return key


def make_algorithm(name: str) -> Algorithm:
    return ALGORITHMS[canonical_name(name)]()
