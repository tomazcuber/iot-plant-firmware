"""Lost Cycles and lost publications from the logger's status rows (lost-Cycle rule)."""
import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import analyze
import baseline_a
import cycles
import runs
import status
import synth

START = "2026-11-21T12:00:00"  # host local time, as the recorder writes it
START_UTC = datetime.fromisoformat(START).astimezone(timezone.utc)
FIELDS = ["device", "received_at", "wake_reason", "t_sensor_ms", "t_wifi_ms", "cycle_count"]


def write_rows(path: Path, rows: list[dict[str, object]]) -> Path:
    with open(path, "w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def row(device: str, seconds: float, count: int, **extra: object) -> dict[str, object]:
    stamp = START_UTC + timedelta(seconds=seconds)
    return {"device": device, "received_at": stamp.isoformat(), "wake_reason": "timer",
            "cycle_count": count, **extra}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)


class MainLostCycles(Base):
    def setUp(self):
        super().setUp()
        shape = synth.CycleShape(sleep_s=10)
        path = synth.write_run(self.dir, "20261121-120000_main_trace_r1",
                               synth.main_blocks([shape] * 4), synth.sidecar(10, start_time=START))
        self.run = runs.load_run(path)
        plain = cycles.analyze_main_run(self.run)
        self.assertEqual([c.reason for c in plain.cycles],
                         ["first_cycle", None, None, None, "incomplete"])
        # A row for every Cycle's publication but index 2's, received near its Wi-Fi end.
        self.rows = [row("plant", c.active_end_us / 1e6 - 0.2, 10 + c.index,
                         t_sensor_ms=200, t_wifi_ms=1499)
                     for c in plain.cycles if c.index != 2 and c.durations]
        self.rows.append(row("baseline-a", plain.cycles[2].active_end_us / 1e6, 99))
        self.path = write_rows(self.dir / "status.csv", self.rows)

    def analyze(self):
        return cycles.analyze_main_run(self.run, status_rows=status.load_status_rows(self.path))

    def test_a_cycle_with_no_row_is_lost_and_excluded(self):
        result = self.analyze()
        self.assertEqual([c.reason for c in result.cycles],
                         ["first_cycle", None, "lost", None, "incomplete"])
        self.assertEqual([c.index for c in result.lost], [2])
        self.assertEqual(result.cycle_count_gaps, 1)

    def test_kept_cycles_carry_their_row_for_the_logger_check(self):
        result = self.analyze()
        check = analyze._logger_check(result)
        self.assertEqual(check["paired_kept_cycles"], 2)
        self.assertAlmostEqual(check["max_abs_d_t_wifi_ms"], 1.0, places=6)
        self.assertAlmostEqual(check["max_abs_d_t_sensor_ms"], 0.0, places=6)
        self.assertEqual(check["lost_cycles"], [2])

    def test_without_rows_in_the_run_nothing_is_marked_lost(self):
        write_rows(self.path, [row("plant", 10_000, 1)])
        result = self.analyze()
        self.assertEqual([c.reason for c in result.cycles],
                         ["first_cycle", None, None, None, "incomplete"])
        self.assertIsNone(result.status_rows)
        self.assertIn("no status rows", result.status_note)


STEM = "20261121-120000_active-wifi_trace_r1"
INTERVAL = [("00", 100, 120.0), ("00", 2900, 20.0)]  # a publication, then 2.9 s idle


class BaselineALostPublications(Base):
    def analyze(self, rows):
        path = synth.write_run(self.dir, STEM, INTERVAL * 6, synth.sidecar(3, start_time=START))
        return baseline_a.analyze_baseline_a_run(
            runs.load_run(path),
            status_rows=status.load_status_rows(write_rows(self.dir / "s.csv", rows)))

    def test_the_window_missing_its_publication_is_left_out(self):
        # Publications received mid-window at 3k + 1.5 s; the one at 10.5 s (window 3) never
        # arrived. Near a window edge, the slack would also take the neighbouring window.
        rows = [row("baseline-a", 3 * k + 1.5, k) for k in range(6) if k != 3]
        result = self.analyze(rows)
        self.assertEqual(result.lost_intervals, [3])
        self.assertEqual(result.n_intervals, 4)  # windows 1, 2, 4 and 5
        self.assertEqual(result.cycle_count_gaps, 1)

    def test_all_publications_present_keeps_every_window(self):
        rows = [row("baseline-a", 3 * k + 0.05, k) for k in range(6)]
        result = self.analyze(rows)
        self.assertEqual(result.lost_intervals, [])
        self.assertEqual(result.n_intervals, 5)


if __name__ == "__main__":
    unittest.main()
