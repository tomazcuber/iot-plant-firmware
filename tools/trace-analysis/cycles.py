"""Cut a `main` Current trace into Cycles and measure each phase (main spec Steps 4-6).

A Cycle runs from one rise out of the sleep floor to the next. Each sample describes
the time since the previous read (ADR-0007), so the phase energies sum to E_cycle exactly.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from statistics import median
from typing import Iterable, Optional

from runs import V_SUPPLY, Run, Sample, SampleReader
from status import CLOCK_SLACK_S, StatusRow, at, cycle_count_gaps, rows_between

PHASES = ("boot", "sensor", "wifi", "teardown", "residual", "sleep")
ACTIVE_PHASES = PHASES[:-1]
EXPECTED_SEQUENCE = ("00", "01", "10", "11", "00")
_MARKED_PHASES = {"01": "sensor", "10": "wifi", "11": "teardown"}


@dataclass(frozen=True)
class AnalysisThresholds:
    rise_threshold_ma: float = 10.0  # above the sleep floor, below any awake current
    min_sleep_s: float = 1.0         # a quieter stretch than this is a dip, not Sleep
    min_burst_ms: float = 10.0       # a shorter unmarked burst is a spike on the floor
    max_gap_ms: float = 5.0          # a longer hole in the samples excludes the Cycle
    sleep_tolerance: float = 0.10    # allowed t_sleep deviation from read_interval_s
    sleep_jitter_ms: float = 100.0   # smallest allowed t_sleep deviation from the Run's median


@dataclass
class _Segment:
    code: str
    high: bool
    start_us: int
    end_us: int
    charge_ma_us: float = 0.0
    seq_missing: int = 0
    max_gap_us: int = 0

    @property
    def awake(self) -> bool:
        return self.high or self.code != "00"


@dataclass
class Cycle:
    run_stem: str
    index: int
    start_us: int
    end_us: int
    sequence: tuple[str, ...]
    t_sleep_s: float
    seq_missing: int
    max_gap_us: int
    charge_ma_s: float
    reason: Optional[str] = None
    durations: dict[str, float] = field(default_factory=dict)  # s; empty if sequence is wrong
    charges: dict[str, float] = field(default_factory=dict)    # mA s
    status: Optional[StatusRow] = None  # the logger's row for this Cycle's publication

    @property
    def active_end_us(self) -> int:
        return self.start_us + round(sum(self.durations[p] for p in ACTIVE_PHASES) * 1e6)

    def duration_s(self, phase: str) -> float:
        return self.durations[phase]

    def current_ma(self, phase: str) -> Optional[float]:
        """Mean current of a phase; None for a phase of zero length."""
        t = self.durations[phase]
        return self.charges[phase] / t if t > 0 else None

    @property
    def e_cycle_mj(self) -> float:
        return self.charge_ma_s * V_SUPPLY


@dataclass
class MainRunResult:
    run: Run
    cycles: list[Cycle]
    malformed: int
    seq_missing: int
    garbled: int = 0
    status_rows: Optional[list[StatusRow]] = None  # None: lost Cycles were not checked
    status_note: Optional[str] = None

    @property
    def included(self) -> list[Cycle]:
        return [c for c in self.cycles if c.reason is None]

    @property
    def lost(self) -> list[Cycle]:
        """Complete Cycles in the right order whose publication never reached the logger."""
        if self.status_rows is None:
            return []
        return [c for c in self.cycles
                if c.durations and c.reason != "incomplete" and c.status is None]

    @property
    def cycle_count_gaps(self) -> Optional[int]:
        return None if self.status_rows is None else cycle_count_gaps(self.status_rows)


def analyze_main_run(run: Run, thresholds: AnalysisThresholds = AnalysisThresholds(),
                     status_rows: Optional[list[StatusRow]] = None) -> MainRunResult:
    """status_rows: the logger's rows (any device, any time); None skips the lost-Cycle check."""
    reader = SampleReader(run)
    segments = _segments(reader, thresholds.rise_threshold_ma)
    stretches = _awake_stretches(segments, thresholds)
    cycles = _build_cycles(run.stem, segments, stretches)
    _mark_exclusions(cycles, run.interval_s, thresholds)
    result = MainRunResult(run, cycles, reader.malformed, reader.seq_missing, reader.garbled)
    if status_rows is not None:
        _pair_with_status(result, status_rows)
    return result


def _pair_with_status(result: MainRunResult, rows: list[StatusRow]) -> None:
    """Give each Cycle its logger row; a kept Cycle with none is `lost`.

    The row is looked for from the Cycle's rise to the end of its active part, with
    CLOCK_SLACK_S either side; among several, the one whose t_wifi_ms is closest wins.
    """
    start = result.run.start_utc
    if start is None:
        result.status_note = "sidecar has no start_time: lost Cycles not checked"
        return
    if not result.cycles:
        result.status_rows = []
        return
    slack = timedelta(seconds=CLOCK_SLACK_S)
    run_rows = rows_between(rows, result.run.app, at(start, result.cycles[0].start_us) - slack,
                            at(start, result.cycles[-1].end_us) + slack)
    if not run_rows:
        result.status_note = "no status rows in this Run's time: lost Cycles not checked"
        return
    result.status_rows = run_rows
    free = list(run_rows)
    for cycle in result.cycles:
        if not cycle.durations:
            continue
        lo = at(start, cycle.start_us) - slack
        hi = at(start, cycle.active_end_us) + slack
        candidates = [r for r in free if lo <= r.received_at <= hi]
        if not candidates:
            if cycle.reason is None:
                cycle.reason = "lost"
            continue
        t_wifi_ms = cycle.durations["wifi"] * 1000
        cycle.status = min(candidates, key=lambda r: abs((r.t_wifi_ms or 0) - t_wifi_ms))
        free.remove(cycle.status)


def _segments(samples: Iterable[Sample], threshold_ma: float) -> list[_Segment]:
    """Run-length encode the trace by (phase code, above threshold)."""
    segments: list[_Segment] = []
    seg: Optional[_Segment] = None
    t_prev: Optional[int] = None
    for t_us, ma, code, missing in samples:
        if t_prev is not None:
            high = ma > threshold_ma
            if seg is None or seg.code != code or seg.high != high:
                seg = _Segment(code, high, t_prev, t_us)
                segments.append(seg)
            span = t_us - t_prev
            seg.end_us = t_us
            seg.charge_ma_us += ma * span
            seg.seq_missing += missing
            seg.max_gap_us = max(seg.max_gap_us, span)
        t_prev = t_us
    return segments


def _merge_close(spans: list[tuple[int, int]], segments: list[_Segment],
                 gap_us: float) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for first, last in spans:
        if merged and segments[first].start_us - segments[merged[-1][1]].end_us < gap_us:
            merged[-1] = (merged[-1][0], last)
        else:
            merged.append((first, last))
    return merged


def _awake_stretches(segments: list[_Segment], s: AnalysisThresholds) -> list[tuple[int, int]]:
    """Index spans (first, last) of the awake parts of the trace.

    Bursts first, so that isolated spikes on the sleep floor can be dropped; then
    bursts closer than min_sleep_s join, because a short dip is not Sleep.
    """
    burst_us = s.min_burst_ms * 1000
    awake = [(i, i) for i, seg in enumerate(segments) if seg.awake]
    bursts = _merge_close(awake, segments, burst_us)
    real = [(a, b) for a, b in bursts
            if segments[b].end_us - segments[a].start_us >= burst_us
            or any(seg.code != "00" for seg in segments[a:b + 1])]
    return _merge_close(real, segments, s.min_sleep_s * 1e6)


def _build_cycles(stem: str, segments: list[_Segment],
                  stretches: list[tuple[int, int]]) -> list[Cycle]:
    cycles = []
    for k, (first, last) in enumerate(stretches):
        closing = stretches[k + 1][0] if k + 1 < len(stretches) else None
        stop = closing if closing is not None else len(segments)
        cycle = _measure_cycle(stem, k, segments[first:last + 1], segments[last + 1:stop])
        if closing is None or first == 0:  # no closing rise, or the rise wasn't recorded
            cycle.reason = "incomplete"
        cycles.append(cycle)
    return cycles


def _measure_cycle(stem: str, index: int, awake: list[_Segment],
                   asleep: list[_Segment]) -> Cycle:
    every = awake + asleep
    sequence: list[str] = []
    for seg in every:
        if not sequence or sequence[-1] != seg.code:
            sequence.append(seg.code)
    t_sleep_us = sum(seg.end_us - seg.start_us for seg in asleep)
    sleep_charge = sum(seg.charge_ma_us for seg in asleep)
    cycle = Cycle(run_stem=stem, index=index, start_us=every[0].start_us, end_us=every[-1].end_us,
                  sequence=tuple(sequence), t_sleep_s=t_sleep_us / 1e6,
                  seq_missing=sum(seg.seq_missing for seg in every),
                  max_gap_us=max(seg.max_gap_us for seg in every),
                  charge_ma_s=sum(seg.charge_ma_us for seg in every) / 1e6)
    if cycle.sequence == EXPECTED_SEQUENCE:
        us = dict.fromkeys(PHASES, 0)
        charge = dict.fromkeys(PHASES, 0.0)
        seen_marker = False
        for seg in awake:
            if seg.code != "00":
                seen_marker = True
                phase = _MARKED_PHASES[seg.code]
            else:
                phase = "residual" if seen_marker else "boot"
            us[phase] += seg.end_us - seg.start_us
            charge[phase] += seg.charge_ma_us
        us["sleep"] = t_sleep_us
        charge["sleep"] = sleep_charge
        cycle.durations = {p: us[p] / 1e6 for p in PHASES}
        cycle.charges = {p: charge[p] / 1e6 for p in PHASES}
    return cycle


def _mark_exclusions(cycles: list[Cycle], interval_s: float, s: AnalysisThresholds) -> None:
    """Give every complete Cycle that can't be averaged its reason.

    A sleep off the Run's typical timer sleep was cut short by a soil-alert wake (or
    a wake went unseen), and the Cycle after it is that alert's: both stay out of the
    timer-Cycle statistics (ADR-0009). The median absorbs the RTC's systematic error,
    and five robust SDs (1.4826 x MAD) absorb its jitter.
    """
    max_gap_us = s.max_gap_ms * 1000
    previous_off = False
    complete = [c for c in cycles if c.reason is None]
    if not complete:
        return
    sleeps = [c.t_sleep_s for c in complete]
    typical = median(sleeps)
    spread = median(abs(t - typical) for t in sleeps)
    allowed = max(s.sleep_jitter_ms / 1000, 5 * 1.4826 * spread)
    for position, cycle in enumerate(complete):
        sleep_off = (abs(cycle.t_sleep_s - typical) > allowed
                     or abs(cycle.t_sleep_s / interval_s - 1) > s.sleep_tolerance)
        if position == 0:
            cycle.reason = "first_cycle"
        elif cycle.sequence != EXPECTED_SEQUENCE:
            cycle.reason = "unexpected_sequence"
        elif cycle.max_gap_us > max_gap_us:
            cycle.reason = "sample_gap"
        elif sleep_off:
            cycle.reason = "sleep_off_interval"
        elif previous_off:
            cycle.reason = "after_interrupted_sleep"
        previous_off = sleep_off
