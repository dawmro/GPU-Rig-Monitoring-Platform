# GPU PCIe TX/RX Throughput — Implementation Plan

**Branch:** `feat/gpu-pcie-throughput` (off `main` @ `90865b3`, created 2027-01-01)
**Status:** approved 2027-01-01 — ready to implement
**Scope:** collect PCIe TX/RX throughput (KB/s) per GPU in both agents, serialize it, store it (last-value snapshot + time-series), show it in Live Metrics, and chart it per GPU.

---

## 0. Decisions (approved by user)

| # | Decision | Choice |
|---|---|---|
| 1 | Schema bump placement | Commit 1 keeps agents at `1.22` (additive payload keys, safe to deploy alone). Commit 2 adds `1.23` to the serializer whitelist **and** flips `__schema_version__` in both agents atomically. |
| 2 | Field type | `PositiveIntegerField(null=True, blank=True)` with the **existing `'avg'`** agg mode (no new agg type, no `_build_compaction_query` change). Rounding at compaction is PostgreSQL's own `AVG(int) → int` assignment cast, already used by `gpu_core_clock_mhz` / `gpu_mem_clock_mhz` / `mem_used_mb`. |
| 3 | Charts | **Two separate charts**: `chartGpuTxThroughput`, `chartGpuRxThroughput`, each with one dataset per GPU. |
| 4 | Live Metrics | **Dedicated line** under the existing `Mem: / Power: / PCIe:` row, label `TX / RX`, unit **MB/s** = `KB/s ÷ 1024` (NVML value is KB/s, **not** bytes/s). Inline would not fit on mobile. |

---

## 1. Source of truth: NVML

```python
tx_throughput = pynvml.nvmlDeviceGetPcieThroughput(handle, pynvml.NVML_PCIE_UTIL_TX_BYTES)
rx_throughput = pynvml.nvmlDeviceGetPcieThroughput(handle, pynvml.NVML_PCIE_UTIL_RX_BYTES)
```

Verified from NVIDIA docs (`nvmlDeviceGetPcieThroughput` + `cuda.bindings.nvml.PcieUtilCounter`):

| Property | Value |
|---|---|
| Return unit | **KB/s** (unsigned int) |
| Semantics | byte counter sampled over a **20 ms** interval → **instantaneous rate** |
| Counters | `NVML_PCIE_UTIL_TX_BYTES = 0`, `NVML_PCIE_UTIL_RX_BYTES = 1` |
| Support | Maxwell or newer; **not supported on vGPU** → `NVML_ERROR_NOT_SUPPORTED` |
| Aggregation consequence | rate, **not** cumulative → **average per bucket, never sum** |

Because it is a spot sample (not an average over the minute), single-minute values are noisy; the 1-min series is stored as-is and compaction/charting smooth it with `AVG`.

---

## 2. Current implementation (verified)

### Agents (parity confirmed; `agent/run.py` vs `agent_windows/run.py` are structurally identical)

| Item | Linux `agent/run.py` | Windows `agent_windows/run.py` |
|---|---|---|
| Per-GPU collector | `collect_single_gpu(index)` — line 967 | same, ~line 1063 |
| Guarded NVML helper | `_nvml_call(pynvml, 'fn', handle, *args, gpu_index=…)` → value or `None` (line 952) | same |
| PCIe block (gen/width only, **no throughput**) | lines 1025–1042 | lines 1121–1138 |
| Return dict (`'pcie_current_gen' … 'pcie_max_width'`) | lines ~1290–1318 | lines ~1390–1414 |
| Payload assembly | `collect_gpus()` result → `payload['gpus']` **verbatim** (line 2720) | same |
| `__version__` / `__schema_version__` | `1.17.15` / `1.22` | `1.18.0-win` / `1.22` |

No `pcie_throughput` / `PcieThroughput` / `pcie_util` symbol exists anywhere in `*.py`, `*.js`, `*.html` — greenfield.

### Server pipeline (touch points, in dependency order)

```
agent payload['gpus'][]                (tx_throughput, rx_throughput)
  → metrics_app/serializers.py          GPUMetric row defaults + LatestSnapshot JSON arrays
  → metrics_app/models.py               GPUMetric fields + LatestSnapshot arrays (+ migration 0065)
  → compact_data.py COMPACT_TABLES      GPUMetric agg_fields  ← else silently dropped at tier-2/3
  → metrics_app/views.py ChartDataView  GPU_METRICS  → /chart/
  → static/js/chart-registry.js         chart ids → loadChartMultiGpu
  → templates/dashboard/rig_detail.html _chart_card.html includes
  → dashboard/views.py _build_gpu_metrics() → templates/dashboard/_metrics_cards.html (Live Metrics)
```

Facts confirmed while reading the code:

- `compact_data.py`: `COMPACT_TABLES[0]['table'] == 'metrics_gpumetric'`, `agg_fields` at lines 54–74, `static_fields` 75–80. `_build_compaction_query()` (line 330) maps agg modes `avg|sum|max|min|last|avg_elementwise` to SQL; **unknown modes are silently skipped** (no `else`) — a field missing from `agg_fields` is never inserted, which is exactly the tier-2/3 data-loss bug class.
- `_build_compaction_query` already special-cases a type: `has_active_job` (`MAX(CAST(has_active_job AS INTEGER))`) with `CAST(... AS BOOLEAN)` when the temp table is read back (line 281). That precedent is **not** needed for throughput — see §4.1.1.
- `GPUMetric` column types today (live DB `information_schema`): `gpu_core_clock_mhz`, `gpu_mem_clock_mhz`, `mem_used_mb` = `integer` (compacted with `'avg'`); `gpu_util_pct`, `power_draw_w` = `double precision` (also `'avg'`).
- `ChartDataView.GPU_METRICS` at views.py lines 251–265; `SUM_METRICS` at 286–292; `Avg()` per bucket via `_read_prebucketed()` (line 586). Unknown metric → HTTP 400 (line 523).
- `chart-registry.js` entries are `{id, loader: (uuid, range, options) => Loaders.loadChartMultiGpu(id, metric, uuid, range, unit, options)}` (lines 22–130). `chart-runtime.js` auto-discovers registry ids present in the DOM → **no JS change beyond the registry**.
- `rig_detail.html` GPU chart cards at lines ~200–227, pattern:
  ```django
  {% translate "VRAM Bandwidth Saturation Index" as t_chartGpuVramSat %}
  {% include "partials/_chart_card.html" with canvas_id="chartGpuVramSat" title=t_chartGpuVramSat %}
  ```
- `_metrics_cards.html` GPU meta row at ~line 638 (`Mem: / Power: / PCIe:`); HTMX live refresh re-renders this partial.
- `dashboard/views.py::_build_gpu_metrics()` (~line 370) reads `_json_get(snapshot.<array>_json, i)`.
- i18n: TSV `i18n/ui_strings.tsv` is the source of truth (986 po entries), `TX` (0375) and `RX` (0376) already exist and are approved; build with `python3 scripts/i18n_build_po.py && python3 scripts/i18n_catalog.py check && python3 scripts/i18n_catalog.py compile` (`.mo` committed).
- latest migration: `0064_convert_cpu_freq_per_core_to_int.py` → new migration is **`0065`**.
- Highest system check id: `metrics_app.E097` → new checks are **E098 / E099**.
- No `pcie_throughput` in `SUM_METRICS`; `GPU charts (11)` comment in `chart-registry.js` line 19.

---

## 3. Commit 1 — `feat(agent): collect GPU PCIe TX/RX throughput`

**Files:** `agent/run.py`, `agent_windows/run.py`

1. In `collect_single_gpu()`, immediately after the `pcie_max_width` `_nvml_call` block (Linux ~1042 / Windows ~1138):

```python
        # PCIe throughput in KB/s (NVML samples a byte counter over 20 ms,
        # so this is an instantaneous rate, averaged downstream — never summed).
        # Each counter fails independently; vGPU/MIG returns None.
        tx_throughput = _nvml_call(
            pynvml, 'nvmlDeviceGetPcieThroughput', handle,
            getattr(pynvml, 'NVML_PCIE_UTIL_TX_BYTES', 0), gpu_index=index,
        )
        rx_throughput = _nvml_call(
            pynvml, 'nvmlDeviceGetPcieThroughput', handle,
            getattr(pynvml, 'NVML_PCIE_UTIL_RX_BYTES', 1), gpu_index=index,
        )
```

`getattr(..., default)` protects older `nvidia-ml-py` builds that lack the enum constants (matches the existing `NVML_CLOCK_*` pattern).

2. Returned per-GPU dict (Linux ~1318 / Windows ~1414), after `'pcie_max_width'`:

```python
            # NEW: PCIe throughput, KB/s (schema 1.23)
            'tx_throughput': tx_throughput,
            'rx_throughput': rx_throughput,
```

No unit conversion — NVML already returns KB/s.

3. Versions:
   - Linux `__version__` `1.17.15` → **`1.18.0`** (new collector = MINOR, per `references/agent-version-bumping.md`).
   - Windows `__version__` `1.18.0-win` → **`1.18.1-win`** (PATCH; minor already aligned).
   - **`__schema_version__` stays `'1.22'`** in this commit.

**Why safe to deploy alone:** the server ignores unknown keys inside each `gpus[]` dict (`serializer` reads named keys via `.get`), and the schema version is unchanged → no ingest 400.

---

## 4. Commit 2 — `feat(metrics): persist GPU PCIe TX/RX throughput (schema 1.23)`

**Files:** `gpu_monitor/metrics_app/models.py`, `gpu_monitor/metrics_app/migrations/0065_gpumetric_pcie_throughput.py`, `gpu_monitor/metrics_app/serializers.py`, `gpu_monitor/metrics_app/management/commands/compact_data.py`, `gpu_monitor/metrics_app/checks.py`, `agent/run.py`, `agent_windows/run.py` (schema constant only), `tests/test_pcie_throughput_defense.py` (new).

### 4.1 Models

`GPUMetric` (next to `pcie_max_width`):

```python
    # PCIe throughput, KB/s (schema 1.23) — raw NVML unsigned int.
    # Integer column, averaged with the existing 'avg' agg mode; PostgreSQL
    # rounds AVG(int) into the integer column on INSERT (same mechanism as
    # gpu_core_clock_mhz / gpu_mem_clock_mhz / mem_used_mb).
    tx_throughput = models.PositiveIntegerField(null=True, blank=True)
    rx_throughput = models.PositiveIntegerField(null=True, blank=True)
```

`LatestSnapshot` (next to `gpu_pcie_gen_json`, singular naming per existing convention):

```python
    gpu_tx_throughput_json = models.JSONField(default=list, blank=True)  # [1200, 0]
    gpu_rx_throughput_json = models.JSONField(default=list, blank=True)
```

### 4.1.1 Why `PositiveIntegerField` (field-type comparison)

Both options cost the same number of edits (2 model lines, 2 `AddField`, 2 `agg_fields` entries — **no** new compaction branch in either case, because `'avg'` already handles both types). The tie-break is consistency with how the rest of `GPUMetric` handles hardware counters.

| | `PositiveIntegerField` + `'avg'` (chosen) | `FloatField` + `'avg'` |
|---|---|---|
| Value origin | NVML returns **unsigned int** KB/s | same |
| Existing precedent in `GPUMetric` | `gpu_core_clock_mhz`, `gpu_mem_clock_mhz`, `mem_used_mb` — NVML-int counters, `integer` column, `'avg'` in `COMPACT_TABLES` | `gpu_util_pct`, `power_draw_w`, `mem_util_pct` — percentages/W derived values, `double precision` |
| Compaction | `AVG(int)` → integer column, Postgres rounds (≤ 0.5 KB/s error = 0.0005 MB/s) | stores full-precision mean, e.g. `1500.5` |
| Chart buckets | `ChartDataView` still does `Avg()` over rows at query time → fractional means appear on charts exactly as they already do for clocks/memory | same |
| Stored row | `1500` (int, 4 bytes) | `1500.0` (double, 8 bytes) |
| Storage impact | 8 bytes less per row on the highest-row-count table (per GPU per minute, 31-day retention) | — |
| Confusion risk | none: it is literally the same treatment as the other integer NVML counters; E099 pins the pairing so nobody later "fixes" it to float | implies fractional KB/s matters, which at this scale it does not |

`FloatField` would only win if exact sub-KB/s means had to be preserved in tier-2/3 rows — irrelevant at KB/s magnitude. Chosen: `PositiveIntegerField` + plain `'avg'`, **no `avg_int` agg mode and no `_build_compaction_query` change** (that was over-engineering in the first draft of this plan).

### 4.2 Migration `0065_gpumetric_pcie_throughput.py`

`AddField` × 2 on `GPUMetric` (`null=True`) + `AddField` × 2 on `LatestSnapshot` (`default=list`). Nullable / defaulted → `ALTER TABLE ... ADD COLUMN` without table rewrite; existing rows get `NULL` / `[]`.

### 4.3 Serializer (`metrics_app/serializers.py`)

- Per-GPU `GPUMetric` defaults, after `'pcie_max_width': gpu.get('pcie_max_width'),`:

```python
                        # NEW: PCIe throughput KB/s (schema 1.23)
                        'tx_throughput': gpu.get('tx_throughput'),
                        'rx_throughput': gpu.get('rx_throughput'),
```

- Initialize near `gpu_pcie_max_width = []` (line ~300):

```python
            gpu_tx_throughput = []
            gpu_rx_throughput = []
```

- Append inside the per-GPU loop next to `gpu_pcie_max_width.append(...)` (line ~371):

```python
                gpu_tx_throughput.append(gpu.get('tx_throughput'))
                gpu_rx_throughput.append(gpu.get('rx_throughput'))
```

  Plain `.get` (no `or None`) so an idle GPU's `0` is preserved; `None` is appended for old agents so list positions stay aligned with `gpu_index`.

- `LatestSnapshot` defaults, next to `'gpu_pcie_gen_json': gpu_pcie_gen,` (line ~692):

```python
                'gpu_tx_throughput_json': gpu_tx_throughput,
                'gpu_rx_throughput_json': gpu_rx_throughput,
```

- `validate_schema_version`: add `'1.23'` to the accepted list (keep all older versions).

- Both agents: `__schema_version__ = '1.22'` → **`'1.23'`** (same commit, so acceptance and sender flip together).

### 4.4 Compaction (`compact_data.py`) — mandatory, or data is lost at tier-2/3

1. `COMPACT_TABLES[0]['agg_fields']` (after `'fan_adjusted_cooling_response': 'avg',`):

```python
            # NEW: PCIe throughput (KB/s, int column) — rounded by the integer
            # column's AVG assignment cast, same as gpu_core_clock_mhz/mem_used_mb.
            'tx_throughput': 'avg',
            'rx_throughput': 'avg',
```

2. **No change to `_build_compaction_query()`** — `'avg'` already emits `AVG({f}) AS {f}` and the target column is `integer`. Verified against the live dev Postgres:

```
CREATE TEMP TABLE t(i integer);
INSERT INTO t SELECT avg(x) FROM (VALUES (1),(2)) v(x);     -- 1.5 → stored 2
INSERT INTO t SELECT avg(x) FROM (VALUES (100),(101)) v(x); -- 100.5 → stored 101
```

So PostgreSQL rounds half away from zero on the numeric→int assignment cast, no error, no explicit cast branch (this is the same thing `gpu_core_clock_mhz`, `gpu_mem_clock_mhz` and `mem_used_mb` already do in production).

`regular_agg_fields` includes every mode `!= 'avg_elementwise'`, so the fields flow into `raw_data`, the aggregated CTE, the temp table and the final INSERT with no other change.

### 4.5 Defense: system checks (`metrics_app/checks.py`) — `E098`, `E099`

Model them on the existing per-field checks (e.g. lines 640–700) so `manage.py check` guards the whole pipeline:

- **E098 — GPU PCIe throughput pipeline** (error if any missing): `GPUMetric.tx_throughput` + `GPUMetric.rx_throughput`, `LatestSnapshot.gpu_tx_throughput_json` + `gpu_rx_throughput_json`, serializer contains `'tx_throughput'`/`'rx_throughput'` GPUMetric defaults and both LatestSnapshot keys, `ChartDataView.GPU_METRICS` contains `gpu_tx_throughput`/`gpu_rx_throughput`, `chart-registry.js` contains `chartGpuTxThroughput`/`chartGpuRxThroughput`.
- **E099 — GPU PCIe throughput compaction**: `compact_data` `metrics_gpumetric` `agg_fields` has both fields with value **`'avg'`** (not `'last'`, not `'sum'`), and both model fields are `PositiveIntegerField` (documents the int-column/rounding expectation so nobody later "fixes" them to `FloatField` or `avg_elementwise`).

- Test file `tests/test_pcie_throughput_defense.py` (same shape as `tests/test_compaction_bool_max_defense.py`): asserts the two `agg_fields` entries, asserts neither metric is in `SUM_METRICS`, asserts `GPU_METRICS` mapping, asserts serializer/mapping via a stubbed payload dict.

---

## 5. Commit 3 — `feat(dashboard): show GPU PCIe throughput in Live Metrics`

**Files:** `gpu_monitor/dashboard/views.py`, `gpu_monitor/templates/dashboard/_metrics_cards.html`, `i18n/ui_strings.tsv` (+ rebuilt `.po`/`.mo`).

### 5.1 `dashboard/views.py::_build_gpu_metrics()`

Next to the other `gpu_*` keys (~line 430):

```python
        'tx_throughput': _json_get(snapshot.gpu_tx_throughput_json, i),
        'rx_throughput': _json_get(snapshot.gpu_rx_throughput_json, i),
```

`_json_get` returns `None` for a missing/short array → old agents degrade silently.

### 5.2 `_metrics_cards.html` — dedicated line under the `Mem: / Power: / PCIe:` row

Placement: right **after** the row that ends with the PCIe Gen/Width span (line ~638 block), as its own `<div>` line so it fits on mobile:

```django
            {# PCIe throughput (schema 1.23 agents) — dedicated line for mobile width #}
            {% if gpu.tx_throughput != None or gpu.rx_throughput != None %}
            <div class="text-xs ...">
                {% translate "PCIe Throughput" %}:
                {% if gpu.tx_throughput != None %}
                    {% translate "TX" %} {{ gpu.tx_throughput|kbs_to_mbs }} MB/s
                {% endif %}
                {% if gpu.rx_throughput != None %}
                    &nbsp;{% translate "RX" %} {{ gpu.rx_throughput|kbs_to_mbs }} MB/s
                {% endif %}
            </div>
            {% endif %}
```

- **Units: NVML returns KB/s, NOT bytes/s.** `1 MB/s = 1024 KB/s` → MB/s = `KB/s ÷ 1024`. Conversion lives in one place: a new thin filter `kbs_to_mbs` in `dashboard/templatetags/gpu_filters.py` that multiplies by 1024 and delegates the number formatting to the existing `format_throughput_mb` (which expects bytes/s and divides by 1024² — net effect exactly ÷1024, formatting not duplicated):

```python
@register.filter
def kbs_to_mbs(value):
    """Format a KB/s throughput value as MB/s with 1 decimal.

    NVML nvmlDeviceGetPcieThroughput reports KB/s (not bytes/s): 1 MB/s =
    1024 KB/s. ×1024 converts to bytes/s, which format_throughput_mb divides
    by 1024² — net effect is exactly ÷1024. Reuses the existing formatter so
    PCIe (KB/s) and disk (bytes/s) throughputs print identically.
    """
    if value is None:
        return '—'
    try:
        return format_throughput_mb(float(value) * 1024)
    except (ValueError, TypeError):
        return '—'
```

  Template appends the literal ` MB/s` (same convention as the existing disk card: `{{ disk.read_bytes_delta|format_throughput_mb }} MB`). No `multiply:1024` trick in the template.
- Known formatting behavior (verified with Django 5.2 `number_format`): it **truncates**, it does not round — `12345 KB/s → 12.0 MB/s` (12.0556 truncated), `1536 KB/s → 1.5 MB/s`, `1024 KB/s → 1.0 MB/s`. Consequence: a GPU moving `< 1024 KB/s` prints `0.0 MB/s`. That is accepted for the label requested (MB/s); if sub-MB visibility is wanted later, switch to printing `N KB/s` when `< 1024` — noted as a possible follow-up, not implemented now.
- `!= None` guards mean: `0` renders as `0.0 MB/s`; absent (old agent) renders no line at all. `None` never reaches the filter (`kbs_to_mbs(None)` returns `'—'` defensively).
- New i18n strings: **`PCIe Throughput`** (label) — add one TSV row with pl/de/ru; `TX`/`RX` are reused (existing rows 0375/0376). `MB/s` is literal text, not translated (same as `KB/s` on charts and ` MB` in the disk card). Rebuild `.po` + `.mo` and commit them (`python3 scripts/i18n_build_po.py && python3 scripts/i18n_catalog.py check && python3 scripts/i18n_catalog.py compile`).

HTMX refresh re-renders this partial — no JS change.

---

## 6. Commit 4 — `feat(charts): GPU PCIe TX/RX throughput charts`

**Files:** `gpu_monitor/metrics_app/views.py`, `gpu_monitor/static/js/chart-registry.js`, `gpu_monitor/templates/dashboard/rig_detail.html`, `i18n/ui_strings.tsv` (+ `.po`/`.mo`).

### 6.1 `ChartDataView.GPU_METRICS` (views.py ~251)

```python
        'gpu_tx_throughput': 'tx_throughput',
        'gpu_rx_throughput': 'rx_throughput',
```

**Not** added to `SUM_METRICS` — a rate is averaged per bucket (`Avg()` in `_read_prebucketed`), and the stored tier-2/3 rows are already rounded ints whose `AVG` gives the bucket mean.

### 6.2 `chart-registry.js` — two entries after `chartGpuMemClock` (after line 100)

```js
        {
            id: 'chartGpuTxThroughput',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuTxThroughput', 'gpu_tx_throughput',
                    uuid, range, ' KB/s', options
                );
            }
        },

        {
            id: 'chartGpuRxThroughput',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuRxThroughput', 'gpu_rx_throughput',
                    uuid, range, ' KB/s', options
                );
            }
        },
```

Bump the `// GPU charts (11)` comment at line 19 to `(13)`. One dataset per GPU comes from `loadChartMultiGpu` (existing behavior); no dual-axis loader needed.

### 6.3 `rig_detail.html` — two cards after GPU Memory Clock (line 215), before VRAM Saturation

```django
            <!-- GPU PCIe TX Throughput (multi-GPU) -->
            {% translate "GPU PCIe TX Throughput" as t_chartGpuTxThroughput %}
            {% include "partials/_chart_card.html" with canvas_id="chartGpuTxThroughput" title=t_chartGpuTxThroughput %}

            <!-- GPU PCIe RX Throughput (multi-GPU) -->
            {% translate "GPU PCIe RX Throughput" as t_chartGpuRxThroughput %}
            {% include "partials/_chart_card.html" with canvas_id="chartGpuRxThroughput" title=t_chartGpuRxThroughput %}
```

### 6.4 i18n

Two new TSV rows (`GPU PCIe TX Throughput`, `GPU PCIe RX Throughput`) with pl/de/ru; rebuild + compile; commit `.po`/`.mo`. Unit label ` KB/s` is JS-side, not translated (consistent with ` MB` for memory).

---

## 7. Commit 5 — `docs: document GPU PCIe throughput (schema 1.23)`

- `agent/README.md`, `agent_windows/README.md`: Version/Schema header line, field list entry (KB/s, per GPU, unsupported on vGPU → absent).
- Root `README.md`: version/schema table.
- `docs/GPU_Rig_Monitoring_Architecture.md`: `schema 1.22 → 1.23` changelog entry, GPU metric field list, agent version table.
- Move this plan to `docs/archive/` once merged? No — leave in `docs/future_plans/` until the user merges, then archive in a follow-up (matches existing lifecycle: `future_plans/` → `archive/`).

**Out of scope (explicitly):** `backfill_historical_data` (no historical throughput exists), Reports tab (implemented separately — see `docs/future_plans/REPORT_PCIE_THROUGHPUT_PLAN.md`), CSV export, Vast.ai dashboard, `admin.py` list columns, comparison/alert thresholds.

---

## 8. Edge cases and how the plan handles them

| # | Case | Handling |
|---|---|---|
| 1 | Commit 1 deployed before commit 2 | Agents still send schema `1.22`; server ignores unknown GPU keys → no 400, no ingest break |
| 2 | Old agent payload after commit 2 | `.get()` → `None`; nullable columns accept NULL; arrays append `None`; live line hidden by `!= None`; chart shows gaps |
| 3 | Idle GPU, throughput exactly `0` | Preserved everywhere (no `or`/truthiness checks); JSON `0` → live `0.0 MB/s`; `Avg(0)` → `0`, not `None`; charts plot 0 |
| 4 | Field dropped at tier-2/3 | `agg_fields` entries with the existing `'avg'` mode + `E099` check + `tests/test_pcie_throughput_defense.py` |
| 5 | Wrong aggregation (SUM) | Rate → `avg`; `SUM_METRICS` asserted to exclude both in the test |
| 6 | `AVG(integer)` into integer column | No new SQL: `'avg'` emits `AVG(f)`, PostgreSQL assignment-casts `numeric → integer` and rounds half away from zero. Verified on the dev DB (`1.5→2`, `100.5→101`); **same mechanism already used by `gpu_core_clock_mhz`, `gpu_mem_clock_mhz`, `mem_used_mb`** (all `integer` columns with `'avg'`) |
| 7 | Older `nvidia-ml-py` without enum constants | `getattr(pynvml, 'NVML_PCIE_UTIL_TX_BYTES', 0)` / `(..., 1)` |
| 8 | vGPU / MIG / unsupported GPU | `_nvml_call` catches `NVMLError` → `None`; other GPU fields unaffected; both counters independent |
| 9 | Migration on populated tables | `null=True` on GPUMetric, `default=list` on LatestSnapshot → `ADD COLUMN` without table rewrite |
| 10 | Range with no `GPUMetric` rows | Existing empty-dataset path in `ChartDataView`; no bucket/trunc change needed |
| 11 | Value width | PCIe 5.0 x16 ≈ 64 GB/s ≈ 67 000 000 KB/s, far below `PositiveIntegerField` max (2 147 483 647) and below `ROUND(...)::int4` |
| 12 | `end_bucket` / 15-min truncation | Untouched — fields ride the existing `Avg()`/bucket path |
| 13 | Live template on old snapshot JSON (`[]`) | `_json_get` → `None` → line not rendered; no `IndexError` |
| 14 | Windows stability | Same `_nvml_call` guard as Linux; +2 NVML calls per GPU per minute (negligible) |
| 15 | i18n drift | TSV rows added before `.po`/`.mo` build; `i18n_catalog.py check` gates |
| 16 | `sync_to_opt.sh` migration filter | No `0052_*`-style filter applies to `0065`; migration name must be copied back verbatim (script copies from `/opt` back to workspace — commit the exact generated name) |
| 17 | Chart axis when every value is `None` | Chart renders empty axes (existing behavior for missing metrics), no JS exception |
| 18 | Unit mistake (KB/s treated as bytes/s) | Conversion is isolated in one filter `kbs_to_mbs` (`÷ 1024`); charts send the raw KB/s value with unit ` KB/s` and never convert. Test asserts `1024 KB/s → '1.0'`, `1048576 KB/s → '1024.0'` |
| 19 | Sub-1 MB/s traffic | `number_format` truncates → `0.0 MB/s` for anything `< 1024 KB/s` (documented; switch to KB/s below 1 MB/s is a noted follow-up, out of scope now) |

---

## 9. Verification (must run, real output)

Environment: throwaway venv `/tmp/venv_grm` (Django 5.2 + psycopg2-binary already installed) against local dev Postgres (`gpu_monitor` / `local_dev_password`), env `DB_PASSWORD=local_dev_password API_KEY_LOOKUP_SECRET=dev-secret DJANGO_DEBUG=True DJANGO_ALLOWED_HOSTS='*'`. `manage.py test` is blocked (role lacks CREATEDB) → verify with `manage.py check` + a disposable script against the dev DB, deleting the rows it creates.

1. `python3 -m py_compile agent/run.py agent_windows/run.py` — both parse.
2. Stub-NVML simulation of the new collection block: fake `pynvml` with `nvmlDeviceGetPcieThroughput` returning `1500` for TX and `0` for RX, then raising `NVMLError_NotSupported` → assert `tx_throughput=1500`, `rx_throughput=0`, then `None` on failure (both agents).
3. `manage.py makemigrations --check --dry-run` → no pending changes (0065 already generated and committed).
4. `manage.py migrate` → migration applies cleanly to the dev DB.
5. `manage.py check` → no errors; then temporarily delete one `agg_fields` entry and re-run to confirm **E099 fires** (then restore).
6. Disposable script (`django.setup()`):
   - `process_ingest` a payload with 2 GPUs: `tx/rx = (1500, 0)` and `(12345, None)`, schema `1.23` → assert `GPUMetric` rows have `tx_throughput=1500/12345`, `rx_throughput=0/None`; `LatestSnapshot.gpu_tx_throughput_json == [1500, 12345]`, `gpu_rx_throughput_json == [0, None]`.
   - Same payload with schema `1.22` and **no** throughput keys → fields `None`, arrays `[None, None]`, no 400.
   - `ChartDataView` GET `?metric=gpu_tx_throughput&range=24h` → 200, one dataset per GPU label, values `[1500]`/`[12345]`; same for `gpu_rx_throughput`.
   - `_build_gpu_metrics` contains `tx_throughput`/`rx_throughput`.
   - Render rig detail + live metrics pages, assert `KB/s` in chart config / `MB/s` in live card.
   - `kbs_to_mbs` filter: `None → '—'`, `0 → '0.0'`, `512 → '0.5'`, `1024 → '1.0'`, `1536 → '1.5'`, `12345 → '12.0'` (truncating, ÷1024 — **not** ÷1048576), `1048576 → '1024.0'`.
   - Compaction rounding proof: insert two 1-min rows for one GPU with `tx_throughput` `1500` and `1501` at tier-2 ages, run `compact_data --phase tier2 --days 7`, assert the surviving 15-min row has `tx_throughput = 1501` (1500.5 → 1501, half away from zero), then delete created rows.

---

## 11. Implementation notes (as built)

- **Check layering across commits:** E098 covers models + LatestSnapshot + serializer in Commit 2; the chart layer (GPU_METRICS + chart-registry ids) was added to E098 in Commit 4 so every commit stays green when checked out on its own. E099 landed fully in Commit 2.
- **Chart legend when a counter is unsupported:** if a GPU's value for the metric is `None` in the whole window (vGPU/MIG/TX-only card), `ChartDataView._handle_gpu_metric` omits that GPU's dataset from that chart entirely (grouped rows with only NULL values produce no group). Verified: rx chart showed 1 dataset when GPU 1 had `rx=None`; tx chart showed 2. Accepted behavior — nothing to plot for that card.
- **Compaction rounding proof:** verified two ways without compacting unrelated dev rows: (a) the generated compaction SQL contains `AVG(tx_throughput)` / `AVG(rx_throughput)` and no `SUM`, (b) psql proof of the PostgreSQL assignment cast (`1.5 → 2`, `100.5 → 101`) in a throwaway temp table. `compact_data --phase tier2` was **not** run against the dev DB to avoid rewriting other rigs' rows.
- **i18n rows:** `0988` `PCIe Throughput` (live card), `0989` `GPU PCIe TX Throughput`, `0990` `GPU PCIe RX Throughput` (chart titles); `.po`/`.mo` rebuilt (989 entries each).
- **Docs drift found and fixed while syncing:** agent/README.md, root README.md and Architecture doc still stated `1.17.8` / `1.17.6-win` / schema `1.22`; corrected to the real baseline `1.17.15` → new `1.18.0` / `1.18.1-win`, schema `1.23`. README line claiming the Windows agent still uses deprecated `pynvml` with unstable calls was also stale (parity landed in 1.18.0-win) and corrected.
- **Management-command audit (`compact_data.py`, `cleanup_old_data.py`, `backfill_historical_data.py`):**
  - `compact_data.py` — handled: `agg_fields` `'avg'` for both fields; the INSERT column list is built dynamically from `agg_fields` (`insert_cols = group_by + timestamp + regular_agg_fields + static_fields + elementwise_fields`), verified generated SQL `AVG(tx_throughput)` / `AVG(rx_throughput)`; E099 guards the pairing.
  - `cleanup_old_data.py` — no change needed: deletes only by `timestamp` per table (`CLEANUP_TABLES`), no column list, so new columns are deleted with their rows. Verified with a synthetic 60-day-old row pair (`cleanup_old_data --days 25`: deleted exactly 2 `metrics_gpumetric` + 1 `metrics_metricsnapshot` rows, nothing else changed; dev data oldest is 25 days).
  - `backfill_historical_data.py` — **was not handling the fields**: its GPUMetric SELECT (`_read_source`), value tuple and INSERT column list (`_insert_child_rows`) are explicit and were missing `tx_throughput`/`rx_throughput` → backfilled rows would silently get `NULL`. Fixed in all three places. Added system check **E100** (`check_gpu_backfill_column_coverage`) that compares every `GPUMetric` model column against those three blocks, so a future field cannot be silently dropped again; negative-tested by patching the lists out (6 errors: 3 per field). Verified functional round-trip against the dev DB: `_read_source` returns both fields, `_insert_snapshots` + `_insert_child_rows` with a 2 h offset copied `(1500, 0)` / `(12345, None)` intact.
- **Pre-existing test failure (not from this branch):** `tests/test_content_smoke.py` fails `Tier yellow text class present` on `main` too — it depends on the dev rig currently being in a warning tier. Confirmed via a clean `main` worktree.
- **Dev DB state after verification:** migration `0065` applied; all rows created by the verification scripts were deleted (temp rig removed, `GPUMetric`/`LatestSnapshot` counts 0 for it, latest-snapshot arrays of the existing dev rig restored to `[]`).

---

## 12. Implementation order (final)

1. Commit 1 — agents (collection + payload keys + agent version bump; schema stays `1.22`).
2. Commit 2 — serializer + models + migration `0065` + compaction `agg_fields` (`'avg'`) + checks `E098`/`E099` + schema `1.23` in whitelist and both agents + defense test.
3. Commit 3 — Live Metrics (view dict + template line + `kbs_to_mbs` filter + i18n).
4. Commit 4 — Charts (`GPU_METRICS`, registry entries, rig_detail cards, i18n).
5. Commit 5 — docs sync.
6. Push branch to origin. **Do not merge, do not push to `main`.** User verifies on GitHub and merges.