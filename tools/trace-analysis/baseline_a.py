"""Comparison baseline A: mean current over whole publication intervals.

Baseline A drives no Phase markers, so the trace is cut into windows of one
publication interval from its first sample. The first window is discarded, like
the first Cycle of a `main` Run, and so is a partial window at the end.

With the logger's status rows, a window that overlaps a stretch where a publication
is missing (two rows more than 1.5 intervals apart, or a cycle_count gap) is left out
too, like a lost `main` Cycle.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from cycles import AnalysisThresholds
from runs import V_SUPPLY, Run, SampleReader
from status import CLOCK_SLACK_S, StatusRow, at, cycle_count_gaps, rows_between

LOST_GAP_INTERVALS = 1.5  # rows further apart than this many intervals miss a publication


@dataclass
class BaselineARunResult:
    run: Run
    interval_means_ma: list[float]   # one per kept interval
    excluded_intervals: list[int]    # window indices lost to a hole in the samples
    charge_ma_us: float
    time_us: int
    malformed: int
    seq_missing: int
    garbled: int = 0
    lost_intervals: Optional[list[int]] = None  # windows missing a publication; None: not checked
    status_rows: Optional[list[StatusRow]] = None
    status_note: Optional[str] = None

    @property
    def cycle_count_gaps(self) -> Optional[int]:
        return None if self.status_rows is None else cycle_count_gaps(self.status_rows)

    @property
    def n_intervals(self) -> int:
        return len(self.interval_means_ma)

    @property
    def i_a_ma(self) -> Optional[float]:
        return self.charge_ma_us / self.time_us if self.time_us else None

    @property
    def energy_per_publication_mj(self) -> Optional[float]:
        i_a = self.i_a_ma
        return None if i_a is None else i_a * V_SUPPLY * self.run.interval_s


def analyze_baseline_a_run(run: Run, thresholds: AnalysisThresholds = AnalysisThresholds(),
                           status_rows: Optional[list[StatusRow]] = None) -> BaselineARunResult:
    """status_rows: the logger's rows (any device, any time); None skips the lost check."""
    interval_us = round(run.interval_s * 1e6)
    max_gap_us = thresholds.max_gap_ms * 1000
    charge: defaultdict[int, float] = defaultdict(float)
    time: defaultdict[int, int] = defaultdict(int)
    holed: set[int] = set()
    reader = SampleReader(run)
    t_first: Optional[int] = None
    t_prev = 0
    for t_us, ma, _, _ in reader:
        if t_first is None:
            t_first = t_us
        else:  # the value describes the time since the previous read (ADR-0007)
            hole = t_us - t_prev > max_gap_us
            start = t_prev
            while start < t_us:  # a sample's span can straddle a window edge
                window = (start - t_first) // interval_us
                stop = min(t_us, t_first + (window + 1) * interval_us)
                charge[window] += ma * (stop - start)
                time[window] += stop - start
                if hole:
                    holed.add(window)
                start = stop
        t_prev = t_us

    whole = (t_prev - t_first) // interval_us if t_first is not None else 0
    lost: Optional[set[int]] = None
    run_rows: Optional[list[StatusRow]] = None
    note = None
    if status_rows is not None and t_first is not None:
        start_utc = run.start_utc
        if start_utc is None:
            note = "sidecar has no start_time: lost publications not checked"
        else:
            run_rows = rows_between(status_rows, run.app, at(start_utc, t_first),
                                    at(start_utc, t_prev))
            if not run_rows:
                note = "no status rows in this Run's time: lost publications not checked"
                run_rows = None
            else:
                lost = _lost_windows(run_rows, start_utc, t_first, t_prev, interval_us, whole)
    kept = [w for w in range(1, whole) if w not in holed and not (lost and w in lost)]
    return BaselineARunResult(
        run=run,
        interval_means_ma=[charge[w] / time[w] for w in kept],
        excluded_intervals=[w for w in range(1, whole) if w in holed],
        charge_ma_us=sum(charge[w] for w in kept),
        time_us=sum(time[w] for w in kept),
        malformed=reader.malformed,
        seq_missing=reader.seq_missing,
        garbled=reader.garbled,
        lost_intervals=None if lost is None else sorted(w for w in lost if w not in holed),
        status_rows=run_rows,
        status_note=note,
    )


def _lost_windows(rows: list[StatusRow], start_utc: datetime, t_first: int, t_last: int,
                  interval_us: int, whole: int) -> set[int]:
    """Windows that should hold a publication the logger never got.

    A missing publication is expected one interval after the row before it (or one
    before the row after it, at the start of the Run); the window holding that time,
    give or take CLOCK_SLACK_S (at most a quarter interval), is left out. The windows either side keep their own
    publications and stay in.
    """
    def trace_us(row: StatusRow) -> float:
        return (row.received_at - start_utc).total_seconds() * 1e6

    slack_us = min(CLOCK_SLACK_S * 1e6, interval_us / 4)
    expected: list[float] = []
    stretches: list[tuple[float, float]] = []
    times = [trace_us(r) for r in rows]
    if times[0] - t_first > LOST_GAP_INTERVALS * interval_us:  # missing before the first row
        k = 1
        while times[0] - k * interval_us > t_first:
            expected.append(times[0] - k * interval_us)
            k += 1
    for (a, row_a), (b, row_b) in zip(zip(times, rows), zip(times[1:], rows[1:])):
        if b - a > LOST_GAP_INTERVALS * interval_us:
            k = 1
            while a + k * interval_us < b - interval_us / 2:
                expected.append(a + k * interval_us)
                k += 1
        elif (row_a.cycle_count is not None and row_b.cycle_count is not None
              and row_b.cycle_count > row_a.cycle_count + 1):
            stretches.append((a, b))  # counted as lost, yet on time: leave out the stretch
    if t_last - times[-1] > LOST_GAP_INTERVALS * interval_us:  # missing after the last row
        k = 1
        while times[-1] + k * interval_us < t_last:
            expected.append(times[-1] + k * interval_us)
            k += 1
    stretches += [(e - slack_us, e + slack_us) for e in expected]
    lost = set()
    for w in range(1, whole):
        lo, hi = t_first + w * interval_us, t_first + (w + 1) * interval_us
        if any(lo < b and hi > a for a, b in stretches):
            lost.add(w)
    return lost
