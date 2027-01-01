# Plan: Per-machine earnings breakdown on the Vast.ai dashboard

Status: **implemented on this branch** (`plan/vast-ai-machine-earning-breakdown`).
Branch: `plan/vast-ai-machine-earning-breakdown`
Target: machine cards in the Machines tab of `gpu_monitor/vast_ai/templates/vast_ai/report.html`

Implementation follows the recommended defaults: D1 daily averages (`/day`),
D2 `sla_earn` displayed but excluded from `historical_total`, D3 `reliability`
ignored in the money row, D4 bare numbers with `$` only in the historical row,
D5 two decimals, D6 `—` for missing components, D7 second line under
`Machine API:`. The breakdown row is placed under `Historical Avg (Nd)`, since
the values are period averages. Tests live in
`gpu_monitor/vast_ai/tests/test_machine_earnings_breakdown.py` (the older
`test_reporting.py` / `test_phase1*.py` modules were already stale on `main`).

## 1. Goal

Show the per-component earnings returned by the Vast.ai earnings endpoint
(`per_machine`) inside each machine card, under the `Historical Avg (Nd)` line
(these are period averages, not the machine API earn rate), in a compact inline
row of colour-coded values separated by `|`, e.g.:

```text
Machine API:            $0.6799/hr · $12.79/day
$0.48 | $0.06 | $0.00 | $0.01 | $0.00 | /day
```

Values are coloured with the existing dashboard palette:

| Component | API field | Colour | Summary card equivalent |
|---|---|---|---|
| GPU | `gpu_earn` | `text-blue-400` | GPU Earnings (blue) |
| Storage | `sto_earn` | `text-green-400` | Storage Earnings (green) |
| Bandwidth up | `bwu_earn` | `text-yellow-400` | Bandwidth Earnings (yellow) |
| Bandwidth down | `bwd_earn` | `text-red-400` | chart dataset (red) |
| SLA | `sla_earn` | `text-purple-400` | — (new; purple matches Occupancy) |

The raw payload also carries `reliability` (0–1). See D3.

## 2. What exists today

- `gpu_monitor/vast_ai/services/reporting.py`
  - `EARNING_COMPONENT_FIELDS` (line ~71) has only 4 fields:
    `gpu_earn`, `sto_earn`, `bwu_earn`, `bwd_earn`. `sla_earn` is ignored.
  - `build_machine_earnings_index()` (line ~79) sums the known components into
    `total`, computes `daily_average = total / period_days`, tracks
    `partial_components`, merges duplicate `machine_id` rows. It discards the
    per-component values.
  - `build_report_context()` (line ~264) passes only `historical_daily_average`,
    `historical_total` and `partial_components` to each machine card.
- `report.html` lines 335–359: the Earnings Row. Two `flex justify-between`
  rows: `Machine API: …` and `Historical Avg (Nd): $…/day`.
- Machine cards are rendered in a 1/2/3-column grid
  (`grid-cols-1 md:grid-cols-2 lg:grid-cols-3`), so the breakdown row must
  survive a narrow card width.

Data semantics (confirmed in `docs/archive/vast_ai_dashboard_agent_handoff.md`
§9.2): `per_machine` values are **totals for the selected lookback period**.
`Historical Avg (Nd)` is `total / period_days`, not a forecast and not the
machine's own `earn_day`.

## 3. Decisions to confirm before implementation

| # | Decision | Recommendation |
|---|---|---|
| D1 | Are component numbers shown as **daily averages** (`component / period_days`) or as raw **period totals**? The example ends with `/ day`, which implies daily. | Show **daily averages** (`/day`), consistent with the `Historical Avg (Nd)` row directly above. Keep the period totals available for a tooltip (`Nd total: $…`). |
| D2 | Does `sla_earn` join the component list and the `historical_total` sum? The documented `summary` has only `total_gpu`, `total_stor`, `total_bwu`, `total_bwd`, so adding SLA per machine can make sum of machine totals exceed the account summary. | Add `sla_earn` as a **displayed component but not part of `historical_total`** by default, and keep `partial_components` computed on the 4 core fields (so absent SLA does not flag every machine as partial). Alternative: include it in the sum and accept the summary mismatch. |
| D3 | What to do with `reliability` (0–1, e.g. `1`) from the payload? It is not money and duplicates nothing already on the card (the card shows hardware `reliability2` separately). | Do **not** put it in the money row. Optionally expose it as a tooltip on the breakdown row or ignore it; flag in the PR. |
| D4 | Show `$` on each component or bare numbers? Example shows bare numbers. | Bare numbers in the row, `$` only in the tooltip, exactly matching the supplied example. |
| D5 | Decimal places: example uses `1.8`, `0.2` (1 dp) mixed with 2 dp. | Use `floatformat:2` for all components, consistent with the summary cards and existing `historical_daily_average`. |
| D6 | If a component is absent from the payload, show `0.00` or omit it? Existing rule: absent ≠ zero; `partial_components` exists for this. | Keep a placeholder slot `—` (muted) for an absent component so the `|` layout is stable, or omit it and show the partial warning; recommended: render `—` with tooltip "not reported". Never coerce missing to `0.00`. |
| D7 | Inline in the same row or a second line? | Second line directly under the `Historical Avg (Nd)` row, right-aligned (`justify-end`), so the card does not overflow at the 3-column breakpoint. |

If D1 is changed to period totals, the trailing label becomes the selected
period (`30d`) instead of `/day`.

## 4. Data layer changes (`reporting.py`)

1. Split the component definition:

   ```python
   CORE_EARNING_FIELDS = ("gpu_earn", "sto_earn", "bwu_earn", "bwd_earn")
   OPTIONAL_EARNING_FIELDS = ("sla_earn",)
   EARNING_COMPONENT_FIELDS = CORE_EARNING_FIELDS + OPTIONAL_EARNING_FIELDS
   ```

2. In `build_machine_earnings_index()`:
   - accumulate `components` as `{field: Decimal}` only for fields actually
     present (use `to_decimal`; ignore `None`, non-numeric, bool, non-finite);
   - keep `total` computed from the fields that count toward the historical
     total (per D2);
   - on duplicate `machine_id`, add each present component to the existing
     value; a component absent in one row and present in another keeps the
     summed known value;
   - store per-component `daily_average` (or provide both `components` and
     `components_daily`) so the template does no arithmetic;
   - `partial_components` = any of the 4 core fields missing;
   - preserve negative values and skip a machine only when **no** component is
     known (existing behavior, keep the `EMPTY_EARNINGS`/sparse-machine tests
     meaningful).

3. In `build_report_context()`, attach to each machine card:

   ```python
   "earnings_breakdown": [
       {"key": "gpu", "value": Decimal|None, "color": "text-blue-400",
        "label": "GPU Earnings", "total": Decimal|None},
       ...
   ]
   ```

   Order is fixed: GPU, Storage, BW up, BW down, SLA. `value=None` means not
   reported for that machine (template renders `—`). Building the list in Python
   keeps the template free of colour/field mapping and makes it directly
   unit-testable. `label` values are English msgids; the template wraps them
   with `{% translate %}` (or the template hard-codes the five spans — see §5).

## 5. Template changes (`report.html`, Earnings Row)

Under the existing `Historical Avg (Nd): $…/day` row (do not alter it), add:

```html
{% if machine.earnings_breakdown %}
<div class="flex justify-end items-center gap-1 mt-1 text-xs"
     title="{% blocktranslate with days=selected_period_days %}Average daily earnings over the last {{ days }} days{% endblocktranslate %}">
    <span class="text-gray-600">|</span>
    {% for item in machine.earnings_breakdown %}
        <span class="font-medium {{ item.color }}"
              title="{% translate item.label %}">
            {% if item.value is not None %}{{ item.value|floatformat:2 }}{% else %}—{% endif %}
        </span>
        <span class="text-gray-600">|</span>
    {% endfor %}
    <span class="text-gray-400">/day</span>
</div>
{% endif %}
```

- Output matches the requested example:
  `| 0.48 | 0.06 | 0.00 | 0.01 | 0.00 | /day` with each number in its component
  colour and a `title` tooltip naming the component. Implemented with the
  component label only in the per-value tooltip; the row-level tooltip explains
  the period basis ("Average daily earnings over the last N days").
- `--` (`—`) is used for not-reported components instead of `0.00`.
- If the machine has no earnings record at all, the row is omitted (matches
  the existing "no historical earnings data" rule) — optionally add a muted
  "No earnings breakdown" text; decide during implementation.
- Tailwind only, no new CSS/JS; the card remains a plain server-rendered
  partial (HTMX/refresh unchanged).
- Accessibility: separators are decorative (`aria-hidden="true"`); the tooltip
  text carries the meaning. Optionally add an `sr-only` label.

## 6. i18n

Repo convention (`docs/I18N.md`): `i18n/ui_strings.tsv` is the source of truth;
never hand-edit `.po`.

1. Add rows to `i18n/ui_strings.tsv` for any new literal:
   - existing msgids that can be reused as-is: `GPU Earnings`,
     `Storage Earnings`, `Bandwidth Earnings` (already in TSV, ids 0647–0649);
   - new: `Bandwidth Up Earnings` / `Bandwidth Down Earnings` (verify whether
     they already exist as chart labels; reuse if present), `SLA Earnings`,
     `/day` (or a labelled variant if D1 changes), and the breakdown tooltip
     string(s).
   - Provide `pl`/`de`/`ru` translations with the glossary in
     `i18n/glossary.md`; mark rows `approved` once reviewed.
2. Regenerate and compile:

   ```bash
   python3 scripts/i18n_build_po.py && \
   python3 scripts/i18n_catalog.py check && \
   python3 scripts/i18n_catalog.py compile
   ```

3. Commit updated `.po` **and** `.mo` files (both are tracked in the repo).
4. Do not use `|` inside translatable strings; the separator is markup.
5. Locale note: `floatformat` localizes decimal commas (PL/DE/RU), visible
   values follow the page locale like the existing `$0,6799/hr`; keep `data-*`
   numeric attributes unlocalized if any are added.

## 7. Tests

Extend `gpu_monitor/vast_ai/tests/test_reporting.py`, `test_fixtures.py`,
and add a rendered-view assertion (existing `tests/test_views.py` or
`tests/test_phase2.py` pattern):

1. `build_machine_earnings_index`:
   - component totals and daily averages preserved per field;
   - a machine with only `gpu_earn` gets other components as absent (`None`),
     not zero, and `partial_components` is True;
   - duplicate `machine_id` rows sum component-wise;
   - negative component values preserved;
   - `sla_earn` present is exposed; absent does not mark `partial_components`;
   - `reliability` does not affect totals.
2. `build_report_context`:
   - `earnings_breakdown` has 5 entries in fixed order, correct values and
     colour classes, `None` for missing components.
3. Template/view:
   - rendered card contains the `|`-separated values and `/day` suffix;
   - no `$0.00` fabricated for an absent component (shows `—`);
   - breakdown row hidden when the machine has no earnings record;
   - no raw unescaped payload leaks.
4. i18n tests: new strings present in TSV and all three `.po` files;
   `i18n_catalog.py check` passes.

## 8. Files expected to change (implementation branch)

| File | Change |
|---|---|
| `gpu_monitor/vast_ai/services/reporting.py` | Component split, per-component index entries, `earnings_breakdown` on cards |
| `gpu_monitor/vast_ai/templates/vast_ai/report.html` | Breakdown row under Machine API |
| `gpu_monitor/vast_ai/tests/test_reporting.py` | Index/context assertions |
| `gpu_monitor/vast_ai/tests/test_fixtures.py` | Fixture rows with `sla_earn`, `reliability`, missing components |
| `gpu_monitor/vast_ai/tests/test_views.py` (or `test_phase2.py`) | Rendered markup assertions |
| `i18n/ui_strings.tsv` | New msgids |
| `gpu_monitor/locale/{pl,de,ru}/LC_MESSAGES/django.po` + `.mo` | Generated via scripts |

No migration, no model change, no API client change (the earnings payload is
already fetched in full).

## 9. Out of scope

- Sorting/filtering machines by individual components (only total
  `earn_day` and `historical_daily_average` sorting exists today).
- Per-machine stacked charts or new chart datasets.
- Account-level SLA total in the Overview summary (summary payload has no SLA
  field).
- Persisting earnings snapshots.
- Changes to the agent-facing API or `sync_to_opt.sh`.

## 10. Verification checklist

```bash
# backend tests
/opt/gpu_monitor/venv/bin/python manage.py test vast_ai \
  || /opt/gpu_monitor/venv/bin/python -m pytest gpu_monitor/vast_ai/tests

# i18n
python3 scripts/i18n_catalog.py check

# Django checks
python3 gpu_monitor/manage.py check
```

Manual check on a page with a real Vast.ai connection: period 7/30/90/365,
each card shows the inline row, PL/DE/RU commas render correctly, no layout
overflow at 3-column width, tooltip names each component, and the GPU + Storage
+ Bandwidth values sum to `Historical Avg (Nd)` (SLA is shown separately and
excluded from that total, per D2).