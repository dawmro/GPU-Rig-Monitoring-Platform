"""Defense test: GPU PCIe TX/RX throughput pipeline (schema 1.23).

Guards against the tier-2/3 data-loss class: a field that exists in the model
but is silently dropped by compaction / serializer / chart mapping.

Checks:
  1. GPUMetric.tx_throughput / rx_throughput exist and are PositiveIntegerField.
  2. LatestSnapshot.gpu_tx_throughput_json / gpu_rx_throughput_json exist.
  3. compact_data metrics_gpumetric agg_fields maps both to 'avg' (never sum/last).
  4. Neither chart metric is in SUM_METRICS.
  5. serializer process_ingest maps both payload keys + both snapshot arrays.
  6. System checks E098 / E099 return no errors for the throughput fields.
  7. ChartDataView.GPU_METRICS maps both chart metrics.
  8. chart-registry.js registers both chart ids + rig_detail.html has the cards.
  9. backfill_historical_data.py carries both fields in its explicit column lists
     (SELECT, value tuple, INSERT list) and E100 reports no gaps.
 10. cleanup_old_data.py cleans metrics_gpumetric by timestamp (field-agnostic).
 11. Report tab: _report_table.html renders both throughput rows from the report
     context (average + max, converted with kbs_to_mbs), both metrics are in the
     completeness list, and views.py never aggregates them with a plain SQL
     Avg() (the 1-min / 15-min / 1-hour tier mix would bias the result).
 12. Report tab GPU Percentiles: both throughput fields are in
     gpu_percentile_fields, rendered as P50/P95/P99 in MB/s, and the robust
     (MAD/IQR) loop skips fields without a robust label instead of raising
     KeyError - throughput is percentiles only because a zero-inflated rate
     series makes MAD/IQR outlier counts meaningless.

Standalone script (Django setup, no DB writes):
    DB_PASSWORD=... DJANGO_ALLOWED_HOSTS='*' python3 tests/test_pcie_throughput_defense.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import GPU_MONITOR_DIR  # noqa: E402

sys.path.insert(0, str(GPU_MONITOR_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')

import django  # noqa: E402
django.setup()

from django.db import models as django_models  # noqa: E402
from metrics_app.models import GPUMetric, LatestSnapshot  # noqa: E402
from metrics_app.management.commands.compact_data import COMPACT_TABLES  # noqa: E402
from metrics_app.views import ChartDataView  # noqa: E402
from metrics_app import checks as metrics_checks  # noqa: E402

FIELDS = ('tx_throughput', 'rx_throughput')
SNAPSHOT_FIELDS = ('gpu_tx_throughput_json', 'gpu_rx_throughput_json')


def main():
    # 1. Model fields, integer type (rounded averages into integer column)
    for field_name in FIELDS:
        field = GPUMetric._meta.get_field(field_name)
        assert isinstance(field, django_models.PositiveIntegerField), (
            f'GPUMetric.{field_name} must be PositiveIntegerField, got '
            f'{field.get_internal_type()}'
        )
        assert field.null is True, f'GPUMetric.{field_name} must be nullable (old agents)'
    print('ok 1: GPUMetric has tx_throughput/rx_throughput as PositiveIntegerField(null=True)')

    # 2. LatestSnapshot arrays
    for field_name in SNAPSHOT_FIELDS:
        field = LatestSnapshot._meta.get_field(field_name)
        assert isinstance(field, django_models.JSONField), (
            f'LatestSnapshot.{field_name} must be a JSONField'
        )
    print('ok 2: LatestSnapshot has gpu_tx_throughput_json/gpu_rx_throughput_json')

    # 3. Compaction registration
    gpu_config = next(
        c for c in COMPACT_TABLES if c['table'] == 'metrics_gpumetric')
    agg_fields = gpu_config.get('agg_fields', {})
    for field_name in FIELDS:
        assert agg_fields.get(field_name) == 'avg', (
            f'agg_fields[{field_name}] must be avg (got {agg_fields.get(field_name)!r}) '
            '- a missing/unregistered field is dropped at tier-2/3'
        )
    print('ok 3: compact_data metrics_gpumetric agg_fields maps both fields to avg')

    # 4. Never summed: a rate is averaged per bucket
    for metric_name in ('gpu_tx_throughput', 'gpu_rx_throughput'):
        assert metric_name not in ChartDataView.SUM_METRICS, (
            f'{metric_name} must not be in SUM_METRICS (rate, not cumulative)'
        )
    print('ok 4: neither throughput metric is in SUM_METRICS')

    # 5. Serializer source: GPUMetric keys + LatestSnapshot arrays
    import inspect
    import metrics_app.serializers as s
    process_src = inspect.getsource(s.process_ingest)
    for key in FIELDS:
        assert f"'{key}': gpu.get('{key}')" in process_src, (
            f'serializer missing GPUMetric mapping for {key}'
        )
    for key, var in (('gpu_tx_throughput_json', 'gpu_tx_throughput'),
                     ('gpu_rx_throughput_json', 'gpu_rx_throughput')):
        assert f"'{key}': {var}" in process_src, (
            f'serializer missing LatestSnapshot array {key}'
        )
        assert f'{var}.append(gpu.get(' in process_src, (
            f'serializer does not append per-GPU value to {var}'
        )
    # No truthiness fallback: idle GPU's 0 must survive
    assert "'tx_throughput': gpu.get('tx_throughput') or None" not in process_src
    assert "'rx_throughput': gpu.get('rx_throughput') or None" not in process_src
    print('ok 5: serializer writes both GPUMetric fields and both LatestSnapshot arrays')

    # 6. System checks pass for these fields (E098 pipeline, E099 compaction)
    errors = (
        metrics_checks.check_gpu_pcie_throughput_pipeline(None)
        + metrics_checks.check_gpu_pcie_throughput_compaction(None)
    )
    blocking = [e for e in errors if e.id in ('metrics_app.E098', 'metrics_app.E099')]
    assert not blocking, (
        'system checks reported throughput errors: '
        + '; '.join(f'{e.id}: {e.msg}' for e in blocking)
    )
    print('ok 6: system checks E098/E099 report no throughput errors')

    # 7. Chart metric mapping
    for metric_name, field_name in (('gpu_tx_throughput', 'tx_throughput'),
                                    ('gpu_rx_throughput', 'rx_throughput')):
        assert ChartDataView.GPU_METRICS.get(metric_name) == field_name, (
            f'GPU_METRICS missing {metric_name} -> {field_name}'
        )
    print('ok 7: ChartDataView.GPU_METRICS maps gpu_tx/rx_throughput')

    # 8. Chart registry + rig detail cards
    registry = (GPU_MONITOR_DIR / 'static' / 'js' / 'chart-registry.js').read_text(encoding='utf-8')
    rig_detail = (GPU_MONITOR_DIR / 'templates' / 'dashboard' / 'rig_detail.html').read_text(encoding='utf-8')
    for chart_id, metric_name in (('chartGpuTxThroughput', 'gpu_tx_throughput'),
                                  ('chartGpuRxThroughput', 'gpu_rx_throughput')):
        assert chart_id in registry, f'chart-registry.js missing {chart_id}'
        assert metric_name in registry, f'chart-registry.js missing metric {metric_name}'
        assert f'canvas_id="{chart_id}"' in rig_detail, (
            f'rig_detail.html missing chart card for {chart_id}'
        )
    assert ' KB/s' in registry, "chart unit must be ' KB/s' (raw NVML value, no conversion)"
    print("ok 8: registry + rig_detail cards present, unit ' KB/s'")

    # 9. backfill_historical_data.py: explicit column lists carry both fields
    backfill_src = (GPU_MONITOR_DIR / 'metrics_app' / 'management' / 'commands'
                    / 'backfill_historical_data.py').read_text(encoding='utf-8')
    for field_name in FIELDS:
        assert f'row.get(\'{field_name}\')' in backfill_src, (
            f'backfill _insert_child_rows value tuple missing {field_name}'
        )
        assert f'{field_name},' in backfill_src, (
            f'backfill SELECT/INSERT column list missing {field_name}'
        )
    errors100 = [e for e in metrics_checks.check_gpu_backfill_column_coverage(None)
                 if e.id == 'metrics_app.E100']
    assert not errors100, (
        'E100 backfill column coverage errors: '
        + '; '.join(e.msg for e in errors100)
    )
    print('ok 9: backfill_historical_data carries tx/rx throughput (E100 clean)')

    # 10. cleanup_old_data.py: field-agnostic timestamp cleanup covers the table
    from metrics_app.management.commands.cleanup_old_data import CLEANUP_TABLES
    gpu_cleanup = next(c for c in CLEANUP_TABLES if c['table'] == 'metrics_gpumetric')
    assert gpu_cleanup['has_ts'] is True, (
        'cleanup_old_data must delete metrics_gpumetric rows by timestamp '
        '(no per-column list, so new columns need no registration)'
    )
    print('ok 10: cleanup_old_data deletes metrics_gpumetric by timestamp (field-agnostic)')

    # 11. Report tab surfacing (per-GPU rows + completeness + weighted mean)
    report_template = (GPU_MONITOR_DIR / 'templates' / 'dashboard'
                       / '_report_table.html').read_text(encoding='utf-8')
    for key in ('gpu_tx_throughput_avg', 'gpu_tx_throughput_max',
                'gpu_rx_throughput_avg', 'gpu_rx_throughput_max'):
        assert key in report_template, f'_report_table.html does not render {key}'
        assert f'{key}|kbs_to_mbs' in report_template, (
            f'{key} must be formatted with kbs_to_mbs (MB/s), like the live metrics card'
        )
    for field_name in FIELDS:
        assert f'telemetry_{field_name}_completeness_pct' in report_template, (
            f'_report_table.html completeness table missing {field_name}'
        )
    views_src = (GPU_MONITOR_DIR / 'dashboard' / 'views.py').read_text(encoding='utf-8')
    assert "'tx_throughput', 'rx_throughput'," in views_src, (
        'the report raw GPU scan (values) must include tx_throughput and rx_throughput'
    )
    coverage_block = views_src.split('gpu_coverage_fields = (', 1)[1].split(')', 1)[0]
    for field_name in FIELDS:
        assert field_name in coverage_block, (
            f'gpu_coverage_fields missing {field_name} - completeness would show nothing'
        )
    assert '_time_weighted_mean' in views_src, (
        'report throughput average must use the duration-weighted helper'
    )
    for field_name in FIELDS:
        assert f"Avg('{field_name}')" not in views_src, (
            f"views.py must not use Avg('{field_name}'): the report window mixes 1-minute, "
            '15-minute and 1-hour rows, so a plain SQL average over-weights the raw tier'
        )
    print('ok 11: report tab renders throughput rows (weighted avg + max) with completeness')

    # 12. GPU Percentiles rows for PCIe throughput
    percentile_block = views_src.split('gpu_percentile_fields = (', 1)[1].split(')', 1)[0]
    for field_name in FIELDS:
        assert field_name in percentile_block, (
            f'gpu_percentile_fields missing {field_name} - no P50/P95/P99 in the report'
        )
        for suffix in ('p50', 'p95', 'p99'):
            assert f'{field_name}_{suffix}' in report_template, (
                f'_report_table.html GPU Percentiles missing {field_name}_{suffix}'
            )
        assert f'{field_name}_p50|kbs_to_mbs' in report_template, (
            f'{field_name} percentiles must be shown in MB/s via kbs_to_mbs'
        )
    assert 'if field not in gpu_robust_metric_labels:' in views_src, (
        'robust stats loop must skip percentile-only fields (throughput) instead of KeyError'
    )
    print('ok 12: report GPU Percentiles renders throughput P50/P95/P99 in MB/s')

    print('PCIE_THROUGHPUT_DEFENSE_OK')


if __name__ == '__main__':
    main()