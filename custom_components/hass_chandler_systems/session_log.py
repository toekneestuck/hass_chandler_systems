"""Per-session connection trace, kept for the diagnostics download.

Each connection attempt gets a SessionTrace: which proxy it went through,
how far the handshake got, the packet timeline and why it ended. The
coordinator keeps the last SESSION_LOG_SIZE traces and saves them, so the
history survives a restart and covers the sessions leading up to a hang.

Only packet types and JSON key names are recorded, never values, and never
the bytes written (the auth token is one of the writes).
"""

from __future__ import annotations

from collections import Counter, deque
import time
from typing import Any

from homeassistant.util import dt as dt_util

# Timeline entries kept per session. MARCO/POLO keep-alives (every ~1.2 s)
# are only counted, so the timeline holds the handshake and the events
# before the end.
TRACE_EVENTS = 60

END_DROPPED = "dropped"  # the link went down without our disconnect
END_SILENT = "silent"  # no packet, not even a keep-alive, for the idle timeout
END_MAX_TIME = "max_time"  # periodic reconnect after MAX_CONNECTION_TIMEOUT
END_SWITCH_OFF = "switch_off"  # the Bluetooth connection switch was turned off
END_SHUTDOWN = "shutdown"  # Home Assistant stopped
END_AUTH_REJECTED = "auth_rejected"
END_ERROR = "error"


class SessionTrace:
    """Timeline of one connection attempt."""

    def __init__(self) -> None:
        """Start the clock."""
        self._t0 = time.monotonic()
        self.started = dt_util.utcnow()
        self.path: str | None = None
        self.rssi: int | None = None
        self.events: deque[tuple[float, str]] = deque(maxlen=TRACE_EVENTS)
        self.counts: Counter[str] = Counter()
        self.connected_after: float | None = None
        self.authenticated_after: float | None = None
        self.end_reason: str | None = None
        self.error: str | None = None
        self.link_dropped_after: float | None = None
        self._last_rx: float | None = None
        self._last_marco: float | None = None
        self.max_marco_gap: float | None = None

    def _now(self) -> float:
        return round(time.monotonic() - self._t0, 2)

    def event(self, name: str) -> None:
        """Add an event to the timeline."""
        self.counts[name.split(" [")[0]] += 1
        self.events.append((self._now(), name))

    def rx(self, kind: str) -> None:
        """Record a received packet; keep-alives are counted, not listed."""
        now = self._now()
        self._last_rx = now
        self.counts[f"rx {kind.split(' [')[0]}"] += 1
        if kind == "MARCO":
            if self._last_marco is not None:
                gap = round(now - self._last_marco, 2)
                if self.max_marco_gap is None or gap > self.max_marco_gap:
                    self.max_marco_gap = gap
            self._last_marco = now
            return
        self.events.append((now, f"rx {kind}"))

    def connected(self) -> None:
        """Mark the GATT connection and notifications as up."""
        self.connected_after = self._now()
        self.event("connected")

    def authenticated(self) -> None:
        """Mark the auth response as accepted."""
        self.authenticated_after = self._now()
        self.event("authenticated")

    def link_dropped(self) -> None:
        """Mark a disconnect that we did not start."""
        self.link_dropped_after = self._now()
        self.event("link dropped")

    def finish(self, reason: str, error: BaseException | None = None) -> None:
        """Set why the session ended, unless a more specific reason is set."""
        if self.end_reason is None:
            self.end_reason = reason
        if error is not None and self.error is None:
            self.error = f"{type(error).__name__}: {error}"

    def as_dict(self) -> dict[str, Any]:
        """Return the trace for storage and diagnostics."""
        duration = self._now()
        return {
            "started": self.started.isoformat(),
            "path": self.path,
            "rssi": self.rssi,
            "connected_after_s": self.connected_after,
            "authenticated_after_s": self.authenticated_after,
            "duration_s": duration,
            "end_reason": self.end_reason,
            "error": self.error,
            "link_dropped_after_s": self.link_dropped_after,
            "last_rx_before_end_s": (
                None if self._last_rx is None else round(duration - self._last_rx, 2)
            ),
            "max_marco_gap_s": self.max_marco_gap,
            "counts": dict(self.counts),
            "timeline": [f"{t:.2f} {name}" for t, name in self.events],
        }
