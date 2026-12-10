"""The logger's `status` rows: one per publication that reached the broker.

They are exported once to CSV (see the README) and passed with --status-csv. A `main`
Cycle with no row is a lost Cycle: it stays out of the energy results and is reported
(lost-Cycle rule, user decision 2026-12-01). A baseline A interval that should hold a
publication and has none is left out the same way.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

DEVICES = {"main": "plant", "active-wifi": "baseline-a"}  # app -> logger device
CLOCK_SLACK_S = 3.0  # host clock against the logger's received_at, plus delivery


@dataclass(frozen=True)
class StatusRow:
    device: str
    received_at: datetime  # UTC
    cycle_count: Optional[int]
    t_sensor_ms: Optional[int]
    t_wifi_ms: Optional[int]
    wake_reason: str


def _int(value: Optional[str]) -> Optional[int]:
    return int(value) if value else None


def load_status_rows(path: Path) -> list[StatusRow]:
    """Read an export with at least device, received_at and cycle_count columns."""
    rows = []
    with open(path, encoding="utf8", newline="") as f:
        for r in csv.DictReader(f):
            stamp = datetime.fromisoformat(r["received_at"])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            rows.append(StatusRow(device=r["device"], received_at=stamp,
                                  cycle_count=_int(r.get("cycle_count")),
                                  t_sensor_ms=_int(r.get("t_sensor_ms")),
                                  t_wifi_ms=_int(r.get("t_wifi_ms")),
                                  wake_reason=r.get("wake_reason") or ""))
    rows.sort(key=lambda row: row.received_at)
    return rows


def rows_between(rows: list[StatusRow], app: str, start: datetime,
                 end: datetime) -> list[StatusRow]:
    device = DEVICES.get(app)
    return [r for r in rows if r.device == device and start <= r.received_at <= end]


def cycle_count_gaps(rows: list[StatusRow]) -> int:
    """Publications missing between consecutive rows, from cycle_count.

    A drop in cycle_count is a reset, not a gap; it is not counted here.
    """
    counts = [r.cycle_count for r in rows if r.cycle_count is not None]
    return sum(b - a - 1 for a, b in zip(counts, counts[1:]) if b > a + 1)


def at(start_utc: datetime, t_us: float) -> datetime:
    return start_utc + timedelta(microseconds=t_us)
