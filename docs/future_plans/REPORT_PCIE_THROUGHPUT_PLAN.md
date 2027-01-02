# Report Tab — PCIe TX/RX Throughput — Implementation Plan

**Branch:** `feat/report-pcie-throughput` (off `main` @ `ef2701f`, created 2027-01-02)
**Status:** implemented on branch — awaiting review (not merged)
**Predecessor:** `docs/future_plans/GPU_PCIE_THROUGHPUT_PLAN.md` (schema 1.23) — it
explicitly deferred "Reports tab" (line 373, "Out of scope"), this plan is that follow-up.
**Scope:** show per-GPU PCIe TX/RX throughput (average + max) in the Report tab's per-GPU
table for the 24h / 7d / 30d ranges. No schema change, no agent change, no new query.

---

## 0. Decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Where | Per-GPU table, two new rows right after **Memory Clock**: `PCIe TX Throughput`, `PCIe RX Throughput`, reusing the existing **Average / Max** columns. |
| 2 | Unit | **MB/s** (`kbs_to_mbs`, KB/s ÷ 1024) — same unit and filter as the Live Metrics line. Stored values stay KB/s. |
| 3 | Average | **Time-weighted** mean across observed sample intervals, not the plain `Avg()` used by the other rows. Reason: §2 — the 1-min / 15-min / 1-hour tier mix makes a plain mean weight the newest day ~17× too heavily. |
| 4 | Max | Highest stored sample. 24h = instantaneous 1-min peak; 7d/30d = highest bucket average (15-min / 1-hour) — the tooltip says so instead of implying an instantaneous peak. |
| 5 | Data source | The existing `gpu_raw` scan (`views.py` Query 1a). Two fields added to `.values()`; **no new DB query**. |
| 6 | Completeness | Add `tx_throughput` / `rx_throughput` to `gpu_coverage_fields` so the GPU Data Completeness table shows 0.00% for pre-1.23 agents and the `—` row is explained. |
| 7 | Not doing | No MAD/IQR/outlier rows (see §5), no new chart (Charts tab already has both), no system-wide total (summing per-GPU link rates is not a physical quantity), no CSV export. |
| 11 | Percentiles | **Added in a second pass** — P50/P95/P99 rows for both metrics in the GPU Percentiles table, MB/s via `kbs_to_mbs`. See §5. |
| 8 | Range behaviour | Same rows for 24h / 7d / 30d; no range-conditional hide (the report already shows compacted values for the longer ranges). |
| 9 | i18n | 6 new English strings in `i18n/ui_strings.tsv` (2 row labels, 2 throughput tooltips, 2 completeness tooltips); the labels are reused by the completeness table. Rebuild `.po`/`.mo`. |
| 10 | Defense | `tests/test_pcie_throughput_defense.py` gains the report-tab guard; `tests/test_report_pcie_throughput.py` covers the weighted average, the 7d/30d tier rows and the NULL path (`manage.py test` is blocked here: role lacks CREATEDB). |

---

## 1. Current report values (verified on `main` @ `ef2701f`)

> Line numbers below refer to `main` @ `ef2701f`. On the branch, `views.py` shifts by ~+35 lines
> (the helper is inserted at L216) and the template by ~+14 lines (two rows).

`_build_report_context()` (`gpu_monitor/dashboard/views.py` L996–1883) builds one context from
10 queries; per-GPU aggregates come from Query 1b, a single
`.values('gpu_index', 'model').annotate(Avg/Max …)` over `GPUMetric` (L1068–1094).

| Report section | Context keys | Aggregation |
|---|---|---|
| Per-GPU table (temp, util, mem controller, power, VRAM, fan, core/mem clock, 2 cooling indices) | `*_avg`, `*_max` | SQL `Avg()` / `Max()` over every `GPUMetric` row in the window |
| Level/derived per-GPU rows (underutilization, thermal slope, temp exceedance, coverage, completeness, P50/P95/P99, MAD/IQR) | `underutilization_duration_minutes`, `thermal_degradation_slope_c_per_day`, `temperature_*`, `telemetry_*`, `*_p50/p95/p99`, `gpu_robust_stats` | Python over `gpu_raw` |
| CPU / memory / system | `cpu_*`, `mem_*`, `swap_*`, `total_system_power_w_*`, `power_total_kwh` | one `snap_agg` (`Avg`/`Max`) |
| Disk / Network | `disk_*`, `net_*` | SQL `Max` / `Sum` |

Facts that matter for this change:

| Fact | Evidence |
|---|---|
| PCIe throughput is already stored per GPU, `PositiveIntegerField` KB/s | `metrics_app/models.py` L147–148 |
| Compaction averages it per bucket (rate, never sum) | `compact_data.py` L74–77 `'tx_throughput': 'avg'`, E099 check |
| 24h is raw 1-min; 1–7d is 15-min; 7–31d is 1-hour buckets | `compact_data.py` L43–48 |
| `gpu_raw` already fetches 13 per-GPU columns in the window | `views.py` L1037–1046 |
| MB/s formatter already exists and is used by Live Metrics | `gpu_filters.py` L308–325 `kbs_to_mbs`, `_metrics_cards.html` L652–653 |
| Per-field completeness is driven by `gpu_coverage_fields` | `views.py` L1051–1064, `_telemetry_coverage_stats` L294 |
| Report rows are lazy-loaded HTMX, cached 55s per rig+range+language | `views.py` L909–920 |
| No report-tab test exists today | `gpu_monitor/dashboard/tests.py` has no report case |

## 2. Measured data (local DB, 2027-01-02)

Row counts and values per retention tier over the last 40 days:

| tier | rows | rows with tx | tx avg | tx max | rx avg | rx max |
|---|---|---|---|---|---|---|
| 0–1d raw | 701 | 700 | 232 MB/s | 1 167 MB/s | 369 MB/s | 3 542 MB/s |
| 1–7d tier2 (15m) | 2 796 | 2 003 | 181 MB/s | 672 MB/s | 618 MB/s | 1 502 MB/s |
| 7–31d tier3 (1h) | 642 | 642 | 180 MB/s | 232 MB/s | 616 MB/s | 747 MB/s |

Two findings that shape the design:

1. **Plain `Avg()` is biased in the long ranges.** For one GPU, a 30d window holds
   ~1 440 raw rows (1 day) + 576 tier-2 rows (6 days) + 552 tier-3 rows (23 days): 56% of the
   rows represent 3% of the elapsed time. Measured on this DB: plain mean 191.3 MB/s vs
   time-weighted 180.8 MB/s → **+5.5%** for tx. That is why decision 3 uses a weighted mean
   (the existing rows keep their current semantics; not touched here).
2. **793 of 2 796 tier-2 rows have `tx/rx = NULL`** — data written by agents before schema
   1.23. So the empty state is "old agent", not "GPU unsupported", which is exactly what the
   completeness rows make visible.

## 3. Implementation

### 3.1 `gpu_monitor/dashboard/views.py`

1. Add module-level helper next to `_percentile_stats`:

```python
def _time_weighted_mean(rows, field, end_time=None, max_weight_seconds=3600.0):
    """Mean of a rate series weighted by the interval each sample represents.

    The Report mixes 1-minute (0–1d), 15-minute (1–7d) and 1-hour (7–31d) rows in the
    same window. A plain AVG would weight the newest day by its row count, not by its
    duration. Each row is weighted by the gap to the next sample for that GPU, capped at
    one hour (same convention as telemetry coverage / active GPU-hours), and the last row
    by the gap to ``end_time``. Returns None when no sample carries a value.
    """
```
   Loop: skip rows with a `None` value, skip non-positive gaps, accumulate `sum(v * w) / sum(w)`.

2. `gpu_raw` `.values(...)` (L1039–1044): add `'tx_throughput', 'rx_throughput'`.

3. `gpu_coverage_fields` (L1051–1054): add `'tx_throughput', 'rx_throughput'`.

4. In the "add derived metrics to each GPU device" loop (L1556–1583), for each device:

```python
rows = sorted(gpu_rows_by_index.get(idx, []), key=lambda row: row['timestamp'])
device['gpu_tx_throughput_avg'] = _time_weighted_mean(rows, 'tx_throughput', now)
device['gpu_rx_throughput_avg'] = _time_weighted_mean(rows, 'rx_throughput', now)
device['gpu_tx_throughput_max'] = max(
    (row['tx_throughput'] for row in rows if row['tx_throughput'] is not None), default=None)
device['gpu_rx_throughput_max'] = max(
    (row['rx_throughput'] for row in rows if row['rx_throughput'] is not None), default=None)
```

   `gpu_rows_by_index` is built at L1055–1057 (same rows as the coverage loop), so this adds
   no query and no second scan. Values stay in **KB/s**; conversion happens in the template.
   Do **not** add these to `gpu_agg` — an ORM `Avg()` there would be the biased plain mean.

### 3.2 `gpu_monitor/templates/dashboard/_report_table.html`

Two rows in the per-GPU table after `Memory Clock` (L103–107), before `</tbody>`:

```html
<tr class="border-b border-gray-700/50">
    <td class="py-1.5 pr-3" title="{% translate "…tx tooltip…" %}">{% translate "PCIe TX Throughput" %}</td>
    <td class="text-right py-1.5 px-2">{{ gpu.gpu_tx_throughput_avg|kbs_to_mbs }} MB/s</td>
    <td class="text-right py-1.5 px-2">{{ gpu.gpu_tx_throughput_max|kbs_to_mbs }} MB/s</td>
</tr>
```

Same for RX. `kbs_to_mbs` already returns `—` for `None`, so pre-1.23 rigs degrade cleanly.
Two more rows in the GPU Data Completeness table (L190–197) bound to
`gpu.telemetry_tx_throughput_completeness_pct` / `..._rx_throughput_...`.

Tooltip split (so the column headers stay truthful):
- TX: "Average and maximum PCIe throughput transmitted by the GPU over the PCIe link during the selected period. The average is time-weighted across sample intervals, so 1-minute, 15-minute and 1-hour data contribute by duration rather than row count. For 7d/30d the maximum is the highest 15-minute or 1-hour average, not an instantaneous peak."
- RX: same with "received by the GPU".

### 3.3 `i18n/ui_strings.tsv` + catalogs

New rows (next free ids, `approved` after the user's wording review):

| en | context | pl | de | ru |
|---|---|---|---|---|
| `PCIe TX Throughput` | `_report_table.html row label` | `Przepustowość TX PCIe` | `PCIe-TX-Durchsatz` | `Пропускная способность PCIe TX` |
| `PCIe RX Throughput` | `_report_table.html row label` | `Przepustowość RX PCIe` | `PCIe-RX-Durchsatz` | `Пропускная способность PCIe RX` |
| TX tooltip | `_report_table.html tooltip` | | | |
| RX tooltip | `_report_table.html tooltip` | | | |

Terminology follows the existing rows 0989/0990 ("GPU PCIe TX/RX Throughput" chart titles).

```
python3 scripts/i18n_build_po.py && python3 scripts/i18n_catalog.py check \
  && python3 scripts/i18n_catalog.py compile \
  && /opt/gpu_monitor/venv/bin/python scripts/i18n_audit_coverage.py
```

### 3.4 Tests

| File | Case |
|---|---|
| `tests/test_report_pcie_throughput.py` (new, standalone) | 1) `_time_weighted_mean` unit checks (interval weighting, NULL skip, 1h gap cap, zero kept). 2) 24h report context exposes `gpu_tx_throughput_avg/max` + completeness keys. 3) 7d window with 1-hour raw + 6 days of 15-min buckets returns ~6.8 KB/s (duration-weighted) where a row-count mean would be ~94 KB/s. 4) NULL throughput → `None` / 0.00% completeness. 5) template/source guards. 6) percentiles: `tx_throughput_p50/p95/p99` values (linear interpolation on 2 samples), `None` for RX and for NULL throughput. |
| `tests/test_pcie_throughput_defense.py` (items 11–12) | Blocks the regression class: report rows present with `kbs_to_mbs`, both fields in `gpu_coverage_fields` and in `gpu_percentile_fields`, P50/P95/P99 cells in MB/s, the robust-loop skip guard, and **no `Avg('tx_throughput')` anywhere in `views.py`** (tier-bias guard). |

`manage.py test` cannot create a test DB here (role lacks CREATEDB — recorded in the 1.23 plan too), so the
DB assertions live in the standalone script that seeds a throwaway rig and deletes it. Both scripts pass:

```
set -a; . /opt/gpu_monitor/.env; set +a
/opt/gpu_monitor/venv/bin/python tests/test_report_pcie_throughput.py
/opt/gpu_monitor/venv/bin/python tests/test_pcie_throughput_defense.py
```

### 3.5 Docs (doc-code sync)

- `docs/GPU_Rig_Monitoring_Architecture.md`: Report section (L975) list gains PCIe TX/RX
  throughput; append the change under the schema-1.23 changelog (no new schema) or the
  next changelog entry, and note the weighted-average choice.
- This plan: status → implemented; the deferred item in `GPU_PCIE_THROUGHPUT_PLAN.md`
  (line 373) is now covered by this plan.

## 4. Files touched

| File | Change |
|---|---|
| `gpu_monitor/dashboard/views.py` | helper + 2 raw columns + 2 percentile fields + 2 coverage fields + 4 device keys + robust-loop skip |
| `gpu_monitor/templates/dashboard/_report_table.html` | 2 per-GPU rows + 2 percentile rows + 2 completeness rows |
| `i18n/ui_strings.tsv`, `gpu_monitor/locale/*/LC_MESSAGES/*.po|.mo` | 8 strings (2 labels, 2 completeness tooltips, 2 throughput tooltips, 2 percentile tooltips) + rebuild |
| `tests/test_report_pcie_throughput.py` (new), `tests/test_pcie_throughput_defense.py` | coverage |
| `docs/GPU_Rig_Monitoring_Architecture.md`, this file | docs |

## 5. Follow-up: GPU Percentiles (P50/P95/P99)

Added after the first review round (same branch, second commit). Both metrics are now in
`gpu_percentile_fields`, so `_percentile_stats()` produces `tx_throughput_p50/p95/p99` and
`rx_throughput_p50/p95/p99` from the same `gpu_raw` scan and the report renders two more rows in
the **GPU Percentiles** table.

Implementation notes:

- The robust-statistics loop used to look up every percentile field in
  `gpu_robust_metric_labels`; throughput is **percentile-only**, so the loop now has an explicit
  `if field not in gpu_robust_metric_labels: continue` guard (without it, adding a percentile-only
  field raises `KeyError`).
- Values are stored in KB/s and printed with `kbs_to_mbs` (MB/s), like the average/max rows.
- Pre-1.23 agents: all three percentiles are `None` → three `—` cells (guarded, no `— MB/s`).

**Why no MAD/IQR/outlier rows for throughput** (`_robust_distribution_stats`, 24h only):

| Edge case | Effect |
|---|---|
| Idle link: most samples are 0 | Median = 0 and MAD = 0 (same for IQR = 0) |
| MAD = 0 and IQR = 0 fallback in `_robust_distribution_stats` | Every non-zero sample "differs from the median" → flagged as a candidate outlier |
| Result | A rig that is idle 90% of the day reports ~100% of its busy samples as "outliers" — the number is an artifact of the zero-inflated distribution, not a hardware signal |
| 7d/30d | MAD/IQR are already disabled for compacted bucket averages, so the row would be mostly `—` anyway |

Percentiles are still meaningful for such a series (P50 = 0 tells you the link is idle more than
half the time, P99 shows the burst rate), which is why they were added and MAD/IQR was not.

**Caveat stated in the row tooltip:** percentiles are computed over the samples *stored* in the
window — 1-minute rows for 24h, 15-minute bucket averages for 1d-7d and 1-hour bucket averages for
7d-31d — so the 7d/30d P95/P99 describe the distribution of bucket averages, not of instantaneous
peaks.

## 6. Edge cases

| Case | Behaviour |
|---|---|
| Pre-1.23 agent (NULL throughput) | avg/max `None` → `—`; completeness 0.00% |
| vGPU / unsupported counter | same as above |
| Single sample in window | avg = that sample (weight = gap to `end_time`), max = it |
| Sparse/offline rig | gaps capped at 1 h; no time is invented beyond the last sample |
| All samples 0 (idle link) | `0.0 MB/s` (row shows 0, not `—`) |
| Values < 1024 KB/s | `kbs_to_mbs` truncates → `0.0 MB/s`; documented limitation of the existing filter (unchanged) |
| 30d range with mixed tiers | weighted avg; max = highest bucket average, stated in the tooltip |
| Cache | same 55 s per rig+range+language key; no change |
