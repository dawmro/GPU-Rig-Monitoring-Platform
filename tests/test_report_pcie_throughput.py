"""Report tab PCIe TX/RX throughput — standalone verification.

The dev Postgres role lacks CREATEDB, so `manage.py test` cannot create a test
database here. This script follows the tests/ convention: it runs against the
dev database, creates its own rig + samples, asserts the report context, and
deletes everything it created.

SAFETY: every delete is scoped to this script's own rig_uuid, and the script
asserts the number of GPUMetric rows belonging to other rigs is unchanged before
it exits - a table-wide delete here would destroy the dev database's history.

Verifies:
  1. _time_weighted_mean weights samples by observed interval, not by row count.
  2. The report context exposes gpu_tx/rx_throughput_avg + _max and the
     telemetry_*_throughput_completeness_pct keys for a 24h window.
  3. A 7d window that mixes raw (1-min) and tier-2 (15-min) rows returns the
     duration-weighted average, not the row-count average.
  4. Pre-1.23 agents (NULL throughput) yield None averages/maxima, 0.0%
     completeness — the template prints an em dash instead of a value.
  5. The template renders the two rows with kbs_to_mbs and both completeness
     rows; the raw scan and completeness field lists include both columns.

Run:
    set -a; . /opt/gpu_monitor/.env; set +a
    /opt/gpu_monitor/venv/bin/python tests/test_report_pcie_throughput.py
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import GPU_MONITOR_DIR  # noqa: E402

sys.path.insert(0, str(GPU_MONITOR_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')

import django  # noqa: E402
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

from dashboard.views import _build_report_context, _time_weighted_mean  # noqa: E402
from metrics_app.models import GPUMetric, MetricSnapshot  # noqa: E402
from rigs.models import Rig  # noqa: E402

TEMPLATE_PATH = GPU_MONITOR_DIR / 'templates' / 'dashboard' / '_report_table.html'
VIEWS_PATH = GPU_MONITOR_DIR / 'dashboard' / 'views.py'


def check_time_weighted_mean():
    base = timezone.now()
    rows = [
        {'timestamp': base, 'tx_throughput': 1000},
        {'timestamp': base + timedelta(seconds=60), 'tx_throughput': 1000},
        {'timestamp': base + timedelta(seconds=120), 'tx_throughput': 1000},
        {'timestamp': base + timedelta(seconds=780), 'tx_throughput': 500},
    ]
    end = base + timedelta(seconds=780 + 3600)

    weighted = _time_weighted_mean(rows, 'tx_throughput', end)
    # weights: 60, 60, 660, 3600
    expected = (1000 * 60 + 1000 * 60 + 1000 * 660 + 500 * 3600) / 4380
    plain = sum(r['tx_throughput'] for r in rows) / len(rows)
    assert abs(weighted - expected) < 1e-6, (weighted, expected)
    assert abs(weighted - plain) > 1.0, 'weighted mean must differ from the row-count mean'
    assert abs(weighted - 589.0411) < 0.01, weighted

    # Missing values are skipped; the gap is still measured on the timeline.
    sparse = [
        {'timestamp': base, 'tx_throughput': None},
        {'timestamp': base + timedelta(seconds=60), 'tx_throughput': 2048},
    ]
    assert _time_weighted_mean(sparse, 'tx_throughput', base + timedelta(seconds=120)) == 2048
    assert _time_weighted_mean(sparse, 'rx_throughput', base + timedelta(seconds=120)) is None

    # A long outage contributes at most one hour (same cap as coverage stats).
    gap_rows = [
        {'timestamp': base, 'tx_throughput': 100},
        {'timestamp': base + timedelta(hours=10), 'tx_throughput': 1000},
    ]
    capped = _time_weighted_mean(gap_rows, 'tx_throughput', base + timedelta(hours=10, seconds=3600))
    assert abs(capped - 550.0) < 1e-6, capped  # 3600s at 100, 3600s at 1000

    # A zero rate is a value, not a missing one.
    assert _time_weighted_mean(
        [{'timestamp': base, 'tx_throughput': 0}], 'tx_throughput',
        base + timedelta(seconds=60),
    ) == 0.0
    print('ok 1: _time_weighted_mean weights by interval, skips NULL, caps gaps, keeps 0')


def check_template_and_source():
    template = TEMPLATE_PATH.read_text(encoding='utf-8')
    for needle in (
        'gpu_tx_throughput_avg', 'gpu_tx_throughput_max',
        'gpu_rx_throughput_avg', 'gpu_rx_throughput_max',
        'telemetry_tx_throughput_completeness_pct',
        'telemetry_rx_throughput_completeness_pct',
        'PCIe TX Throughput', 'PCIe RX Throughput',
        'tx_throughput_p50', 'tx_throughput_p95', 'tx_throughput_p99',
        'rx_throughput_p50', 'rx_throughput_p95', 'rx_throughput_p99',
    ):
        assert needle in template, f'_report_table.html missing {needle}'
    assert 'gpu_tx_throughput_avg|kbs_to_mbs' in template, 'TX average not converted with kbs_to_mbs'
    assert 'gpu_rx_throughput_avg|kbs_to_mbs' in template, 'RX average not converted with kbs_to_mbs'

    views = VIEWS_PATH.read_text(encoding='utf-8')
    assert "'tx_throughput', 'rx_throughput'," in views, 'raw GPU scan missing throughput columns'
    assert "gpu_coverage_fields = (" in views
    coverage_block = views.split('gpu_coverage_fields = (', 1)[1].split(')', 1)[0]
    for field_name in ('tx_throughput', 'rx_throughput'):
        assert field_name in coverage_block, f'completeness list missing {field_name}'
    assert 'gpu_agg' not in coverage_block
    print('ok 2: template rows + kbs_to_mbs + raw/coverage field registration')


def make_rows(rig, snapshot, samples, gpu_index=0, tx_key='tx_throughput'):
    return [
        GPUMetric(
            snapshot=snapshot,
            rig_uuid=rig.uuid,
            timestamp=timestamp,
            gpu_index=gpu_index,
            model='RTX 4090',
            gpu_uuid=f'GPU-{gpu_index:012d}',
            gpu_temp_c=65.0,
            gpu_util_pct=80.0,
            power_draw_w=300.0,
            **{tx_key: value},
        )
        for timestamp, value in samples
    ]


def check_report_context(now):
    User = get_user_model()
    user = None
    rig = None
    foreign_rows_before = None
    try:
        # accounts_user.email carries a unique index: always give the fixture its own
        # address and drop the row if a previous interrupted run left it behind.
        User.objects.filter(username='report-pcie-test').delete()
        user = User.objects.create_user(
            username='report-pcie-test', email='report-pcie-test@example.invalid', password='x',
        )
        rig = Rig.objects.create(owner=user, name='Report PCIe Test Rig')
        # Guard: this script must never touch rows that belong to another rig.
        foreign_rows_before = GPUMetric.objects.exclude(rig_uuid=rig.uuid).count()
        snapshot = MetricSnapshot.objects.create(
            rig_uuid=rig.uuid, timestamp=now - timedelta(minutes=20),
            cpu_utilization_pct=10.0, has_active_job=False,
        )

        # 24h window: two raw samples, 5 minutes apart, 1024 and 2048 KB/s.
        GPUMetric.objects.bulk_create(make_rows(rig, snapshot, [
            (now - timedelta(minutes=10), 1024),
            (now - timedelta(minutes=5), 2048),
        ]))
        context = _build_report_context(rig.uuid, str(rig.uuid), 24)
        device = context['gpu_devices'][0]
        assert abs(device['gpu_tx_throughput_avg'] - 1536) < 5, device['gpu_tx_throughput_avg']
        assert device['gpu_tx_throughput_max'] == 2048, device['gpu_tx_throughput_max']
        assert device['gpu_rx_throughput_avg'] is None, 'RX must be None when only TX is stored'
        assert device['gpu_rx_throughput_max'] is None
        assert device['telemetry_tx_throughput_completeness_pct'] == 100.0, device.get(
            'telemetry_tx_throughput_completeness_pct')
        assert device['telemetry_rx_throughput_completeness_pct'] == 0.0
        # Percentiles come from the same raw scan (2 samples: 1024 and 2048 KB/s)
        assert device['tx_throughput_p50'] == 1536.0, device['tx_throughput_p50']
        # linear interpolation between the two stored samples (1024 -> 2048)
        assert abs(device['tx_throughput_p95'] - 1996.8) < 0.01, device['tx_throughput_p95']
        assert abs(device['tx_throughput_p99'] - 2037.76) < 0.01, device['tx_throughput_p99']
        assert device['rx_throughput_p50'] is None, 'RX percentiles must be None without RX data'
        print('ok 3: 24h context exposes throughput avg/max, p50/p95/p99 + completeness keys')

        # 7d window mixing 1-min raw rows (last hour) with 15-min tier-2 rows.
        # Scoped delete: only this fixture's rows may ever be removed.
        GPUMetric.objects.filter(rig_uuid=rig.uuid).delete()
        rows = []
        for minute in range(60):
            rows.append((now - timedelta(minutes=minute), 1000))
        for quarter in range(1, 4 * 24 * 6):  # 6 days of 15-min buckets
            rows.append((now - timedelta(hours=1, minutes=15 * quarter), 0))
        GPUMetric.objects.bulk_create(make_rows(rig, snapshot, rows))

        context7 = _build_report_context(rig.uuid, str(rig.uuid), 168)
        device7 = context7['gpu_devices'][0]
        weighted7 = device7['gpu_tx_throughput_avg']
        # 1 hour at 1000 KB/s over 7 days -> ~5.95 KB/s if weighted correctly.
        # A row-count average would be ~1000 * 60 / (60 + 576) ~= 94 KB/s.
        assert weighted7 is not None, 'weighted average missing for 7d window'
        assert 4.0 < weighted7 < 8.0, f'expected ~5.95 KB/s (weighted), got {weighted7}'
        assert device7['gpu_tx_throughput_max'] == 1000, device7['gpu_tx_throughput_max']
        print(f'ok 4: 7d mixed-tier weighted avg = {weighted7:.2f} KB/s (row-count avg would be ~94)')

        # Pre-1.23 agent: NULL throughput -> None, 0% completeness.
        GPUMetric.objects.filter(rig_uuid=rig.uuid).delete()
        GPUMetric.objects.bulk_create(make_rows(
            rig, snapshot, [(now - timedelta(minutes=30), None), (now - timedelta(minutes=15), None)],
        ))
        context_old = _build_report_context(rig.uuid, str(rig.uuid), 24)
        old_device = context_old['gpu_devices'][0]
        assert old_device['gpu_tx_throughput_avg'] is None
        assert old_device['gpu_tx_throughput_max'] is None
        assert old_device['gpu_rx_throughput_avg'] is None
        assert old_device['telemetry_tx_throughput_completeness_pct'] == 0.0
        assert old_device['tx_throughput_p50'] is None, 'NULL throughput must not yield percentiles'
        assert old_device['tx_throughput_p99'] is None
        print('ok 5: NULL throughput (pre-1.23 agent) -> None avg/max/percentiles, 0.00% completeness')
    finally:
        if rig is not None:
            GPUMetric.objects.filter(rig_uuid=rig.uuid).delete()
            MetricSnapshot.objects.filter(rig_uuid=rig.uuid).delete()
            Rig.objects.filter(pk=rig.pk).delete()
            assert GPUMetric.objects.exclude(rig_uuid=rig.uuid).count() == foreign_rows_before, (
                'the test deleted GPUMetric rows it did not create (use rig-scoped deletes)'
            )
        if user is not None:
            User.objects.filter(pk=user.pk).delete()


def main():
    now = timezone.now()
    check_template_and_source()
    check_time_weighted_mean()
    check_report_context(now)
    print('REPORT_PCIE_THROUGHPUT_OK')


if __name__ == '__main__':
    main()
