#!/usr/bin/env python3
"""Chapter 6 figures and numbers from the final campaign analysis (#29).

Inputs, all already on disk (nothing is re-measured and the analyzer is not re-run):
- <results>/final/: the analyzer's output (PR #35, 81c0f19): main_<T>s.csv/.json,
  main_<T>s_cycles.csv, active-wifi_<T>s.csv/.json and step7.json, T = 60 and 300 s.
- <results>/status_rows.csv: the logger's `status` rows (device `plant` is `main`,
  `baseline-a` is `active-wifi`; received_at in UTC; wifi_rssi_dbm).
- <data>/: the raw Runs, read only for Figure 1 (one `main` Cycle) and for the time
  span of each baseline A Run (its sidecar start_time, taken as this PC's local
  time as the analyzer does, plus its first and last t_us).

Conversion and parsing come from tools/trace-analysis (runs.load_run, SampleReader,
which use tools/ina219-reader/host/record.py: current_mA = (shunt_raw - offset_lsb)
x 0.01 mV / R_eff, each Run with its own sidecar offset and R_eff). V = 5 V and
I_sleep = 3.388 mA (static-sleep, 2026-12-07). Phase boundaries come from the
Cycle's start_us plus its phase durations in the cycles CSV, which the analyzer cut
at the marker codes (boot = rise to first 01; 01/10/11; residual = end of 11 to the
sleep floor). Q_active, the break-even and baseline A's line a + b x T are computed
as tools/trace-analysis/step7.py does (mean charge per kept Cycle; i_a_ma x V x T).

The script first reproduces the reference table from the handoff and exits with
status 1, before drawing anything, if a number is off by more than half its last
printed digit. It then writes to --out, as PDF and 300 dpi PNG:
ciclo-proposto, energia-publicacao, decomposicao-ciclo, energia-intervalo and
rede-rssi, plus cap6-numeros.json and cap6-numeros.md. Labels are Portuguese with
a decimal comma, there is no title (the caption sits above the figure in the
thesis), and figures are sized for a 16 cm text width. Every number a caption or
the text needs is printed. Needs numpy and matplotlib (pip install matplotlib).

    python tools/plots/plot_campaign_results.py --results C:\\zw\\thesis-results --data C:\\zw\\bench-data --out C:\\zw\\thesis-results\\figures
"""
import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median, stdev
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trace-analysis"))
import runs  # noqa: E402  (puts tools/ina219-reader/host on the path for record)
from cycles import ACTIVE_PHASES, PHASES  # noqa: E402

record = runs.record
V = runs.V_SUPPLY
I_SLEEP_MA = 3.388  # static-sleep, 2026-12-07
INTERVALS = (60, 300)
SLOW_WIFI_S = 5.1
MINUS = "\u2212"

MAIN_RUNS = {
    60: ["20261201-124231_main_campaign-60_r1", "20261201-131726_main_campaign-60_r2",
         "20261201-145223_main_campaign-60_r3"],
    300: ["20261203-152748_main_campaign-300_r1", "20261203-203242_main_campaign-300_r2",
          "20261203-231302_main_campaign-300_r3"],
}
BASE_RUNS = {
    60: ["20261208-181241_active-wifi_campaign-60_r1",
         "20261208-184149_active-wifi_campaign-60_r2",
         "20261208-192609_active-wifi_campaign-60_r3"],
    300: ["20261208-222028_active-wifi_campaign-300_r1",
          "20261209-000445_active-wifi_campaign-300_r2",
          "20261209-013518_active-wifi_campaign-300_r3"],
}
PHASE_PT = {"boot": "Inicialização", "sensor": "Sensores", "wifi": "Rede",
            "teardown": "Encerramento", "residual": "Residual", "sleep": "Deep-sleep"}
ITALIC_PHASES = {"sleep"}  # the thesis sets the mode name, Deep-sleep, in italics


def md_phase(phase: str) -> str:
    """The Portuguese phase name for the numbers file, italic where the thesis has it so."""
    return f"*{PHASE_PT[phase]}*" if phase in ITALIC_PHASES else PHASE_PT[phase]

# Handoff reference table: (value, tolerance = half the last printed digit).
REFERENCE = {
    "main 60 s E_cycle mean (mJ)": (2847.0, 0.05),
    "main 60 s E_cycle SD (mJ)": (71.5, 0.05),
    "main 60 s n": (40, 0),
    "main 300 s E_cycle mean (mJ)": (6976.2, 0.05),
    "main 300 s E_cycle SD (mJ)": (418.6, 0.05),
    "main 300 s n": (36, 0),
    "baseline A 60 s E mean (mJ)": (11569, 0.5),
    "baseline A 60 s E SD (mJ)": (392, 0.5),
    "baseline A 60 s n": (45, 0),
    "baseline A 300 s E mean (mJ)": (57420, 0.5),
    "baseline A 300 s E SD (mJ)": (1301, 0.5),
    "baseline A 300 s n": (40, 0),
    "R 60 s (%)": (75.4, 0.05),
    "R 300 s (%)": (87.9, 0.05),
    "break-even, fit 60 s (s)": (9.42, 0.005),
    "break-even, fit 300 s (s)": (9.53, 0.005),
    "share wifi 60 s (%)": (53.5, 0.2), "share sleep 60 s (%)": (38.4, 0.2),
    "share teardown 60 s (%)": (5.7, 0.2),
    "share wifi 300 s (%)": (22.8, 0.2), "share sleep 300 s (%)": (74.1, 0.2),
    "share teardown 300 s (%)": (2.1, 0.2),
}
BREAK_EVEN_TOL_S = 0.05  # against step7.json
EXPECTED_DELIVERY = {("proposto", 300): (39, 43)}  # (received, complete); otherwise 100 %
EXPECTED_SENSITIVITY_300 = (7749, 86.5)  # mJ, R %: rough handoff values, warned on only


# ---------------------------------------------------------------- formatting

def comma(value: float, decimals: int = 1, group: bool = False) -> str:
    """Decimal comma and a true minus sign; group=True separates thousands with a space."""
    text = f"{value:,.{decimals}f}" if group else f"{value:.{decimals}f}"
    text = text.replace(",", " ").replace(".", ",") if group else text.replace(".", ",")
    return text.replace("-", MINUS)


# ---------------------------------------------------------------- inputs

@dataclass
class CycleRow:
    run: str
    index: int
    reason: str        # "" for a kept Cycle
    start_us: int
    end_us: int
    t: dict[str, float]  # s; empty if the sequence is wrong
    i: dict[str, float]  # mA; 0 for a phase of zero length
    e_mj: float
    received_at: Optional[datetime]
    cycle_count: Optional[int]
    rssi_dbm: Optional[int] = None

    @property
    def kept(self) -> bool:
        return self.reason == ""

    @property
    def delivered(self) -> bool:
        return self.received_at is not None

    def charge(self, phase: str) -> float:
        """mA s; the analyzer's I is charge over time, so I x t gives the charge back."""
        return self.i[phase] * self.t[phase]

    @property
    def duration_s(self) -> float:
        return (self.end_us - self.start_us) / 1e6

    @property
    def active_end_us(self) -> int:
        return self.start_us + round(sum(self.t[p] for p in ACTIVE_PHASES) * 1e6)


def _float(value: str) -> Optional[float]:
    return float(value) if value not in ("", None) else None


def load_cycles(final: Path, interval: int) -> list[CycleRow]:
    out = []
    with open(final / f"main_{interval}s_cycles.csv", encoding="utf8", newline="") as f:
        for r in csv.DictReader(f):
            t = {p: _float(r[f"t_{p}_s"]) for p in PHASES}
            complete = all(v is not None for v in t.values())
            stamp = r["status_received_at"]
            out.append(CycleRow(
                run=r["run"], index=int(r["index"]), reason=r["reason"],
                start_us=int(r["start_us"]), end_us=int(r["end_us"]),
                t=t if complete else {},
                i={p: _float(r[f"I_{p}_mA"]) or 0.0 for p in PHASES} if complete else {},
                e_mj=float(r["E_cycle_mJ"]),
                received_at=datetime.fromisoformat(stamp) if stamp else None,
                cycle_count=int(r["status_cycle_count"]) if r["status_cycle_count"] else None))
    return out


def load_metrics(path: Path) -> dict[str, dict[str, float]]:
    with open(path, encoding="utf8", newline="") as f:
        return {r["metric"]: {k: _float(v) for k, v in r.items()
                              if k not in ("metric", "unit", "data_source")}
                for r in csv.DictReader(f)}


@dataclass
class StatusRow:
    device: str
    received_at: datetime
    cycle_count: Optional[int]
    rssi_dbm: Optional[int]


def load_status(path: Path) -> list[StatusRow]:
    with open(path, encoding="utf8", newline="") as f:
        return [StatusRow(r["device"], datetime.fromisoformat(r["received_at"]),
                          int(r["cycle_count"]) if r["cycle_count"] else None,
                          int(r["wifi_rssi_dbm"]) if r["wifi_rssi_dbm"] else None)
                for r in csv.DictReader(f)]


def pair_rssi(cycles: list[CycleRow], status: list[StatusRow]) -> None:
    """The cycles CSV keeps received_at to whole seconds: match cycle_count, then time."""
    plant = [r for r in status if r.device == "plant"]
    for c in cycles:
        if not c.delivered:
            continue
        found = [r for r in plant if r.cycle_count == c.cycle_count
                 and abs((r.received_at - c.received_at).total_seconds()) < 2]
        if len(found) != 1:
            raise SystemExit(f"ERROR: {c.run} Cycle {c.index}: {len(found)} status rows match")
        c.rssi_dbm = found[0].rssi_dbm


def trace_edges(csv_path: Path) -> tuple[int, int]:
    """First and last t_us of a Run without reading its millions of lines."""
    with open(csv_path, "rb") as f:
        f.readline()
        first = record.parse_data_line(f.readline().decode("ascii", "replace").strip())
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 4096))
        tail = f.read().decode("ascii", "replace").splitlines()
    last = next(d for d in map(lambda s: record.parse_data_line(s.strip()), reversed(tail[1:]))
                if d is not None)
    return first[1], last[1]


# ---------------------------------------------------------------- numbers

@dataclass
class MainStats:
    interval: int
    cycles: list[CycleRow]
    metrics: dict[str, dict[str, float]]
    kept: list[CycleRow] = field(init=False)

    def __post_init__(self) -> None:
        self.kept = [c for c in self.cycles if c.kept]

    @property
    def e_mean(self) -> float:
        return mean(c.e_mj for c in self.kept)

    @property
    def e_sd(self) -> float:
        return stdev(c.e_mj for c in self.kept)

    def t_mean(self, phase: str) -> float:
        return mean(c.t[phase] for c in self.kept)

    def q_mean(self, phase: str) -> float:
        return mean(c.charge(phase) for c in self.kept)

    def i_phase(self, phase: str) -> float:
        """Charge over time across the kept Cycles (as summary.MainCondition.current_ma)."""
        return sum(c.charge(phase) for c in self.kept) / sum(c.t[phase] for c in self.kept)

    @property
    def q_active(self) -> float:
        return sum(self.q_mean(p) for p in ACTIVE_PHASES)

    @property
    def d_sleep_s(self) -> float:
        return self.t_mean("sleep") - self.interval

    @property
    def full_cycle_s(self) -> float:
        return mean(c.duration_s for c in self.kept)

    def model_mj(self, interval: float) -> float:
        """E_P(T) = V x [Q_active + I_sleep x (T + d)], as step7.py."""
        return V * (self.q_active + I_SLEEP_MA * (interval + self.d_sleep_s))


@dataclass
class BaseStats:
    interval: int
    summary: dict
    metrics: dict[str, dict[str, float]]

    @property
    def e_mean(self) -> float:
        return self.metrics["E_publication_mJ"]["cycle_mean"]

    @property
    def e_sd(self) -> float:
        return self.metrics["E_publication_mJ"]["cycle_sd"]

    @property
    def n(self) -> int:
        return int(self.metrics["E_publication_mJ"]["cycle_n"])

    @property
    def e_line_point(self) -> float:
        """step7: i_a_ma (charge over time) x V x T."""
        return self.summary["i_a_ma"] * V * self.interval


def baseline_line(base: dict[int, BaseStats]) -> tuple[float, float]:
    """a (mJ), b (mJ/s = mW) through the two measured conditions."""
    e1, e2 = base[60].e_line_point, base[300].e_line_point
    b = (e2 - e1) / (300 - 60)
    return e1 - b * 60, b


def break_even(fit: MainStats, a: float, b: float) -> float:
    sleep_power = I_SLEEP_MA * V
    main_fixed = fit.q_active * V + sleep_power * fit.d_sleep_s
    return (main_fixed - a) / (b - sleep_power)


def summary_shares(metrics: dict[str, dict[str, float]]) -> dict[str, float]:
    """V x mean I x mean t from the summary file, as the handoff's share check."""
    e = {p: V * metrics[f"I_{p}_mA"]["cycle_mean"] * metrics[f"t_{p}_s"]["cycle_mean"]
         for p in PHASES}
    total = sum(e.values())
    return {p: e[p] / total * 100 for p in PHASES}


def check_reference(main: dict[int, MainStats], base: dict[int, BaseStats],
                    step7: dict) -> list[tuple[str, float, float, float, bool]]:
    a, b = baseline_line(base)
    got = {}
    for T in INTERVALS:
        m, bA = main[T], base[T]
        got[f"main {T} s E_cycle mean (mJ)"] = m.e_mean
        got[f"main {T} s E_cycle SD (mJ)"] = m.e_sd
        got[f"main {T} s n"] = len(m.kept)
        got[f"baseline A {T} s E mean (mJ)"] = bA.e_mean
        got[f"baseline A {T} s E SD (mJ)"] = bA.e_sd
        got[f"baseline A {T} s n"] = bA.n
        got[f"R {T} s (%)"] = (1 - m.e_mean / bA.e_mean) * 100
        got[f"break-even, fit {T} s (s)"] = break_even(m, a, b)
        shares = summary_shares(m.metrics)
        for p in ("wifi", "sleep", "teardown"):
            got[f"share {p} {T} s (%)"] = shares[p]
    rows = []
    for key, (ref, tol) in REFERENCE.items():
        value = got[key]
        rows.append((key, ref, value, tol, abs(round(value, 6) - ref) <= tol + 1e-9))
    # The summary file and the cycles file must tell the same story.
    for T in INTERVALS:
        row = main[T].metrics["E_cycle_mJ"]
        for label, ours, theirs in (("mean", main[T].e_mean, row["cycle_mean"]),
                                    ("SD", main[T].e_sd, row["cycle_sd"])):
            rows.append((f"main {T} s E_cycle {label}: cycles CSV vs summary", theirs, ours,
                         1e-6, abs(ours - theirs) < 1e-6))
    for direction in step7["pairs"][0]["directions"]:
        T = int(direction["fit_interval_s"])
        ours = break_even(main[T], a, b)
        rows.append((f"break-even fit {T} s vs step7.json (s)", direction["break_even_s"], ours,
                     BREAK_EVEN_TOL_S, abs(ours - direction["break_even_s"]) <= BREAK_EVEN_TOL_S))
    return rows


def run_stats(values: list[float]) -> dict:
    return {"mean": mean(values) if values else None,
            "sd": stdev(values) if len(values) > 1 else None,
            "min": min(values) if values else None,
            "max": max(values) if values else None, "n": len(values)}


def compute_numbers(results: Path, data: Path) -> dict:
    final = results / "final"
    status = load_status(results / "status_rows.csv")
    main, base = {}, {}
    for T in INTERVALS:
        cyc = load_cycles(final, T)
        pair_rssi(cyc, status)
        main[T] = MainStats(T, cyc, load_metrics(final / f"main_{T}s.csv"))
        base[T] = BaseStats(T, json.loads((final / f"active-wifi_{T}s.json").read_text("utf8")),
                            load_metrics(final / f"active-wifi_{T}s.csv"))
    step7 = json.loads((final / "step7.json").read_text("utf8"))
    a, b = baseline_line(base)
    numbers: dict = {"V": V, "I_sleep_mA": I_SLEEP_MA,
                     "baseline_line": {"a_mJ": a, "b_mW": b, "b_over_V_mA": b / V},
                     "break_even_s": {f"fit_{T}s": break_even(main[T], a, b) for T in INTERVALS},
                     "conditions": {}}
    for T in INTERVALS:
        m, bA = main[T], base[T]
        p_main = m.e_mean / m.full_cycle_s
        p_base = bA.e_mean / T
        phases = {}
        for p in PHASES:
            e = m.q_mean(p) * V
            phases[p] = {"name": PHASE_PT[p], "t_s": m.t_mean(p), "I_mA": m.i_phase(p),
                         "E_mJ": e, "share_pct": e / m.e_mean * 100}
        cond = {
            "proposto": {
                "E_mJ": {"mean": m.e_mean, "sd_cycles": m.e_sd,
                         "sd_runs": m.metrics["E_cycle_mJ"]["run_sd"], "n": len(m.kept)},
                "P_mW": p_main, "I_eq_mA": p_main / V,
                "full_cycle_s": m.full_cycle_s,
                "sleep_s": m.t_mean("sleep"), "sleep_minus_nominal_s": m.d_sleep_s,
                "sleep_minus_nominal_pct": m.d_sleep_s / T * 100,
                "Q_active_mAs": m.q_active, "phases": phases,
                "summary_product_shares_pct": summary_shares(m.metrics),
            },
            "sempre_conectado": {
                "E_mJ": {"mean": bA.e_mean, "sd_cycles": bA.e_sd,
                         "sd_runs": bA.metrics["E_publication_mJ"]["run_sd"], "n": bA.n},
                "P_mW": p_base, "I_eq_mA": p_base / V, "I_A_mA": bA.summary["i_a_ma"],
            },
            "R_energy_pct": (1 - m.e_mean / bA.e_mean) * 100,
            "R_power_pct": (1 - p_main / p_base) * 100,
        }
        cond["delivery"] = delivery(m, bA, data, status)
        cond["sensitivity"] = sensitivity(m, bA)
        cond["slow_cycles"] = [{"run": c.run, "index": c.index, "t_wifi_s": c.t["wifi"],
                                "E_mJ": c.e_mj, "rssi_dbm": c.rssi_dbm}
                               for c in m.kept if c.t["wifi"] > SLOW_WIFI_S]
        cond["rssi"] = rssi(m, cond["delivery"]["sempre_conectado"]["runs"], status)
        cond["lost_cycles"] = [{"run": c.run, "index": c.index, "reason": c.reason,
                                "t_wifi_s": c.t.get("wifi"), "E_mJ": c.e_mj}
                               for c in m.cycles if c.reason != "incomplete" and not c.delivered]
        cond["sleep_floor"] = [{"run": stem,
                                "floor_mA": sum(c.charge("sleep") for c in rc)
                                / sum(c.t["sleep"] for c in rc),
                                "I_sleep_mA": I_SLEEP_MA}
                               for stem in MAIN_RUNS[T]
                               for rc in [[c for c in m.kept if c.run == stem]]]
        numbers["conditions"][f"{T}s"] = cond
    return {"numbers": numbers, "main": main, "base": base, "step7": step7}


def delivery(m: MainStats, bA: BaseStats, data: Path, status: list[StatusRow]) -> dict:
    main_runs = []
    for stem in MAIN_RUNS[m.interval]:
        complete = [c for c in m.cycles if c.run == stem and c.reason != "incomplete"]
        got = sum(c.delivered for c in complete)
        main_runs.append({"run": stem, "complete": len(complete), "received": got})
    base_runs = []
    rows = [r for r in status if r.device == "baseline-a"]
    for stem in BASE_RUNS[bA.interval]:
        run = runs.load_run(data / f"{stem}.csv")
        t_first, t_last = trace_edges(run.csv_path)
        whole = (t_last - t_first) // round(bA.interval * 1e6)
        t0 = run.start_utc + timedelta(microseconds=t_first)
        t_end = run.start_utc + timedelta(microseconds=t_last)
        in_windows = [r for r in rows if t0 <= r.received_at
                      <= t0 + timedelta(seconds=whole * bA.interval)]
        in_run = [r for r in rows if t0 <= r.received_at <= t_end]
        base_runs.append({"run": stem, "complete": whole, "received": len(in_windows),
                          "rows_in_run": len(in_run), "start_utc": t0.isoformat(),
                          "end_utc": t_end.isoformat()})

    def total(rs):
        c, g = sum(r["complete"] for r in rs), sum(r["received"] for r in rs)
        return {"complete": c, "received": g, "rate_pct": g / c * 100}

    for r in main_runs + base_runs:
        r["rate_pct"] = r["received"] / r["complete"] * 100
    return {"proposto": {"runs": main_runs, **total(main_runs)},
            "sempre_conectado": {"runs": base_runs, **total(base_runs)}}


def sensitivity(m: MainStats, bA: BaseStats) -> dict:
    """Charge every complete non-first Cycle to the publications that arrived."""
    used = [c for c in m.cycles if c.reason not in ("incomplete", "first_cycle")]
    arrived = [c for c in used if c.delivered]
    e = sum(c.e_mj for c in used) / len(arrived)
    return {"cycles": len(used), "arrived": len(arrived),
            "reasons": sorted({c.reason or "kept" for c in used}),
            "E_mJ_per_arrived": e, "R_pct": (1 - e / bA.e_mean) * 100}


def rssi(m: MainStats, base_runs: list[dict], status: list[StatusRow]) -> dict:
    out: dict = {"proposto": {"runs": []}, "sempre_conectado": {"runs": []}}
    all_main = []
    for stem in MAIN_RUNS[m.interval]:
        values = [c.rssi_dbm for c in m.cycles if c.run == stem and c.rssi_dbm is not None]
        all_main += values
        out["proposto"]["runs"].append({"run": stem, **run_stats(values)})
    out["proposto"]["all"] = run_stats(all_main)
    rows = [r for r in status if r.device == "baseline-a" and r.rssi_dbm is not None]
    all_base = []
    for br in base_runs:
        lo, hi = datetime.fromisoformat(br["start_utc"]), datetime.fromisoformat(br["end_utc"])
        values = [r.rssi_dbm for r in rows if lo <= r.received_at <= hi]
        all_base += values
        out["sempre_conectado"]["runs"].append({"run": br["run"], **run_stats(values)})
    out["sempre_conectado"]["all"] = run_stats(all_base)
    return out


# ---------------------------------------------------------------- figures

FIG_W_IN = 16 / 2.54
FS = 11          # axis labels and main annotations (thesis body text is 12 pt)
FS_SMALL = 10.5  # tick labels, legends, value labels and phase names
C_PROP = "#1b64be"       # Proposto: dark blue (luminance 0.13)
C_BASE = "#f4a06a"       # Sempre conectado: light orange fill (luminance 0.45) + hatch
C_BASE_LINE = "#b8520f"  # its line and marker edges, dark enough to read on white
HATCH_BASE = "////"
# Phases in cycle order, one blue ramp from dark to light (the proposed firmware's hue).
PHASE_COLOURS = {"boot": "#0e3d7e", "sensor": "#1757ac", "wifi": "#2370cd",
                 "teardown": "#6aabf1", "residual": "#9dc8f7", "sleep": "#d6e8fc"}
# Figure 1(b): alternating light greys under the blue trace, Deep-sleep as in panel (a).
ZOOM_SHADES = {"boot": "0.84", "sensor": "0.93", "wifi": "white", "teardown": "0.90",
               "residual": "0.70", "sleep": PHASE_COLOURS["sleep"]}
LABEL_PROP, LABEL_BASE = "Proposto", "Sempre conectado"


def _setup_matplotlib():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
        "font.size": FS, "axes.titlesize": FS, "axes.labelsize": FS,
        "legend.fontsize": FS_SMALL, "legend.title_fontsize": FS_SMALL,
        "xtick.labelsize": FS_SMALL, "ytick.labelsize": FS_SMALL,
        "pdf.fonttype": 42, "axes.unicode_minus": True, "hatch.linewidth": 0.6,
        "axes.linewidth": 0.6, "xtick.major.width": 0.6, "ytick.major.width": 0.6,
    })
    return plt


def _fmt(decimals):
    from matplotlib.ticker import FuncFormatter
    return FuncFormatter(lambda x, _pos: comma(x, decimals))


def _style(ax, grid_axis="y"):
    if grid_axis:
        ax.grid(axis=grid_axis, color="0.88", linewidth=0.5)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _save(fig, out: Path, stem: str) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / f"{stem}.{ext}" for ext in ("pdf", "png")]
    for path in paths:
        fig.savefig(path, dpi=300)
    return paths


def representative_cycle(m: MainStats) -> CycleRow:
    target = median(c.e_mj for c in m.kept)
    return min(m.kept, key=lambda c: abs(c.e_mj - target))


def load_cycle_trace(data: Path, cycle: CycleRow, margin_us: int = 500_000):
    """(t_s from the Cycle's rise, mA) for the Cycle plus a margin, via SampleReader."""
    import numpy as np
    run = runs.load_run(data / f"{cycle.run}.csv")
    lo, hi = cycle.start_us - margin_us, cycle.end_us + margin_us
    t, ma = [], []
    for t_us, value, _code, _missing in runs.SampleReader(run):
        if t_us < lo:
            continue
        if t_us > hi:
            break
        t.append(t_us)
        ma.append(value)
    return (np.array(t) - cycle.start_us) / 1e6, np.array(ma)


def fig_cycle(plt, m: MainStats, data: Path, out: Path) -> list[Path]:
    import numpy as np
    from matplotlib.ticker import MultipleLocator
    cycle = representative_cycle(m)
    t, ma = load_cycle_trace(data, cycle)
    edges = np.cumsum([0.0] + [cycle.t[p] for p in PHASES])  # s from the rise
    print(f"\nFigura ciclo-proposto: Run {cycle.run}, Cycle index {cycle.index}, "
          f"E_cycle {comma(cycle.e_mj, 1)} mJ (median of {len(m.kept)} kept 60 s Cycles "
          f"{comma(median(c.e_mj for c in m.kept), 1)} mJ), duration {comma(cycle.duration_s, 2)} s, "
          f"RSSI {cycle.rssi_dbm} dBm")
    for p, a, b in zip(PHASES, edges, edges[1:]):
        print(f"  {PHASE_PT[p]:14s} {comma(a, 4)} -> {comma(b, 4)} s  "
              f"({comma((b - a) * 1000, 1)} ms, {comma(cycle.i[p], 2)} mA)")

    fig, (ax_a, ax_b) = plt.subplots(2, 1, figsize=(FIG_W_IN, 13 / 2.54), layout="constrained",
                                     gridspec_kw={"height_ratios": [1, 1.45]})
    fig.get_layout_engine().set(h_pad=0.08)

    # (a) the whole Cycle, 100 ms means
    whole = (t >= 0) & (t < edges[-1])
    idx = np.floor(t[whole] / 0.1).astype(int)
    means = np.bincount(idx, weights=ma[whole]) / np.bincount(idx)
    centres = (np.arange(means.size) + 0.5) * 0.1
    sleep_a, sleep_b = edges[len(ACTIVE_PHASES)], edges[-1]
    ax_a.axvspan(sleep_a, sleep_b, color=PHASE_COLOURS["sleep"], lw=0, zorder=0)
    ax_a.plot(centres, means, color=C_PROP, lw=0.8)
    ax_a.set_xlim(0, edges[-1])
    top_a = 150
    ax_a.set_ylim(0, top_a)
    mode = ax_a.text((sleep_a + sleep_b) / 2, top_a * 0.55, PHASE_PT["sleep"], ha="right",
                     va="baseline", fontsize=FS, fontstyle="italic")
    ax_a.annotate(f" ({comma(sleep_b - sleep_a, 1)} s)", xy=(1, 0), xycoords=mode,
                  ha="left", va="bottom", fontsize=FS)
    ax_a.annotate("Parte ativa,\nampliada em (b)", xy=(sleep_a, top_a * 0.75),
                  xytext=(sleep_a + 4, top_a * 0.8), fontsize=FS_SMALL, va="center",
                  arrowprops={"arrowstyle": "-", "lw": 0.6, "color": "0.3"})
    ax_a.xaxis.set_major_locator(MultipleLocator(10))
    ax_a.xaxis.set_major_formatter(_fmt(0))
    ax_a.yaxis.set_major_locator(MultipleLocator(50))
    ax_a.yaxis.set_major_formatter(_fmt(0))
    ax_a.set_xlabel("Tempo desde o início do ciclo (s), médias de 100 ms")
    ax_a.set_ylabel("Corrente (mA)")
    _style(ax_a)
    print(f"  (a) largest 100 ms mean {comma(means.max(), 1)} mA (y axis to {top_a} mA)")

    # (b) the active part, every sample
    x0, x1 = -0.1, sleep_a + 0.35
    win = (t >= x0) & (t <= x1)
    cap = 200
    for p, a, b in zip(PHASES, edges, edges[1:]):
        ax_b.axvspan(a, min(b, x1), color=ZOOM_SHADES[p], lw=0, zorder=0)
    for a in edges[1:len(ACTIVE_PHASES) + 1]:
        ax_b.axvline(a, color="0.35", lw=0.5, zorder=1)
    ax_b.plot(t[win], ma[win], color=C_PROP, lw=0.45, zorder=2)
    ax_b.set_xlim(x0, x1)
    ax_b.set_ylim(0, cap)
    # Labels above the axes in two rows; the narrow stretches get a leader to their middle.
    # (text x in data units, row 0 low / 1 high, leader?) - Deep-sleep sits inside the plot.
    place = {"boot": (0.33, 1, True), "sensor": (0.95, 0, True), "wifi": (None, 0, False),
             "teardown": (4.95, 0, False), "residual": (5.42, 1, True)}
    for p, a, b in zip(PHASES, edges, edges[1:]):
        mid = (a + b) / 2
        if p == "sleep":
            ax_b.text((a + x1) / 2, cap * 0.55, PHASE_PT[p], ha="center", va="center",
                      rotation=90, fontsize=FS_SMALL, fontstyle="italic")
            continue
        lx, row, leader = place[p]
        y_text = cap * (1.03 + 0.13 * row)
        ax_b.annotate(PHASE_PT[p], xy=(mid, cap), xytext=(lx if lx is not None else mid, y_text),
                      ha="center", va="bottom", fontsize=FS_SMALL, annotation_clip=False,
                      arrowprops={"arrowstyle": "-", "lw": 0.5, "color": "0.3", "shrinkA": 0,
                                  "shrinkB": 0} if leader else None)
    ax_b.xaxis.set_major_locator(MultipleLocator(0.5))
    ax_b.xaxis.set_major_formatter(_fmt(1))
    ax_b.yaxis.set_major_locator(MultipleLocator(50))
    ax_b.yaxis.set_major_formatter(_fmt(0))
    ax_b.set_xlabel("Tempo desde o início do ciclo (s), amostras de 0,5 ms")
    ax_b.set_ylabel("Corrente (mA)")
    _style(ax_b, grid_axis=None)
    for ax, letter in ((ax_a, "(a)"), (ax_b, "(b)")):
        # Above the axes' top-left corner, clear of the top y tick label.
        ax.annotate(letter, xy=(0, 1), xycoords="axes fraction", xytext=(-40, 8),
                    textcoords="offset points", fontsize=FS, ha="left", va="bottom")

    active = (t >= 0) & (t < sleep_a)
    j = int(np.argmax(np.where(active, ma, -np.inf)))
    over = int(((ma > cap) & win).sum())
    print(f"  (b) y axis capped at {cap} mA; true peak {comma(ma[j], 1)} mA at "
          f"{comma(t[j], 3)} s (in {PHASE_PT[PHASES[int(np.searchsorted(edges, t[j]) - 1)]]}); "
          f"{over} samples above the cap")
    for p, a, b in zip(ACTIVE_PHASES, edges, edges[1:]):
        sel = (t > a) & (t <= b)
        print(f"     peak in {PHASE_PT[p]:14s} {comma(ma[sel].max(), 1)} mA")
    paths = _save(fig, out, "ciclo-proposto")
    plt.close(fig)
    return paths


def fig_energy(plt, main, base, out: Path) -> list[Path]:
    import numpy as np
    fig, ax = plt.subplots(figsize=(FIG_W_IN, 9 / 2.54), layout="constrained")
    x = np.arange(len(INTERVALS))
    w = 0.34
    e_p = [main[T].e_mean / 1000 for T in INTERVALS]
    s_p = [main[T].e_sd / 1000 for T in INTERVALS]
    e_b = [base[T].e_mean / 1000 for T in INTERVALS]
    s_b = [base[T].e_sd / 1000 for T in INTERVALS]
    err = {"elinewidth": 0.8, "capsize": 3, "capthick": 0.8, "ecolor": "black"}
    ax.bar(x - w / 2 - 0.01, e_p, w, yerr=s_p, color=C_PROP, edgecolor="black", lw=0.6,
           label=LABEL_PROP, error_kw=err)
    ax.bar(x + w / 2 + 0.01, e_b, w, yerr=s_b, color=C_BASE, edgecolor="black", lw=0.6,
           hatch=HATCH_BASE, label=LABEL_BASE, error_kw=err)
    top = 70
    for k, T in enumerate(INTERVALS):
        for dx, e, s in ((-w / 2 - 0.01, e_p[k], s_p[k]), (w / 2 + 0.01, e_b[k], s_b[k])):
            ax.annotate(f"{comma(e, 2)} J", xy=(x[k] + dx, e + s), xytext=(0, 3),
                        textcoords="offset points", ha="center", va="bottom", fontsize=FS_SMALL)
        r = (1 - main[T].e_mean / base[T].e_mean) * 100
        ax.annotate(f"R = {comma(r, 1)} %", xy=(x[k], max(e_b[k] + s_b[k], e_p[k] + s_p[k])),
                    xytext=(0, 20), textcoords="offset points", ha="center", va="bottom",
                    fontsize=FS)
    ax.set_xticks(x, [f"{T} s" for T in INTERVALS])
    ax.set_xlabel("Intervalo de publicação")
    ax.set_ylabel("Energia por publicação (J)")
    ax.set_ylim(0, top)
    ax.yaxis.set_major_formatter(_fmt(0))
    ax.set_xlim(-0.6, len(INTERVALS) - 0.4)
    ax.legend(loc="upper left", frameon=False)
    _style(ax)
    print("\nFigura energia-publicacao: bars = mean, error bars = SD over Cycles (Proposto) "
          "or intervals (Sempre conectado)")
    for k, T in enumerate(INTERVALS):
        print(f"  {T} s: Proposto {comma(e_p[k], 3)} ± {comma(s_p[k], 3)} J "
              f"(n = {len(main[T].kept)}), Sempre conectado {comma(e_b[k], 3)} ± "
              f"{comma(s_b[k], 3)} J (n = {base[T].n})")
    paths = _save(fig, out, "energia-publicacao")
    plt.close(fig)
    return paths


def fig_breakdown(plt, main, out: Path) -> list[Path]:
    from matplotlib.patches import Patch
    fig, ax = plt.subplots(figsize=(FIG_W_IN, 8.5 / 2.54), layout="constrained")
    rows = list(reversed(INTERVALS))  # 60 s on top
    small = {}
    print("\nFigura decomposicao-ciclo: energy per phase, proposed firmware (mean charge x V)")
    for y, T in enumerate(rows):
        m = main[T]
        left = 0.0
        print(f"  {T} s (E_cycle {comma(m.e_mean, 1)} mJ):")
        for p in PHASES:
            e = m.q_mean(p) * V
            share = e / m.e_mean * 100
            print(f"    {PHASE_PT[p]:14s} {comma(e, 1):>8s} mJ  {comma(share, 2):>6s} %")
            ax.barh(y, share, left=left, height=0.55, color=PHASE_COLOURS[p],
                    edgecolor="white", lw=0.8)
            if share >= 2:
                mid = left + share / 2
                dark = p in ("boot", "sensor", "wifi")
                if share >= 6:
                    ax.text(mid, y, f"{comma(share, 1)} %", ha="center", va="center",
                            fontsize=FS_SMALL, color="white" if dark else "black")
                else:  # too narrow for the text: label it just above the bar
                    ax.annotate(f"{comma(share, 1)} %", xy=(mid, y + 0.28),
                                xytext=(mid, y + 0.42), ha="center", va="bottom", fontsize=FS_SMALL,
                                arrowprops={"arrowstyle": "-", "lw": 0.5, "color": "0.3",
                                            "shrinkA": 0, "shrinkB": 0})
            else:
                small.setdefault(p, {})[T] = share
            left += share
    ax.set_yticks(range(len(rows)), [f"{T} s" for T in rows])
    ax.set_ylim(-0.5, len(rows) - 0.25)
    ax.set_xlim(0, 100)
    ax.xaxis.set_major_formatter(_fmt(0))
    ax.set_xlabel("Parcela da energia do ciclo (%)")
    ax.set_ylabel("Intervalo")
    labels = []
    for p in PHASES:
        if p in small and len(small[p]) == len(INTERVALS):
            vals = " / ".join(comma(small[p][T], 1) for T in INTERVALS)
            labels.append(f"{PHASE_PT[p]} ({vals} %)")
        else:
            labels.append(PHASE_PT[p])
    handles = [Patch(facecolor=PHASE_COLOURS[p], edgecolor="0.5", lw=0.4) for p in PHASES]
    legend = fig.legend(handles, labels, loc="outside lower center", ncol=3, frameon=False,
                        handlelength=1.4, columnspacing=1.2,
                        title="Entre parênteses: parcela em 60 s / 300 s")
    for phase, text in zip(PHASES, legend.get_texts()):
        if phase in ITALIC_PHASES:
            text.set_fontstyle("italic")
    _style(ax, grid_axis=None)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    print("  segments under 2 % are unlabelled on the bars; the legend gives them as "
          "60 s / 300 s")
    paths = _save(fig, out, "decomposicao-ciclo")
    plt.close(fig)
    return paths


def fig_interval(plt, main, base, numbers, out: Path) -> list[Path]:
    import numpy as np
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    a, b = baseline_line(base)
    T = np.logspace(0, 3, 400)
    e60 = np.array([main[60].model_mj(x) for x in T])
    e300 = np.array([main[300].model_mj(x) for x in T])
    rel = np.max(np.abs(e300 - e60) / e60) * 100
    fig, ax = plt.subplots(figsize=(FIG_W_IN, 9 / 2.54), layout="constrained")
    ax.plot(T, e60 / 1000, color=C_PROP, lw=1.4, label=f"{LABEL_PROP} (modelo)")
    draw_300 = rel > 3
    if draw_300:
        ax.plot(T, e300 / 1000, color=C_PROP, lw=1.0, ls=(0, (1, 1.5)),
                label=f"{LABEL_PROP} (modelo, ajuste em 300 s)")
    ax.plot(T, (a + b * T) / 1000, color=C_BASE_LINE, lw=1.4, ls=(0, (5, 2.5)),
            label=f"{LABEL_BASE} (reta)")
    for Tm in INTERVALS:
        ax.errorbar(Tm, main[Tm].e_mean / 1000, yerr=main[Tm].e_sd / 1000, fmt="o", ms=5.5,
                    mfc=C_PROP, mec="black", mew=0.6, ecolor="black", elinewidth=0.8,
                    capsize=2.5, zorder=4,
                    label=f"{LABEL_PROP} (medido)" if Tm == 60 else None)
        ax.errorbar(Tm, base[Tm].e_mean / 1000, yerr=base[Tm].e_sd / 1000, fmt="s", ms=5.5,
                    mfc=C_BASE, mec=C_BASE_LINE, mew=0.9, ecolor="black", elinewidth=0.8,
                    capsize=2.5, zorder=4,
                    label=f"{LABEL_BASE} (medido)" if Tm == 60 else None)
    t_star = numbers["break_even_s"]["fit_60s"]
    ax.axvline(t_star, color="0.25", lw=0.8, ls=(0, (4, 3)))
    ax.text(t_star * 1.08, 0.13, f"T* ≈ {comma(t_star, 1)} s", fontsize=FS, va="bottom")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(1, 1000)
    ax.set_ylim(0.1, 300)
    log_fmt = FuncFormatter(lambda v, _p: comma(v, 1 if v < 1 else 0))
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(LogLocator(base=10))
        axis.set_major_formatter(log_fmt)
        axis.set_minor_locator(LogLocator(base=10, subs=np.arange(2, 10)))
        axis.set_minor_formatter(NullFormatter())
    ax.set_xlabel("Intervalo de publicação configurado, T (s)")
    ax.set_ylabel("Energia por publicação (J)")
    ax.grid(which="major", color="0.88", lw=0.5)
    ax.legend(loc="lower right", frameon=False)  # clear of the T* line and every point
    _style(ax, grid_axis=None)
    m60 = main[60]
    print("\nFigura energia-intervalo:")
    print(f"  Proposto model, fit 60 s: Q_active {comma(m60.q_active, 2)} mA s "
          f"({comma(m60.q_active * V, 1)} mJ), d = {comma(m60.d_sleep_s, 3)} s, "
          f"I_sleep {comma(I_SLEEP_MA, 3)} mA")
    print(f"  fit 300 s: Q_active {comma(main[300].q_active, 2)} mA s, "
          f"d = {comma(main[300].d_sleep_s, 3)} s; largest difference from the 60 s fit over "
          f"1-1000 s: {comma(rel, 2)} % -> "
          + ("drawn as a dotted line" if draw_300 else "not drawn, the two curves overlap"))
    print(f"  Sempre conectado line: a = {comma(a, 1)} mJ, b = {comma(b, 2)} mW, "
          f"b / 5 V = {comma(b / V, 3)} mA")
    print(f"  break-even T* = {comma(t_star, 3)} s (fit 60 s), "
          f"{comma(numbers['break_even_s']['fit_300s'], 3)} s (fit 300 s); step7.json agrees")
    print("  x is the configured interval; the proposed firmware's real period is T plus the "
          f"active part and d (60 s: {comma(m60.full_cycle_s, 2)} s per Cycle)")
    paths = _save(fig, out, "energia-intervalo")
    plt.close(fig)
    return paths


def fig_rssi(plt, main, out: Path) -> list[Path]:
    fig, ax = plt.subplots(figsize=(FIG_W_IN, 8.5 / 2.54), layout="constrained")
    styles = {60: {"marker": "o", "mfc": C_PROP, "mec": "white", "mew": 0.5, "ms": 5},
              300: {"marker": "s", "mfc": "none", "mec": "black", "mew": 0.8, "ms": 5}}
    print("\nFigura rede-rssi: t_wifi vs RSSI, kept Cycles of the proposed firmware")
    for T in INTERVALS:
        kept = main[T].kept
        x = [c.rssi_dbm for c in kept]
        y = [c.t["wifi"] for c in kept]
        ax.plot(x, y, ls="none", label=f"T = {T} s", **styles[T])
        print(f"  {T} s: {len(kept)} points, RSSI {min(x)} to {max(x)} dBm, "
              f"t_wifi {comma(min(y), 3)} to {comma(max(y), 3)} s")
        for stem in MAIN_RUNS[T]:
            missing = [c for c in main[T].cycles
                       if c.run == stem and c.reason != "incomplete" and not c.delivered]
            print(f"    {stem}: {len(missing)} complete Cycles without a status row"
                  + "".join(f"; index {c.index} ({c.reason}) t_wifi {comma(c.t['wifi'], 3)} s"
                            for c in missing))
    from matplotlib.ticker import MultipleLocator
    ax.set_xlabel("RSSI (dBm)")
    ax.set_ylabel("Duração da fase de rede (s)")
    ax.xaxis.set_major_locator(MultipleLocator(5))
    ax.xaxis.set_major_formatter(_fmt(0))
    ax.yaxis.set_major_formatter(_fmt(1))
    ax.grid(color="0.88", lw=0.5)
    ax.legend(loc="upper right", frameon=False)
    _style(ax, grid_axis=None)
    paths = _save(fig, out, "rede-rssi")
    plt.close(fig)
    return paths


# ---------------------------------------------------------------- numbers file

def _short(stem: str) -> str:
    """Corrida label for the text: r1 -> Corrida 1, with the date for traceability."""
    return f"Corrida {stem[-1]} ({stem[:15]})"


def write_markdown(numbers: dict, path: Path) -> None:
    c = comma
    L = ["# Capítulo 6: números da campanha", "",
         "Gerado por `tools/plots/plot_campaign_results.py` a partir de "
         "`C:\\zw\\thesis-results\\final` (análise final, PR #35). V = 5 V; "
         f"I_DS (static-sleep, 07/12) = {c(I_SLEEP_MA, 3)} mA. "
         "DP = desvio-padrão; \"entre ciclos\" é sobre os Ciclos (ou intervalos) mantidos, "
         "\"entre corridas\" é sobre as médias das três Corridas.", ""]
    line = numbers["baseline_line"]
    L += ["## Energia por publicação e potência média", "",
          "| Condição | E média (mJ) | DP entre ciclos | DP entre corridas | n | P̄ (mW) | P̄ / 5 V (mA) |",
          "|---|---|---|---|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        for fw, name in (("proposto", "Proposto"), ("sempre_conectado", "Sempre conectado")):
            d = cond[fw]
            e = d["E_mJ"]
            L.append(f"| {name}, {key[:-1]} s | {c(e['mean'], 1, True)} | {c(e['sd_cycles'], 1, True)} | "
                     f"{c(e['sd_runs'], 1, True)} | {e['n']} | {c(d['P_mW'], 2)} | {c(d['I_eq_mA'], 3)} |")
    L += ["", "| Intervalo | R por energia | R por potência média |", "|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        L.append(f"| {key[:-1]} s | {c(cond['R_energy_pct'], 1)} % | {c(cond['R_power_pct'], 1)} % |")
    L += ["", "P̄ do proposto = E_ciclo / duração média do ciclo completo; "
          "P̄ do sempre conectado = E / T.", ""]

    L += ["## Firmware proposto: fases do ciclo", ""]
    for key, cond in numbers["conditions"].items():
        p = cond["proposto"]
        L += [f"### T = {key[:-1]} s", "",
              "| Fase | t médio (s) | I (mA) | E (mJ) | Parcela |", "|---|---|---|---|---|"]
        for name, ph in p["phases"].items():
            L.append(f"| {md_phase(name)} | {c(ph['t_s'], 4)} | {c(ph['I_mA'], 2)} | "
                     f"{c(ph['E_mJ'], 1, True)} | {c(ph['share_pct'], 2)} % |")
        L += ["", f"- Q_ativo (Inicialização a Residual): {c(p['Q_active_mAs'], 2)} mA·s "
                  f"({c(p['Q_active_mAs'] * V, 1, True)} mJ)",
              f"- Duração média do ciclo completo: {c(p['full_cycle_s'], 3)} s",
              f"- Período em modo *Deep-sleep* medido: {c(p['sleep_s'], 3)} s contra {key[:-1]} s nominais "
              f"({c(p['sleep_minus_nominal_s'], 3)} s; {c(p['sleep_minus_nominal_pct'], 2)} %)",
              "- I é carga sobre tempo em todos os Ciclos mantidos; E = carga média × V, "
              "de modo que as seis energias somam E_ciclo. Parcelas por V · Ī · t̄ do resumo: "
              + ", ".join(f"{md_phase(k)} {c(v, 1)} %"
                          for k, v in p["summary_product_shares_pct"].items()), ""]

    L += ["## Reta do sempre conectado e ponto de equilíbrio", "",
          f"- E_A(T) = a + b·T, com a = {c(line['a_mJ'], 1)} mJ e b = {c(line['b_mW'], 2)} mW "
          f"(b / 5 V = {c(line['b_over_V_mA'], 3)} mA)",
          f"- T* = {c(numbers['break_even_s']['fit_60s'], 2)} s (ajuste em 60 s); "
          f"{c(numbers['break_even_s']['fit_300s'], 2)} s (ajuste em 300 s)", ""]

    L += ["## Entrega", "",
          "Ciclos (ou intervalos) completos no traço, incluindo o primeiro; publicações recebidas "
          "pelo logger.", "",
          "| Condição | Corrida | Completos | Recebidas | Taxa |", "|---|---|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        for fw, name in (("proposto", "Proposto"), ("sempre_conectado", "Sempre conectado")):
            d = cond["delivery"][fw]
            for r in d["runs"]:
                L.append(f"| {name}, {key[:-1]} s | {_short(r['run'])} | {r['complete']} | "
                         f"{r['received']} | {c(r['rate_pct'], 1)} % |")
            L.append(f"| **{name}, {key[:-1]} s** | **total** | **{d['complete']}** | "
                     f"**{d['received']}** | **{c(d['rate_pct'], 1)} %** |")
    L += [""]
    for key, cond in numbers["conditions"].items():
        lost = cond["lost_cycles"]
        if lost:
            L.append(f"Ciclos sem publicação, {key[:-1]} s: " + "; ".join(
                f"{_short(x['run'])} índice {x['index']} ({x['reason']}, t_rede "
                f"{c(x['t_wifi_s'], 3)} s, {c(x['E_mJ'], 1, True)} mJ)" for x in lost))
            L.append("")

    L += ["## Sensibilidade à perda", "",
          "Energia de todos os Ciclos completos que não são o primeiro (mantidos, `lost` e "
          "`sample_gap`) dividida pelo número deles cuja publicação chegou.", "",
          "| Intervalo | Ciclos | Chegaram | E por publicação entregue (mJ) | R |",
          "|---|---|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        s = cond["sensitivity"]
        L.append(f"| {key[:-1]} s | {s['cycles']} | {s['arrived']} | "
                 f"{c(s['E_mJ_per_arrived'], 1, True)} | {c(s['R_pct'], 1)} % |")
    L += [""]

    L += ["## Ciclos lentos", "", f"Ciclos mantidos com t_rede acima de {c(SLOW_WIFI_S, 1)} s.", ""]
    for key, cond in numbers["conditions"].items():
        slow = cond["slow_cycles"]
        L.append(f"- {key[:-1]} s: {len(slow)}" + ("" if not slow else ": " + "; ".join(
            f"{_short(x['run'])} índice {x['index']}, t_rede {c(x['t_wifi_s'], 3)} s, "
            f"{c(x['E_mJ'], 1, True)} mJ, RSSI {c(x['rssi_dbm'], 0)} dBm" for x in slow)))
    L += [""]

    L += ["## RSSI (dBm)", "",
          "Proposto: linhas `status` pareadas com os Ciclos da Corrida (todos os que publicaram). "
          "Sempre conectado: linhas `baseline-a` recebidas no intervalo de tempo da Corrida.", "",
          "| Condição | Corrida | Média | DP | Mín. | Máx. | n |", "|---|---|---|---|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        for fw, name in (("proposto", "Proposto"), ("sempre_conectado", "Sempre conectado")):
            d = cond["rssi"][fw]
            for r in d["runs"] + [{**d["all"], "run": None}]:
                label = _short(r["run"]) if r["run"] else "**todas**"
                L.append(f"| {name}, {key[:-1]} s | {label} | {c(r['mean'], 1)} | "
                         f"{c(r['sd'], 1)} | {c(r['min'], 0)} | {c(r['max'], 0)} | {r['n']} |")
    L += [""]

    L += ["## Patamar do modo *Deep-sleep* no firmware proposto", "",
          f"Corrente média no modo *Deep-sleep* nos Ciclos mantidos de cada Corrida, contra I_DS = "
          f"{c(I_SLEEP_MA, 3)} mA.", "", "| Intervalo | Corrida | Patamar (mA) | Diferença (mA) |",
          "|---|---|---|---|"]
    for key, cond in numbers["conditions"].items():
        for r in cond["sleep_floor"]:
            L.append(f"| {key[:-1]} s | {_short(r['run'])} | {c(r['floor_mA'], 3)} | "
                     f"{c(r['floor_mA'] - I_SLEEP_MA, 3)} |")
    L += [""]
    path.write_text("\n".join(L), encoding="utf8", newline="\n")


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Chapter 6 figures and numbers (#29).")
    p.add_argument("--results", type=Path, default=Path(r"C:\zw\thesis-results"))
    p.add_argument("--data", type=Path, default=Path(r"C:\zw\bench-data"))
    p.add_argument("--out", type=Path, default=Path(r"C:\zw\thesis-results\figures"))
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    r = compute_numbers(args.results, args.data)
    main_s, base_s, numbers = r["main"], r["base"], r["numbers"]
    print("Reference table (handoff), tolerance = half the last printed digit")
    rows = check_reference(main_s, base_s, r["step7"])
    for key, ref, got, tol, ok in rows:
        print(f"  {'ok  ' if ok else 'FAIL'} {key:55s} ref {ref:<12.6g} got {got:<14.6f} ±{tol:g}")
    failed = [row for row in rows if not row[4]]
    for T in INTERVALS:
        d = numbers["conditions"][f"{T}s"]["delivery"]
        for fw in ("proposto", "sempre_conectado"):
            want = EXPECTED_DELIVERY.get((fw, T), (d[fw]["complete"], d[fw]["complete"]))
            ok = (d[fw]["received"], d[fw]["complete"]) == want
            print(f"  {'ok  ' if ok else 'FAIL'} delivery {fw} {T} s: {d[fw]['received']}/"
                  f"{d[fw]['complete']} (expected {want[0]}/{want[1]})")
            if not ok:
                failed.append(("delivery", fw, T))
    s = numbers["conditions"]["300s"]["sensitivity"]
    print(f"  {'ok  ' if round(s['E_mJ_per_arrived']) == EXPECTED_SENSITIVITY_300[0] else 'WARN'} "
          f"sensitivity 300 s: {comma(s['E_mJ_per_arrived'], 1)} mJ, R {comma(s['R_pct'], 1)} % "
          f"(handoff ≈ {EXPECTED_SENSITIVITY_300[0]} mJ, {comma(EXPECTED_SENSITIVITY_300[1], 1)} %)")
    if failed:
        print(f"ERROR: {len(failed)} reference checks failed; nothing drawn", file=sys.stderr)
        return 1

    plt = _setup_matplotlib()
    outputs = []
    outputs += fig_cycle(plt, main_s[60], args.data, args.out)
    outputs += fig_energy(plt, main_s, base_s, args.out)
    outputs += fig_breakdown(plt, main_s, args.out)
    outputs += fig_interval(plt, main_s, base_s, numbers, args.out)
    outputs += fig_rssi(plt, main_s, args.out)

    json_path = args.out / "cap6-numeros.json"
    with open(json_path, "w", encoding="utf8", newline="\n") as f:
        json.dump(numbers, f, indent=2, ensure_ascii=False)
        f.write("\n")
    md_path = args.out / "cap6-numeros.md"
    write_markdown(numbers, md_path)
    print()
    for path in outputs + [json_path, md_path]:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
