import hashlib
import logging
from rest_framework import serializers, status
from django.db import transaction
from django.utils import timezone
from django.core.cache import cache
from django.conf import settings
from .models import MetricSnapshot, GPUMetric, StorageMetric, NetworkMetric, LatestDockerContainer, LatestSnapshot, RigStatusEvent
from rigs.models import Rig
from dashboard.views import _json_get

logger = logging.getLogger(__name__)

# Chart cache invalidation is now done by bumping a version counter
# (chart_v_{rig_uuid}) in the serializer. The view's cache key embeds
# this version, so old keys become unreachable. No need for explicit
# per-metric / per-range cache.delete() calls.


def invalidate_report_caches(rig_uuid):
    """Drop cached report HTML for every range and every active language."""
    for hours in (24, 168, 720):
        cache.delete_many(
            [f'report_{rig_uuid}_{hours}_{lang}' for lang, _ in settings.LANGUAGES]
        )


class IngestSerializer(serializers.Serializer):
    rig_uuid = serializers.UUIDField()
    rig_name = serializers.CharField(required=False, default='')
    schema_version = serializers.CharField(default='1.0')  # Lowest accepted; agents always send current version
    agent_version = serializers.CharField(default='')  # Agents always send; empty if missing
    timestamp = serializers.DateTimeField()
    metrics = serializers.JSONField(required=False, default=dict)
    motherboard = serializers.JSONField(required=False, default=dict)
    software = serializers.JSONField(required=False, default=dict)
    errors = serializers.ListField(required=False, default=list)
    power = serializers.JSONField(required=False, default=dict)
    has_active_job = serializers.BooleanField(required=False, default=False)

    def validate_schema_version(self, value):
            if value not in ('1.0', '1.1', '1.2', '1.3', '1.4', '1.5', '1.6', '1.7', '1.8', '1.9', '1.10', '1.11', '1.12', '1.13', '1.14', '1.15', '1.16', '1.17', '1.18', '1.19', '1.20', '1.21', '1.22', '1.23'):
                raise serializers.ValidationError(f"Unsupported schema_version: {value}")
            return value


def process_ingest(rig_uuid, data, owner_id, rig=None, enrolled_by_key_changed=False):
    """Process an ingestion payload. Returns (response_data, status_code)."""
    serializer = IngestSerializer(data=data)
    if not serializer.is_valid():
        return {'status': 'error', 'message': serializer.errors}, status.HTTP_400_BAD_REQUEST

    validated = serializer.validated_data
    rig_uuid = str(validated['rig_uuid'])
    ts = validated['timestamp']
    schema_version = validated['schema_version']
    metrics_data = validated.get('metrics', {})
    motherboard_data = validated.get('motherboard', {})
    software_data = validated.get('software', {})
    errors_data = validated.get('errors', [])
    power_data = validated.get('power', {})

    # Filter out "no errors" placeholder entries from agents
    # Some agents send [{"source": "kernel", "message": "-- No entries --", "timestamp": ""}]
    # when there are no real errors — these must not be counted or stored
    NO_ERROR_MESSAGES = {'-- No entries --', 'No entries', '', None}
    real_errors = [
        e for e in errors_data
        if e.get('message', '').strip() not in NO_ERROR_MESSAGES
    ]

    cpu = metrics_data.get('cpu', {})
    memory = metrics_data.get('memory', {})
    gpu_list = metrics_data.get('gpus', [])
    gpu_process_list = metrics_data.get('gpu_processes', [])
    storage_list = metrics_data.get('storage', [])
    network_list = metrics_data.get('network', [])
    docker_containers = metrics_data.get('docker_containers', [])
    top_processes = metrics_data.get('top_processes')

    # Extract per-core CPU data from payload (schema 1.20+)
    cpu_per_core = cpu.get('utilization_per_core_pct', [])
    cpu_temp_per_core = cpu.get('temp_per_core_c', [])
    # Cast freq_per_core to int (current MHz only, simplified from objects)
    # Backward compatible: handle both new format (int) and old format (dict with current_mhz)
    cpu_freq_per_core_raw = cpu.get('freq_per_core', [])
    cpu_freq_per_core = []
    for f in cpu_freq_per_core_raw:
        if f is None:
            cpu_freq_per_core.append(None)
        elif isinstance(f, dict):
            # Old format: {"current_mhz": 3400.5, "min_mhz": 800.0, "max_mhz": 3800.0}
            val = f.get('current_mhz')
            cpu_freq_per_core.append(int(round(val)) if val is not None else None)
        elif isinstance(f, (int, float)):
            # New format: simple integer/float
            cpu_freq_per_core.append(int(round(f)))
        else:
            cpu_freq_per_core.append(None)

    # Fetch previous LatestSnapshot ONCE for ALL delta calculations (storage, network, GPU).
    # Rig is guaranteed to exist by this point (created/updated in view before serializer).
    # Rig_uuid is PK on LatestSnapshot, so .get() is correct.
    try:
        prev_ls = LatestSnapshot.objects.get(rig_uuid=rig_uuid)
    except LatestSnapshot.DoesNotExist:
        prev_ls = None

    # Storage delta calculation baseline
    prev_storage_read_bytes_total = []
    prev_storage_write_bytes_total = []
    prev_storage_read_iops_total = []
    prev_storage_write_iops_total = []
    prev_storage_busy_time_ms_total = []
    prev_storage_timestamp = None
    prev_network_rx_bytes = []
    prev_network_tx_bytes = []
    storage_devices_prev = []
    network_interfaces_prev = []
    if prev_ls:
        storage_devices_prev = list(prev_ls.storage_devices_json or [])
        network_interfaces_prev = list(prev_ls.network_interfaces_json or [])
        prev_storage_read_bytes_total = list(prev_ls.storage_read_bytes_total_json or [])
        prev_storage_write_bytes_total = list(prev_ls.storage_write_bytes_total_json or [])
        prev_storage_read_iops_total = list(prev_ls.storage_read_iops_total_json or [])
        prev_storage_write_iops_total = list(prev_ls.storage_write_iops_total_json or [])
        prev_storage_busy_time_ms_total = list(prev_ls.storage_busy_time_ms_total_json or [])
        prev_storage_timestamp = prev_ls.timestamp
        prev_network_rx_bytes = list(prev_ls.network_rx_bytes_json or [])
        prev_network_tx_bytes = list(prev_ls.network_tx_bytes_json or [])

    try:
        with transaction.atomic():
            # Upsert metric snapshot with idempotency
            # Build defaults dict, only including model fields that exist
            # (graceful handling when migration hasn't been applied yet)
            defaults = {
                'cpu_utilization_pct': cpu.get('utilization_pct'),
                'cpu_temp_c': cpu.get('temp_c'),
                'cpu_load_avg_json': cpu.get('load_avg', []),
                'cpu_freq_current_mhz': cpu.get('freq', {}).get('current_mhz') if cpu.get('freq') else None,
                'cpu_freq_min_mhz': cpu.get('freq', {}).get('min_mhz') if cpu.get('freq') else None,
                'cpu_freq_max_mhz': cpu.get('freq', {}).get('max_mhz') if cpu.get('freq') else None,
                # NEW: Per-core CPU metrics
                'cpu_utilization_per_core_json': cpu_per_core,
                'cpu_temp_per_core_json': cpu_temp_per_core,
                'cpu_freq_per_core_json': cpu_freq_per_core,
                'mem_total_bytes': memory.get('total_bytes'),
                'mem_used_bytes': memory.get('used_bytes'),
                'mem_free_bytes': memory.get('free_bytes'),
                'mem_cached_bytes': memory.get('cached_bytes'),
                'swap_used_bytes': memory.get('swap_used_bytes'),
                'swap_total_bytes': memory.get('swap_total_bytes'),
                'uptime_s': software_data.get('uptime_s'),
                'error_count': len(real_errors),
                # Power data from agent (PSU efficiency already factored in)
                'cpu_power_w': power_data.get('cpu_power_w') if power_data else None,
                'total_system_power_w': power_data.get('total_power_w') if power_data else None,
                'cpu_to_gpu_power_ratio': power_data.get('cpu_to_gpu_power_ratio') if power_data else None,
                # Job status: mapped 0/1 for AVG aggregation in chart buckets
                'has_active_job': validated.get('has_active_job', False),
            }
            snapshot, created = MetricSnapshot.objects.update_or_create(
                rig_uuid=rig_uuid,
                schema_version=schema_version,
                timestamp=ts,
                defaults=defaults,
            )

            # Store per-GPU metrics AND build summary arrays in one loop
            gpu_uuids = []
            gpu_models = []
            gpu_board_part_numbers = []
            gpu_subvendors = []
            gpu_temps = []
            gpu_utils = []
            gpu_mem_controller_utils = []
            gpu_fans = []
            gpu_core_clocks = []
            gpu_mem_clocks = []
            gpu_mem_used = []
            gpu_mem_total = []
            gpu_mem_util_pcts = []
            gpu_mem_free = []
            gpu_power_draws = []
            gpu_power_limits = []
            gpu_pcie_gen = []
            gpu_pcie_max_gen = []
            gpu_pcie_width = []
            gpu_pcie_max_width = []
            # NEW: PCIe throughput arrays (schema 1.23), one entry per GPU, same
            # order as gpu_index (None for agents that do not send the keys)
            gpu_tx_throughput = []
            gpu_rx_throughput = []
            # Phase 2 static identifiers arrays
            gpu_vbios = []
            gpu_pci_bus_ids = []
            gpu_architecture = []
            gpu_bus_type = []
            gpu_board_ids = []
            gpu_serials = []
            gpu_pci_subsystems = []
            gpu_inforom = []
            # Phase 3 performance / thermal / topology arrays
            gpu_thermal_thresholds = []
            gpu_pstates_util = []
            gpu_max_clocks = []
            gpu_mig_modes = []
            gpu_bar1_mb = []

            # prev_ls already fetched above for storage/network deltas (rig_uuid is PK)
            # Reuse it for GPU cooling efficiency calculations
            # If no LatestSnapshot exists yet (first heartbeat), prev_ls will be None
            # and cooling metrics will be skipped (None stored)

            for idx, gpu in enumerate(gpu_list):
                # Compute Cooling Efficiency Index and Fan-Adjusted Cooling Response Index
                # from previous snapshot (if available)
                MIN_POWER_DELTA_W = 1.0

                prev_idx = gpu.get('gpu_index', idx) if 'gpu_index' in gpu else idx

                prev_gpu_temp = (
                    prev_ls.gpu_temps_json[prev_idx]
                    if prev_ls and prev_ls.gpu_temps_json and prev_idx < len(prev_ls.gpu_temps_json)
                    else None
                )

                prev_gpu_power = (
                    prev_ls.gpu_power_draws_json[prev_idx]
                    if prev_ls and prev_ls.gpu_power_draws_json and prev_idx < len(prev_ls.gpu_power_draws_json)
                    else None
                )

                prev_gpu_fan = (
                    prev_ls.gpu_fans_json[prev_idx]
                    if prev_ls and prev_ls.gpu_fans_json and prev_idx < len(prev_ls.gpu_fans_json)
                    else None
                )

                curr_gpu_temp = gpu.get('temp_c')
                curr_gpu_power = gpu.get('power_draw_w')
                curr_gpu_fan = gpu.get('fan_speed_pct')

                cooling_efficiency_index = 0.0
                fan_adjusted_cooling_response = 0.0

                if (
                    prev_gpu_temp is not None
                    and prev_gpu_power is not None
                    and curr_gpu_temp is not None
                    and curr_gpu_power is not None
                ):
                    delta_temp = curr_gpu_temp - prev_gpu_temp
                    delta_power = curr_gpu_power - prev_gpu_power

                    if abs(delta_power) < MIN_POWER_DELTA_W:
                        effective_delta_power = MIN_POWER_DELTA_W
                    else:
                        effective_delta_power = delta_power

                    cooling_efficiency_index = (
                        delta_temp / effective_delta_power
                    )

                if (
                    prev_gpu_temp is not None
                    and prev_gpu_power is not None
                    and prev_gpu_fan is not None
                    and curr_gpu_temp is not None
                    and curr_gpu_power is not None
                    and curr_gpu_fan is not None
                ):
                    delta_temp = curr_gpu_temp - prev_gpu_temp
                    delta_power = curr_gpu_power - prev_gpu_power
                    delta_fan = curr_gpu_fan - prev_gpu_fan

                    if abs(delta_power) < MIN_POWER_DELTA_W:
                        effective_delta_power = MIN_POWER_DELTA_W
                    else:
                        effective_delta_power = delta_power

                    fan_adjustment = 1.0 + (delta_fan / 100.0)

                    if fan_adjustment <= 0.0:
                        # A 100-percentage-point fan-speed decrease produces
                        # a zero adjustment factor. Avoid division by zero.
                        fan_adjusted_cooling_response = 0.0
                    
                        logger.debug(
                            'Fan-adjusted cooling response set to 0.0: '
                            'gpu_index=%d delta_fan=%s fan_adjustment=%s',
                            idx,
                            delta_fan,
                            fan_adjustment,
                        )
                    else:
                        fan_adjusted_cooling_response = (
                            (delta_temp / effective_delta_power)
                            / fan_adjustment
                        )

                GPUMetric.objects.update_or_create(
                    rig_uuid=rig_uuid,
                    timestamp=ts,
                    gpu_index=idx,
                    defaults={
                        'snapshot': snapshot,
                        'model': gpu.get('model', ''),
                        'gpu_board_part_number': gpu.get('gpu_board_part_number', ''),
                        'gpu_subvendor': gpu.get('gpu_subvendor', ''),
                         # Phase 2 static identifiers
                         'gpu_vbios': gpu.get('gpu_vbios', ''),
                         'pci_bus_id': gpu.get('pci_bus_id', ''),
                         'gpu_architecture': gpu.get('gpu_architecture', ''),
                         'gpu_bus_type': gpu.get('gpu_bus_type', ''),
                         'gpu_board_id': gpu.get('gpu_board_id') if gpu.get('gpu_board_id') is not None else 0,
                         'gpu_serial': gpu.get('gpu_serial', ''),
                         'gpu_pci_subsystem': gpu.get('gpu_pci_subsystem', ''),
                         'gpu_inforom': gpu.get('gpu_inforom'),
                        # Phase 3 performance / thermal / topology
                        'gpu_thermal_thresholds': gpu.get('gpu_thermal_thresholds') or {},
                        'gpu_pstates_util':        gpu.get('gpu_pstates_util') or {},
                        'gpu_max_clocks':          gpu.get('gpu_max_clocks') or {},
                        'gpu_mig_mode':            (gpu.get('gpu_mig_mode') if gpu.get('gpu_mig_mode') is not None else 0),
                        'gpu_bar1_mb':             gpu.get('gpu_bar1_mb') or {},
                        'gpu_util_pct': gpu.get('gpu_util_pct'),
                        'mem_controller_util_pct': gpu.get('mem_controller_util_pct'),
                        'gpu_temp_c': gpu.get('temp_c'),
                        'fan_speed_pct': gpu.get('fan_speed_pct'),
                        'mem_total_mb': gpu.get('mem_total_mb'),
                        'mem_used_mb': gpu.get('mem_used_mb'),
                        'mem_free_mb': gpu.get('mem_free_mb'),
                        'mem_util_pct': gpu.get('mem_util_pct'),
                        'power_draw_w': gpu.get('power_draw_w'),
                        'power_limit_w': gpu.get('power_limit_w'),
                        'pcie_current_gen': gpu.get('pcie_current_gen'),
                        'pcie_max_gen': gpu.get('pcie_max_gen'),
                        'pcie_current_width': gpu.get('pcie_current_width'),
                        'pcie_max_width': gpu.get('pcie_max_width'),
                        # NEW: PCIe throughput KB/s (schema 1.23)
                        'tx_throughput': gpu.get('tx_throughput'),
                        'rx_throughput': gpu.get('rx_throughput'),
                        'gpu_core_clock_mhz': gpu.get('gpu_core_clock_mhz'),
                        'gpu_uuid': (lambda v: v.replace('GPU-', '') if v.startswith('GPU-') else v)(gpu.get('uuid', '')) or '',
                        'gpu_mem_clock_mhz': gpu.get('gpu_mem_clock_mhz'),
                        # NEW: VRAM Bandwidth Saturation Index (agent-computed, schema 1.21+)
                        'vram_bandwidth_saturation': gpu.get('vram_bandwidth_saturation'),
                        # NEW: Cooling Efficiency Index and Fan-Adjusted Cooling Response
                        'cooling_efficiency_index': cooling_efficiency_index,
                        'fan_adjusted_cooling_response': fan_adjusted_cooling_response,
                    },
                )
                # Build summary arrays for LatestSnapshot
                gpu_uuids.append(gpu.get('uuid', ''))
                gpu_models.append(gpu.get('model', ''))
                # Static GPU identifiers (AIB board part number)
                gpu_board_part_numbers.append(gpu.get('gpu_board_part_number') or '')
                # AIB subvendor (board partner, e.g. MSI/ASUS/Gigabyte)
                gpu_subvendors.append(gpu.get('gpu_subvendor') or '')
                # Phase 2 static identifiers
                gpu_vbios.append(gpu.get('gpu_vbios') or '')
                gpu_pci_bus_ids.append(gpu.get('pci_bus_id') or '')
                gpu_architecture.append(gpu.get('gpu_architecture') or '')
                gpu_bus_type.append(gpu.get('gpu_bus_type') or '')
                # Board ID defaults to 0 if not present
                board_id_val = gpu.get('gpu_board_id')
                gpu_board_ids.append(board_id_val if board_id_val is not None else 0)
                gpu_serials.append(gpu.get('gpu_serial') or '')
                gpu_pci_subsystems.append(gpu.get('gpu_pci_subsystem') or '')
                gpu_inforom.append(gpu.get('gpu_inforom') or {})
                # Phase 3 performance / thermal / topology
                gpu_thermal_thresholds.append(gpu.get('gpu_thermal_thresholds') or {})
                gpu_pstates_util.append(gpu.get('gpu_pstates_util') or {})
                gpu_max_clocks.append(gpu.get('gpu_max_clocks') or {})
                gpu_mig_modes.append(gpu.get('gpu_mig_mode') if gpu.get('gpu_mig_mode') is not None else 0)
                gpu_bar1_mb.append(gpu.get('gpu_bar1_mb') or {})
                gpu_temps.append(gpu.get('temp_c'))
                gpu_utils.append(gpu.get('gpu_util_pct'))
                gpu_mem_controller_utils.append(gpu.get('mem_controller_util_pct'))
                gpu_fans.append(gpu.get('fan_speed_pct'))
                gpu_core_clocks.append(gpu.get('gpu_core_clock_mhz'))
                gpu_mem_clocks.append(gpu.get('gpu_mem_clock_mhz'))
                gpu_mem_used.append(gpu.get('mem_used_mb'))
                gpu_mem_total.append(gpu.get('mem_total_mb'))
                gpu_mem_util_pcts.append(gpu.get('mem_util_pct'))
                gpu_mem_free.append(gpu.get('mem_free_mb'))
                gpu_power_draws.append(gpu.get('power_draw_w'))
                gpu_power_limits.append(gpu.get('power_limit_w'))
                gpu_pcie_gen.append(gpu.get('pcie_current_gen'))
                gpu_pcie_max_gen.append(gpu.get('pcie_max_gen'))
                gpu_pcie_width.append(gpu.get('pcie_current_width'))
                gpu_pcie_max_width.append(gpu.get('pcie_max_width'))
                gpu_tx_throughput.append(gpu.get('tx_throughput'))
                gpu_rx_throughput.append(gpu.get('rx_throughput'))

            # Build denormalized GPU process list for LatestSnapshot.
            # NOTE: We intentionally do NOT write to a time-series table.
            # Historical GPU process data is not used anywhere (the Live
            # Metrics page only shows the CURRENT snapshot's processes).
            # Storing 1 row per minute × N processes × 31 days would be
            # wasted storage. Processes are transient — they change every
            # minute, so old data has no analytical value. The
            # GPUProcessMetric time-series table was removed in migration
            # 0047 (it had 12 orphaned rows from before this denormalization).
            gpu_processes_for_snapshot = []
            for proc in gpu_process_list:
                gpu_processes_for_snapshot.append({
                    'gpu_index': proc.get('gpu_index', 0),
                    'pid': proc.get('pid'),
                    'process_name': proc.get('name', '')[:500],
                    'type': proc.get('type', ''),
                    'gpu_mem_mb': proc.get('gpu_mem_mb'),
                })
            gpu_process_count = len(gpu_processes_for_snapshot)

            # Store per-disk metrics with I/O delta calculation
            # Previous values come from LatestSnapshot (fetched before transaction)
            # to avoid expensive per-device queries on the timeseries table.
            # Summary arrays are built in the same loop as delta calculation.
            disk_deltas = {}  # device_name -> {read_bytes_delta, write_bytes_delta, ...}
            storage_devices = []
            storage_fstypes = []
            storage_mountpoints = []
            storage_models = []
            storage_vendors = []
            storage_serials = []
            storage_wwns = []
            storage_capacities = []
            storage_usage_pcts = []
            storage_temps = []
            storage_smart = []
            storage_read_bytes_delta = []
            storage_write_bytes_delta = []
            storage_read_iops_delta = []
            storage_write_iops_delta = []
            storage_utilization_pcts = []
            storage_read_bytes_total = []
            storage_write_bytes_total = []
            storage_read_iops_total = []
            storage_write_iops_total = []
            storage_busy_time_ms_total = []
            for disk in storage_list:
                device_name = disk.get('device', '')
                new_read_bytes = disk.get('read_bytes')
                new_write_bytes = disk.get('write_bytes')
                new_read_iops = disk.get('read_iops')
                new_write_iops = disk.get('write_iops')
                new_busy_time_ms = disk.get('busy_time_ms')

                # Calculate deltas by comparing with previous reading for this device
                read_bytes_delta = None
                write_bytes_delta = None
                read_iops_delta = None
                write_iops_delta = None
                utilization_pct = None
                try:
                    # Look up previous values from LatestSnapshot JSON arrays
                    dev_idx = storage_devices_prev.index(device_name) if device_name in storage_devices_prev else -1
                    prev_read = _json_get(prev_storage_read_bytes_total, dev_idx) if dev_idx >= 0 else None
                    prev_write = _json_get(prev_storage_write_bytes_total, dev_idx) if dev_idx >= 0 else None
                    prev_r_iops = _json_get(prev_storage_read_iops_total, dev_idx) if dev_idx >= 0 else None
                    prev_w_iops = _json_get(prev_storage_write_iops_total, dev_idx) if dev_idx >= 0 else None
                    prev_busy = _json_get(prev_storage_busy_time_ms_total, dev_idx) if dev_idx >= 0 else None
                    prev_ts = prev_storage_timestamp if prev_storage_timestamp else None

                    # Byte deltas
                    if new_read_bytes is not None and prev_read is not None:
                        read_bytes_delta = new_read_bytes - prev_read
                        if read_bytes_delta < 0:
                            read_bytes_delta = new_read_bytes  # counter wraparound
                    if new_write_bytes is not None and prev_write is not None:
                        write_bytes_delta = new_write_bytes - prev_write
                        if write_bytes_delta < 0:
                            write_bytes_delta = new_write_bytes
                    # IOPS deltas
                    if new_read_iops is not None and prev_r_iops is not None:
                        read_iops_delta = new_read_iops - prev_r_iops
                        if read_iops_delta < 0:
                            read_iops_delta = new_read_iops
                    if new_write_iops is not None and prev_w_iops is not None:
                        write_iops_delta = new_write_iops - prev_w_iops
                        if write_iops_delta < 0:
                            write_iops_delta = new_write_iops
                    # Busy time delta → utilization %
                    if new_busy_time_ms is not None and prev_busy is not None:
                        busy_time_delta_ms = new_busy_time_ms - prev_busy
                        if busy_time_delta_ms < 0:
                            busy_time_delta_ms = new_busy_time_ms
                        time_elapsed_s = (ts - prev_ts).total_seconds() if prev_ts else None
                        if time_elapsed_s and time_elapsed_s > 0:
                            utilization_pct = round(
                                busy_time_delta_ms / (time_elapsed_s * 1000) * 100, 2
                            )
                            utilization_pct = max(0.0, min(100.0, utilization_pct))
                except Exception:
                    pass

                # Store delta values for LatestSnapshot JSON arrays
                disk_deltas[device_name] = {
                    'read_bytes_delta': read_bytes_delta,
                    'write_bytes_delta': write_bytes_delta,
                    'read_iops_delta': read_iops_delta,
                    'write_iops_delta': write_iops_delta,
                    'utilization_pct': utilization_pct,
                }

                # Build storage summary arrays for LatestSnapshot (same loop)
                storage_devices.append(device_name)
                # Static hardware identifiers (None when unavailable on the rig)
                storage_models.append(disk.get('model') or '')
                storage_vendors.append(disk.get('vendor') or '')
                storage_serials.append(disk.get('serial') or '')
                storage_wwns.append(disk.get('wwn') or '')
                storage_fstypes.append(disk.get('fstype', ''))
                storage_mountpoints.append(disk.get('mountpoint', ''))
                storage_capacities.append(disk.get('capacity_bytes'))
                storage_usage_pcts.append(disk.get('usage_pct'))
                storage_temps.append(disk.get('temp_c'))
                storage_smart.append(disk.get('smart_health', ''))
                storage_read_bytes_delta.append(read_bytes_delta)
                storage_write_bytes_delta.append(write_bytes_delta)
                storage_read_iops_delta.append(read_iops_delta)
                storage_write_iops_delta.append(write_iops_delta)
                storage_utilization_pcts.append(utilization_pct)
                storage_read_bytes_total.append(new_read_bytes)
                storage_write_bytes_total.append(new_write_bytes)
                storage_read_iops_total.append(new_read_iops)
                storage_write_iops_total.append(new_write_iops)
                storage_busy_time_ms_total.append(new_busy_time_ms)

                StorageMetric.objects.update_or_create(
                    rig_uuid=rig_uuid,
                    timestamp=ts,
                    device=device_name,
                    defaults={
                        'snapshot': snapshot,
                        'mountpoint': disk.get('mountpoint', ''),
                        'fstype': disk.get('fstype', ''),
                        'capacity_bytes': disk.get('capacity_bytes'),
                        'usage_pct': disk.get('usage_pct'),
                        'temp_c': disk.get('temp_c'),
                        'smart_health': disk.get('smart_health', ''),
                        # NOTE: Cumulative counters (read_bytes, write_bytes,
                        # read_iops, write_iops, busy_time_ms) are stored
                        # ONLY in LatestSnapshot.storage_*_total_json. They
                        # are not duplicated in StorageMetric because no
                        # view reads cumulative values from the time-series
                        # table — all consumers use `*_delta` for historical
                        # data and LatestSnapshot for current state.
                        'read_bytes_delta': read_bytes_delta,
                        'write_bytes_delta': write_bytes_delta,
                        'read_iops_delta': read_iops_delta,
                        'write_iops_delta': write_iops_delta,
                        'utilization_pct': utilization_pct,
                    },
                )

            # Store per-interface metrics with traffic delta calculation
            # Previous values come from LatestSnapshot (fetched before transaction)
            network_interfaces = []
            network_ipv4s = []
            network_speeds = []
            network_rx_bytes = []
            network_tx_bytes = []
            network_rx_errors = []
            network_tx_errors = []
            for iface in network_list:
                iface_name = iface.get('interface', '')
                new_rx = iface.get('rx_bytes')
                new_tx = iface.get('tx_bytes')

                # Calculate deltas by comparing with previous reading for this interface
                rx_delta = None
                tx_delta = None
                try:
                    # Look up previous values from LatestSnapshot JSON arrays
                    iface_idx = network_interfaces_prev.index(iface_name) if iface_name in network_interfaces_prev else -1
                    prev_rx = _json_get(prev_network_rx_bytes, iface_idx) if iface_idx >= 0 else None
                    prev_tx = _json_get(prev_network_tx_bytes, iface_idx) if iface_idx >= 0 else None

                    if prev_rx is not None and new_rx is not None:
                        rx_delta = new_rx - prev_rx
                        if rx_delta < 0:
                            rx_delta = new_rx
                    if prev_tx is not None and new_tx is not None:
                        tx_delta = new_tx - prev_tx
                        if tx_delta < 0:
                            tx_delta = new_tx
                except Exception:
                    pass

                NetworkMetric.objects.update_or_create(
                    rig_uuid=rig_uuid,
                    timestamp=ts,
                    interface=iface_name,
                    defaults={
                        'snapshot': snapshot,
                        # NOTE: 'ipv4' and 'link_speed_mbps' were removed from
                        # NetworkMetric in migration 0050. These static fields
                        # are stored only in LatestSnapshot.network_ipv4s_json
                        # and network_speeds_json (current state for Live
                        # Metrics display). No chart or report ever read them
                        # from the time-series table.
                        'rx_bytes': new_rx,
                        'tx_bytes': new_tx,
                        'rx_bytes_delta': rx_delta,
                        'tx_bytes_delta': tx_delta,
                        'rx_errors': iface.get('rx_errors'),
                        'tx_errors': iface.get('tx_errors'),
                    },
                )

                # Build network summary arrays for LatestSnapshot (same loop)
                network_interfaces.append(iface_name)
                network_ipv4s.append(iface.get('ipv4', ''))
                network_speeds.append(iface.get('link_speed_mbps'))
                network_rx_bytes.append(new_rx)
                network_tx_bytes.append(new_tx)
                network_rx_errors.append(iface.get('rx_errors', 0))
                network_tx_errors.append(iface.get('tx_errors', 0))

            # Store latest container snapshot (for Live Metrics display)
            # Strategy: validate all container data first, then DELETE all old
            # rows in one query, then bulk_create the new ones in one query.
            # This reduces N+1 queries (was 1 DELETE + N INSERTs per heartbeat)
            # to just 1 DELETE + 1 INSERT.
            #
            # Per-container validation: invalid container data is logged and
            # skipped (NOT failed) to prevent transaction rollback. This
            # matches the previous behavior where individual container errors
            # did not break the entire ingest.
            seen_container_ids = set()
            valid_containers = []
            for container in docker_containers:
                container_id = container.get('container_id')
                if not container_id or container_id in seen_container_ids:
                    continue
                seen_container_ids.add(container_id)
                try:
                    valid_containers.append(LatestDockerContainer(
                        rig_uuid=rig_uuid,
                        container_id=container_id,
                        name=container.get('name', ''),
                        image=container.get('image', ''),
                        status=container.get('status', ''),
                        created=container.get('created', ''),
                        status_text=container.get('status_text', ''),
                        manifest_json=container.get('manifest', {}),
                        logs_json=container.get('logs', []),
                    ))
                except Exception as e:
                    logging.getLogger('serializer').warning(
                        'Skipping invalid container %s: %s', container_id, e
                    )

            if valid_containers:
                LatestDockerContainer.objects.filter(rig_uuid=rig_uuid).delete()
                # One query inserts all containers at once
                LatestDockerContainer.objects.bulk_create(
                    valid_containers, ignore_conflicts=True
                )

            # Update latest snapshot (denormalized)
            ls_defaults = {
                'schema_version': schema_version,
                'timestamp': ts,
                # CPU dynamic
                'cpu_utilization_pct': cpu.get('utilization_pct'),
                'cpu_temp_c': cpu.get('temp_c'),
                'cpu_load_avg_json': cpu.get('load_avg', []),
                'cpu_freq_current_mhz': cpu.get('freq', {}).get('current_mhz') if cpu.get('freq') else None,
                'cpu_freq_min_mhz': cpu.get('freq', {}).get('min_mhz') if cpu.get('freq') else None,
                'cpu_freq_max_mhz': cpu.get('freq', {}).get('max_mhz') if cpu.get('freq') else None,
                # NEW: Per-core CPU metrics
                'cpu_utilization_per_core_json': cpu_per_core,
                'cpu_temp_per_core_json': cpu_temp_per_core,
                'cpu_freq_per_core_json': cpu_freq_per_core,
                # CPU static (updated in-place — can change on CPU swap)
                'cpu_model': cpu.get('model', ''),
                'cpu_physical_cores': cpu.get('physical_cores'),
                'cpu_logical_cores': cpu.get('logical_cores'),
                # Memory dynamic
                'mem_used_bytes': memory.get('used_bytes'),
                'mem_free_bytes': memory.get('free_bytes'),
                'mem_cached_bytes': memory.get('cached_bytes'),
                'swap_used_bytes': memory.get('swap_used_bytes'),
                # Memory static (updated in-place — can change on RAM upgrade)
                'mem_total_bytes': memory.get('total_bytes'),
                'swap_total_bytes': memory.get('swap_total_bytes'),
                # Motherboard (updated in-place — can change on mobo swap)
                'motherboard_json': motherboard_data,
                # Software (updated in-place — can change on OS/driver update)
                'software_json': software_data,
                'agent_version': validated.get('agent_version', '1.0.0'),
                # GPU
                'gpu_count': len(gpu_list),
                'gpu_uuids_json': gpu_uuids,
                'gpu_models_json': gpu_models,
                'gpu_board_part_numbers_json': gpu_board_part_numbers,
                'gpu_subvendors_json': gpu_subvendors,
                'gpu_temps_json': gpu_temps,
                'gpu_utils_json': gpu_utils,
                'gpu_mem_controller_utils_json': gpu_mem_controller_utils,
                'gpu_fans_json': gpu_fans,
                'gpu_core_clocks_json': gpu_core_clocks,
                'gpu_mem_clocks_json': gpu_mem_clocks,
                'gpu_mem_used_json': gpu_mem_used,
                'gpu_mem_total_json': gpu_mem_total,
                'gpu_mem_util_pcts_json': gpu_mem_util_pcts,
                'gpu_mem_free_json': gpu_mem_free,
                'gpu_power_draws_json': gpu_power_draws,
                'gpu_power_limits_json': gpu_power_limits,
                'gpu_pcie_gen_json': gpu_pcie_gen,
                'gpu_pcie_max_gen_json': gpu_pcie_max_gen,
                'gpu_pcie_width_json': gpu_pcie_width,
                'gpu_pcie_max_width_json': gpu_pcie_max_width,
                'gpu_tx_throughput_json': gpu_tx_throughput,
                'gpu_rx_throughput_json': gpu_rx_throughput,
                 # Phase 2 static identifiers arrays
                 'gpu_vbios_json': gpu_vbios,
                 'gpu_pci_bus_ids_json': gpu_pci_bus_ids,
                 'gpu_architecture_json': gpu_architecture,
                 'gpu_bus_type_json': gpu_bus_type,
                 'gpu_board_ids_json': gpu_board_ids,
                 'gpu_serials_json': gpu_serials,
                 'gpu_pci_subsystems_json': gpu_pci_subsystems,
                 'gpu_inforom_json': gpu_inforom,
                # Phase 3 performance / thermal / topology arrays
                'gpu_thermal_thresholds_json': gpu_thermal_thresholds,
                'gpu_pstates_util_json':       gpu_pstates_util,
                'gpu_max_clocks_json':         gpu_max_clocks,
                'gpu_mig_modes_json':          gpu_mig_modes,
                'gpu_bar1_mb_json':            gpu_bar1_mb,
                'storage_count': len(storage_list),
                'storage_devices_json': storage_devices,
                'storage_fstypes_json': storage_fstypes,
                'storage_mountpoints_json': storage_mountpoints,
                'storage_capacities_json': storage_capacities,
                'storage_usage_pcts_json': storage_usage_pcts,
                'storage_temps_json': storage_temps,
                'storage_smart_json': storage_smart,
                'storage_models_json': storage_models,
                'storage_vendors_json': storage_vendors,
                'storage_serials_json': storage_serials,
                'storage_wwns_json': storage_wwns,
                'storage_read_bytes_delta_json': storage_read_bytes_delta,
                'storage_write_bytes_delta_json': storage_write_bytes_delta,
                'storage_read_iops_delta_json': storage_read_iops_delta,
                'storage_write_iops_delta_json': storage_write_iops_delta,
                'storage_utilization_pcts_json': storage_utilization_pcts,
                'storage_read_bytes_total_json': storage_read_bytes_total,
                'storage_write_bytes_total_json': storage_write_bytes_total,
                'storage_read_iops_total_json': storage_read_iops_total,
                'storage_write_iops_total_json': storage_write_iops_total,
                'storage_busy_time_ms_total_json': storage_busy_time_ms_total,
                'network_count': len(network_list),
                'network_interfaces_json': network_interfaces,
                'network_ipv4s_json': network_ipv4s,
                'network_speeds_json': network_speeds,
                'network_rx_bytes_json': network_rx_bytes,
                'network_tx_bytes_json': network_tx_bytes,
                'network_rx_errors_json': network_rx_errors,
                'network_tx_errors_json': network_tx_errors,
                'top_cpu_processes_json': top_processes.get('by_cpu', []) if top_processes else [],
                'top_mem_processes_json': top_processes.get('by_mem', []) if top_processes else [],
                'process_count': top_processes.get('total_count', 0) if top_processes else 0,
                'gpu_processes_json': gpu_processes_for_snapshot,
                'gpu_process_count': gpu_process_count,
                'has_active_job': validated.get('has_active_job', False),
            }

            # ── Process power data ──────────────────────────────────────────
            # Agent sends pre-calculated power values (PSU efficiency already factored in)
            if power_data and rig:
                try:
                    gpu_power_w = float(power_data.get('gpu_power_w', 0) or 0)
                    cpu_power_w = float(power_data.get('cpu_power_w', 0) or 0)
                    cpu_power_source = power_data.get('cpu_power_source', 'estimate')
                    other_power_w = float(power_data.get('other_power_w', 40) or 40)
                    total_power_w = float(power_data.get('total_power_w', 0) or 0)

                    # Throttle power fields to 1/minute using cache to avoid
                    # a DB write per heartbeat. Power data is denormalized
                    # into LatestSnapshot on every heartbeat; the throttle
                    # controls how often the separate (now-removed) PowerReading
                    # table was written, but LatestSnapshot itself is always
                    # updated. This is a no-op now but kept for clarity.
                    power_throttle_key = f'power_throttle_{rig_uuid}'
                    if cache.add(power_throttle_key, 1, timeout=60):
                        # First write in this 60s window — no-op now (was
                        # PowerReading.objects.create). Kept for telemetry
                        # timing analysis if needed in the future.
                        pass

                    # Update LatestSnapshot power fields
                    ls_defaults['power_total_w'] = round(total_power_w, 1)
                    ls_defaults['power_gpu_w'] = round(gpu_power_w, 1)
                    ls_defaults['power_cpu_w'] = round(cpu_power_w, 1)
                    ls_defaults['power_other_w'] = other_power_w
                except Exception as e:
                    logger.warning("Power processing failed for rig %s: %s", rig_uuid, str(e))

            LatestSnapshot.objects.update_or_create(
                rig_uuid=rig_uuid,
                defaults=ls_defaults,
            )
            # Invalidate cached snapshot so next read gets fresh data
            cache.delete(f'lsnap_{rig_uuid}')
            # Invalidate report caches for all ranges and all languages
            invalidate_report_caches(rig_uuid)
            # Invalidate ALL chart caches for this rig by bumping a version counter.
            # The ChartDataView cache key embeds the current version, so bumping
            # it makes all old keys unreachable. This is O(1) instead of
            # invalidating 22 metrics × 3 ranges × 1 bucket × 64 (gpu_index ×
            # multi_* combos) = ~4,200 cache.delete() calls per heartbeat.
            # Old keys naturally expire via cache TTL (55s).
            try:
                cache.incr(f'chart_v_{rig_uuid}')
            except ValueError:
                cache.set(f'chart_v_{rig_uuid}', 1, timeout=3600)  # 1 hour TTL
            # Track rig status transitions
            if rig:
                previous_status = rig.status
                current_status = Rig.Status.ONLINE  # Heartbeat always online
                if previous_status != current_status:
                    RigStatusEvent.objects.create(
                        rig_uuid=rig_uuid,
                        status=current_status,
                        previous_status=previous_status,
                    )

            # Update latest error text on Rig (like motherboard_json — updated in place)
            if real_errors and rig:
                rig.latest_errors_json = [
                    {'source': e.get('source', ''), 'message': e.get('message', '')[:200], 'timestamp': e.get('timestamp', '')}
                    for e in real_errors[:10]
                ]
            elif rig:
                rig.latest_errors_json = []

            # Append to rolling error history with deduplication
            if rig:
                history = list(rig.error_history_json) if rig.error_history_json else []
                seen_hashes = list(rig._seen_error_hashes_json) if rig._seen_error_hashes_json else []
                seen_set = set(seen_hashes)

                for err in real_errors:
                    fingerprint = hashlib.sha256(
                        (err.get('source', '') + err.get('message', '')).encode('utf-8')
                    ).hexdigest()[:16]

                    if fingerprint not in seen_set:
                        history.append({
                            'source': err.get('source', ''),
                            'message': err.get('message', '')[:200],
                            'timestamp': err.get('timestamp', ''),
                            'received_at': timezone.now().isoformat(),
                        })
                        seen_set.add(fingerprint)
                        seen_hashes.append(fingerprint)

                if len(history) > 1000:
                    history = history[-1000:]
                if len(seen_hashes) > 200:
                    seen_hashes = seen_hashes[-200:]

                rig.error_history_json = history
                rig._seen_error_hashes_json = seen_hashes

            # Append to rolling container history with deduplication
            if rig:
                container_history = list(rig.container_history_json) if rig.container_history_json else []
                seen_container_hashes = list(rig._seen_container_hashes_json) if rig._seen_container_hashes_json else []
                seen_container_set = set(seen_container_hashes)

                for container in docker_containers:
                    container_id = container.get('container_id', '')
                    if not container_id:
                        continue

                    status_str = container.get('status', '')
                    status_text = container.get('status_text', '')
                    fingerprint = hashlib.sha256(
                        (container_id + status_str + status_text).encode('utf-8')
                    ).hexdigest()[:16]

                    if fingerprint not in seen_container_set:
                        container_history.append({
                            'container_id': container_id,
                            'name': container.get('name', ''),
                            'image': container.get('image', ''),
                            'status': status_str,
                            'status_text': status_text,
                            'created': container.get('created', ''),
                            'received_at': timezone.now().isoformat(),
                        })
                        seen_container_set.add(fingerprint)
                        seen_container_hashes.append(fingerprint)

                if len(container_history) > 1000:
                    container_history = container_history[-1000:]
                if len(seen_container_hashes) > 200:
                    seen_container_hashes = seen_container_hashes[-200:]

                rig.container_history_json = container_history
                rig._seen_container_hashes_json = seen_container_hashes

            # Small fields saved inside transaction (fast, short lock)
            rig.last_seen = timezone.now()
            rig.status = Rig.Status.ONLINE
            update_fields = ['last_seen', 'status']
            if enrolled_by_key_changed:
                update_fields.append('enrolled_by_api_key')
            rig.save(update_fields=update_fields)

            # Invalidate cached Rig data — status and last_seen just changed.
            # Without this, htmx_metrics/htmx_rig_status would show stale
            # status for up to 30s after the rig comes online.
            from dashboard.views import invalidate_rig_cache
            invalidate_rig_cache(rig_uuid)

            http_status = status.HTTP_200_OK if created else status.HTTP_202_ACCEPTED
            status_label = 'new' if created else 'duplicate'
            result = {
                'status': status_label,
                'message': f'Payload {status_label}',
                'next_expected': '',
            }

        # Large JSON fields saved OUTSIDE transaction to minimize lock duration.
        # Uses QuerySet.update() to avoid loading the full object.
        if rig:
            Rig.objects.filter(pk=rig.pk).update(
                latest_errors_json=rig.latest_errors_json,
                error_history_json=rig.error_history_json,
                _seen_error_hashes_json=rig._seen_error_hashes_json,
                container_history_json=rig.container_history_json,
                _seen_container_hashes_json=rig._seen_container_hashes_json,
            )

        return result, http_status

    except Exception as e:
        logger.exception("Ingestion failed for rig %s", rig_uuid)
        return {
            'status': 'error',
            'message': f'Internal error: {str(e)}',
        }, status.HTTP_500_INTERNAL_SERVER_ERROR
