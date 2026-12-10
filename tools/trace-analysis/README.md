# Trace analysis

Turns recorded `Run`s into the thesis energy numbers: the per-phase breakdown of `main`'s `Cycle`s, energy per `Cycle`, baseline A's energy per publication, and the Step 7 model validation. Specs: main firmware Measurement Procedure Steps 4–7, active-wifi Bench step 5. Decision: [ADR-0009](../../docs/adr/0009-thesis-scope-cut.md).

Native Windows Python 3.10 or later, standard library only. It imports the parser and the mA conversion from `tools/ina219-reader/host/record.py`.

```powershell
python tools/trace-analysis/analyze.py C:\zw\bench-data\<run>.csv [more Runs...] --out C:\zw\thesis-results\final --status-csv C:\zw\thesis-results\status_rows.csv --i-sleep-ma <I_sleep>
```

`--i-sleep-ma` is the `static-sleep` multimeter value. Pass only the Runs of the campaign, by name: every `main` and `active-wifi` Run given is averaged into its condition, so a glob such as `*_main_*` would also take in rejected and diagnostic recordings. Each Run needs its sidecar, recorded with `--read-interval-s`, in the Trace configuration. Anything else is skipped and listed with its reason.

Exit status: 0 done, 1 Step 7 failed (files are still written), 2 nothing could be analysed.

## Output

| File | Content |
|---|---|
| `<app>_<interval>s.csv` | mean, standard deviation and n over Cycles (or intervals) and over Runs |
| `<app>_<interval>s.json` | the same, plus the Runs used, their warnings, the thresholds and every excluded Cycle |
| `main_<interval>s_cycles.csv` | every Cycle with its status and, with `--status-csv`, its logger row and the `t_sensor`/`t_wifi` differences |
| `step7.json` | prediction, error, sleep floor and break-even, in both directions |
| `report.json` | files skipped and why |

Times are in s, currents in mA, energies in mJ, with V = 5 V. Every summary carries a `data_source` of `recorded` or `synthetic`.

Each Run in a summary's JSON lists what was lost: `malformed_lines` and `garbled_lines` in the CSV, `seq_missing`, the recorder's own `recorder_malformed_lines`, `recorder_overflows` and `recorder_i2c_errors` from the sidecar (lines it could not parse never reach the CSV), and with `--status-csv` the lost Cycles or publications. A `main` Run also has a `logger_check`: the largest `t_sensor` and `t_wifi` difference over its kept Cycles.

## The logger's status rows

`--status-csv` takes the logger's `status` rows, exported once for the campaign's time. It needs the columns `device`, `received_at` (UTC, ISO 8601) and `cycle_count`; `t_sensor_ms`, `t_wifi_ms` and `wake_reason` are used when present. Read-only, from the backend VM:

```sql
SELECT device, received_at, wake_reason, t_sensor_ms, t_wifi_ms, t_sleep_ms, cycle_count, wifi_rssi_dbm
FROM status WHERE device IN ('plant', 'baseline-a') AND received_at >= '<start UTC>' AND received_at < '<end UTC>'
ORDER BY received_at;
```

The sidecar's `start_time` is taken as this PC's local time, so run the analysis on the PC that recorded the Runs, or in its time zone. A row is matched to a `main` Cycle when it was received between the Cycle's rise and the end of its active part, with 3 s of slack either side; among several, the closest `t_wifi_ms` wins. Without `--status-csv`, or when a Run has no rows in its time, lost Cycles are not checked and the Run carries a warning.

## How a trace is read

- **Conversion.** Each Run uses the `R_eff` and session offset in its sidecar ([ADR-0008](../../docs/adr/0008-offset-corrected-least-squares-calibration.md)). A Run with no session zero, or an `R_eff` that differs from `calibration.json`, carries a warning.
- **Damaged lines.** A line the Reader's USB link ran together with the next one can still parse, with a `t_us` or `seq` far ahead of the line after it. Such a line, and one behind the line before it, is dropped and counted in `garbled_lines`; its sample counts as missing and the next sample covers its time.
- **Integration.** Each sample describes the time since the previous read ([ADR-0007](../../docs/adr/0007-reader-records-raw-gap-free-samples.md)). A phase's current is its charge over its duration, so the phase energies sum to `E_cycle` exactly.
- **Cycle.** From one rise out of the sleep floor to the next. A rise is a crossing of `--rise-threshold-ma` (default 10 mA). Unmarked bursts under 10 ms are spikes on the floor, and quiet stretches under 1 s are dips inside the awake part.
- **Phases.** `boot` runs from the rise to the first `01`. `sensor`, `wifi` and `teardown` are the `01`, `10` and `11` codes. `residual` runs from the end of `11` to the sleep floor. `sleep` runs from there to the next rise.
- **Pairing with `status`.** A Cycle here carries the Sleep that follows its active phase. `status.t_sleep_ms` is the armed length of the Sleep before the wake, so compare it with the previous row's measured `t_sleep_s` and expect the RTC's error between them. `t_sensor` and `t_wifi` match the same row. `approx_wall_time` is the sidecar's host start time plus the Cycle's `start_us`, good enough to find the row.

A Cycle is left out of the statistics, and listed with its reason, when it is:

| Reason | Meaning |
|---|---|
| `first_cycle` | the first complete Cycle of a Run |
| `incomplete` | its rise or its closing rise is not in the recording |
| `unexpected_sequence` | its codes are anything other than `00 → 01 → 10 → 11 → 00` |
| `lost` | with `--status-csv`: no logger row for its publication (lost-Cycle rule: `E_cycle` covers successful Cycles only, and lost Cycles are reported) |
| `sample_gap` | a hole of more than 5 ms in the samples |
| `sleep_off_interval` | `t_sleep` is off the Run's median by more than 100 ms or five robust standard deviations, whichever is larger, or more than 10 % from `read_interval_s`, as when a soil alert cuts it short |
| `after_interrupted_sleep` | the Cycle woken by that early wake |

The trace cannot name a wake reason. A soil alert that fires within that tolerance of the timer looks like a timer wake, so keep the soil probe away from its threshold during a timer campaign and check `wake_reason` in the logger's `status` rows.

Baseline A uses whole publication intervals from its first sample. The first interval, a partial last one and any interval with a hole over 5 ms are left out. With `--status-csv`, so is an interval that should hold a publication the logger never got (`lost_publication`): a missing one is expected one interval after the row before it, and the interval holding that time, give or take 3 s, is left out.

## Step 7

For each direction, the active phases (boot through residual) are fitted at one interval and the energy at the other is predicted as `(Q_active + I_sleep × t_sleep) × V`. `I_sleep` comes from `static-sleep`, and `t_sleep` is the mean measured at the target interval, reported next to the nominal one.

- **Pass tolerance: 5 %** (`--step7-tolerance-pct`). The specs set none; this value was decided on 2026-11-23, before any campaign Run was recorded.
- **Residual.** The prediction includes the `residual` stretch as a sixth term (decided 2026-11-23). ADR-0009's Energy model has five and leaves this stretch unmodelled, but the measured `E_cycle` contains it, so leaving it out would bias the error. The thesis describes the six-term model.
- **Sleep floor.** `main`'s measured floor is reported next to `I_sleep`, with the share of the measured energy the difference moves. It is flagged when they differ by more than one INA219 LSB, the agreement the `static-sleep` procedure asks for.
- **Break-even.** The interval where `main`'s energy per Cycle equals baseline A's per publication appears only inside a direction, next to its error, and is withheld unless both directions pass. Baseline A's energy is the straight line `a + b × T` through its two measured conditions, because each publication has a fixed cost on top of the idle current.

## Tests

```powershell
python -m unittest discover -s tools/trace-analysis
```

The tests build synthetic traces in temporary directories (`synth.py`). Their results are not measurements.
