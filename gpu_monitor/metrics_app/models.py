from django.db import models
from django.conf import settings
from django.utils import timezone


class MetricSnapshot(models.Model):
    """Time-series metric data — one row per rig per minute.

    Stores dynamic metrics from the agent payload for historical chart
    aggregation. Static fields (cpu_model, mem_total, motherboard, software)
    are stored in LatestSnapshot for fast dashboard display.
    """
    id = models.BigAutoField(primary_key=True)
    rig_uuid = models.UUIDField(db_index=True)
    schema_version = models.CharField(max_length=10, default='1.0')
    timestamp = models.DateTimeField(db_index=True)

    # CPU metrics (dynamic — change every heartbeat, used for charts)
    cpu_utilization_pct = models.FloatField(null=True)
    cpu_temp_c = models.FloatField(null=True)
    cpu_load_avg_json = models.JSONField(default=list, blank=True)
    cpu_freq_current_mhz = models.FloatField(null=True, blank=True)
    cpu_freq_min_mhz = models.FloatField(null=True, blank=True)
    cpu_freq_max_mhz = models.FloatField(null=True, blank=True)

    # CPU power (estimated or measured via RAPL, AC watts)
    cpu_power_w = models.FloatField(null=True, blank=True)

    # NEW: Per-core utilization (JSON array, one float per logical core)
    # Index 0 = logical core 0, index 1 = logical core 1, etc.
    cpu_utilization_per_core_json = models.JSONField(default=list, blank=True)

    # NEW: Per-core temperature (JSON array, one float per logical core, °C)
    cpu_temp_per_core_json = models.JSONField(default=list, blank=True)

    # NEW: Per-core frequency (JSON array, one object per logical core)
    # Each object: {current_mhz, min_mhz, max_mhz}
    cpu_freq_per_core_json = models.JSONField(default=list, blank=True)

    # Total system power (AC watts, PSU efficiency already factored in)
    total_system_power_w = models.FloatField(null=True, blank=True)

    # NEW: CPU-to-GPU Power Ratio (agent-computed for schema 1.22+)
    cpu_to_gpu_power_ratio = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            'Ratio of CPU power to total GPU power (cpu_power_w / sum(gpu_power_draw_w)); '
            'computed at agent from payload power data; higher values indicate CPU draws '
            'more power relative to GPUs; single-line chart (not per-GPU)'
        )
    )

    # Memory metrics (dynamic — used for charts)
    mem_total_bytes = models.BigIntegerField(null=True)
    mem_used_bytes = models.BigIntegerField(null=True)
    mem_free_bytes = models.BigIntegerField(null=True)
    mem_cached_bytes = models.BigIntegerField(null=True)
    swap_used_bytes = models.BigIntegerField(null=True)
    swap_total_bytes = models.BigIntegerField(null=True)

    # Rig status at time of this snapshot (online/offline/stale)
    status = models.CharField(max_length=10, null=True, blank=True)

    # Uptime in seconds (dynamic — increases over time, used for uptime chart)
    uptime_s = models.PositiveIntegerField(null=True)

    # Error count for this snapshot (integer, aggregated for error frequency charts)
    error_count = models.PositiveIntegerField(default=0)

    # Job status: True if rig has active GPU process or running Docker container
    # Mapped 0/1 for AVG aggregation in time buckets (1m, 15m, 1h)
    has_active_job = models.BooleanField(default=False, null=True, blank=True)

    class Meta:
        db_table = 'metrics_metricsnapshot'
        unique_together = ('rig_uuid', 'schema_version', 'timestamp')
        indexes = [
            models.Index(fields=['rig_uuid', '-timestamp']),
        ]


class GPUMetric(models.Model):
    """Per-GPU time-series metrics — one row per GPU per snapshot.

    Includes both static identifiers (uuid, model, mem_total_mb) and
    dynamic metrics (utilization, temp, power). UUID is stored per-row
    so GPU replacements can be tracked accurately over time.
    """
    id = models.BigAutoField(primary_key=True)
    snapshot = models.ForeignKey(MetricSnapshot, on_delete=models.CASCADE, related_name='gpu_metrics')
    rig_uuid = models.UUIDField(db_index=True)
    timestamp = models.DateTimeField(db_index=True)
    gpu_index = models.PositiveSmallIntegerField(default=0)
    model = models.CharField(max_length=255, blank=True, default='')
    gpu_uuid = models.CharField(db_index=True, max_length=64, blank=True, default='',
                           help_text='Stable GPU UUID or GPU-prefixed identifier for identity tracking; full value shown in charts')
    gpu_board_part_number = models.CharField(max_length=128, blank=True, default='', null=True)
    gpu_subvendor = models.CharField(max_length=64, blank=True, default='', null=True,
                          help_text='AIB board partner (e.g. MSI, ASUS, Gigabyte); "" when unknown')
    # Phase 2 static identifiers
    gpu_vbios = models.CharField(max_length=64, blank=True, default='', null=True,
                               help_text='VBIOS version string')
    pci_bus_id = models.CharField(max_length=32, blank=True, default='', null=True,
                                help_text='PCIe bus ID (domain:bus:device.function)')
    gpu_architecture = models.CharField(max_length=32, blank=True, default='', null=True,
                                      help_text='GPU architecture (e.g. Ampere, Hopper, Ada)')
    gpu_bus_type = models.CharField(max_length=16, blank=True, default='', null=True,
                                  help_text='Bus type: PCIe or NVLink')
    gpu_board_id = models.PositiveIntegerField(blank=True, default=0, null=True,
                                             help_text='Board ID (0 = unavailable)')
    gpu_serial = models.CharField(max_length=64, blank=True, default='', null=True,
                                help_text='GPU serial number')
    gpu_pci_subsystem = models.CharField(max_length=16, blank=True, default='', null=True,
                                       help_text='PCI subsystem vendor:device (hex)')
    gpu_inforom = models.JSONField(blank=True, default=dict, null=True,
                                 help_text='INFOROM versions (OEM/EFI/VBIOS)')
    # Phase 3: performance / thermal / topology
    gpu_thermal_thresholds = models.JSONField(blank=True, default=dict, null=True,
                                              help_text='Per-sensor thermal thresholds (shutdown/slowdown/mem_max/gpu_max/acoustic_max/gps_current, °C); {} when unavailable')
    gpu_pstates_util = models.JSONField(blank=True, default=dict, null=True,
                                        help_text='Dynamic P-state residency + transition thresholds (P0..P7); {} when unavailable')
    gpu_max_clocks = models.JSONField(blank=True, default=dict, null=True,
                                      help_text='Theoretical max clocks per domain (graphics/mem/sm/video, MHz); {} when unavailable')
    gpu_mig_mode = models.PositiveSmallIntegerField(blank=True, default=0, null=True,
                                                    help_text='MIG mode (0=DISABLE, 1=ENABLE); 0 when unavailable')
    gpu_bar1_mb = models.JSONField(blank=True, default=dict, null=True,
                                   help_text='BAR1 memory aperture total/used/free (MB); {} when unavailable')
    gpu_util_pct = models.FloatField(null=True)
    mem_controller_util_pct = models.FloatField(null=True)
    gpu_temp_c = models.FloatField(null=True)
    fan_speed_pct = models.FloatField(null=True)
    mem_total_mb = models.PositiveIntegerField(null=True)
    mem_used_mb = models.PositiveIntegerField(null=True)
    mem_free_mb = models.PositiveIntegerField(null=True)
    mem_util_pct = models.FloatField(null=True)
    power_draw_w = models.FloatField(null=True)
    power_limit_w = models.FloatField(null=True)
    pcie_current_gen = models.PositiveSmallIntegerField(null=True)
    pcie_max_gen = models.PositiveSmallIntegerField(null=True)
    pcie_current_width = models.PositiveSmallIntegerField(null=True)
    pcie_max_width = models.PositiveSmallIntegerField(null=True)
    # NEW: PCIe throughput, KB/s (schema 1.23) — raw NVML unsigned int.
    # Integer column, averaged with the existing 'avg' agg mode; PostgreSQL
    # rounds AVG(int) into the integer column on INSERT (same mechanism as
    # gpu_core_clock_mhz / gpu_mem_clock_mhz / mem_used_mb).
    tx_throughput = models.PositiveIntegerField(null=True)
    rx_throughput = models.PositiveIntegerField(null=True)
    gpu_core_clock_mhz = models.PositiveIntegerField(null=True)
    gpu_mem_clock_mhz = models.PositiveIntegerField(null=True)
    # NEW: VRAM Bandwidth Saturation Index - mem_controller_util_pct / gpu_util_pct
    # Computed at ingest (agent-side preferred, server fallback); ratio stored directly
    vram_bandwidth_saturation = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            'Ratio of memory-controller utilization to GPU utilization; '
            'computed at ingest from current gpu_util_pct and mem_controller_util_pct; '
            'higher values indicate greater memory-bandwidth pressure relative to GPU compute'
        )
    )

    # NEW: Cooling Efficiency Index - ΔGPU_Temp / ΔGPU_Power (°C/W)
    # Computed at ingest from previous snapshot vs current; measures temperature change per watt
    cooling_efficiency_index = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            '°C/W — temperature change per watt of GPU power change; '
            'higher values indicate a larger temperature response to power changes'
        )
    )

    # NEW: Fan-Adjusted Cooling Response Index - (ΔTemp / effective ΔPower) / (1 + ΔFan% / 100)
    # Temperature response per watt of GPU power change, adjusted for the change in fan speed
    fan_adjusted_cooling_response = models.FloatField(
        null=True,
        blank=True,
        help_text=(
            '°C/W — temperature change per watt of GPU power change, '
            'adjusted for the change in fan speed; higher values indicate a larger '
            'temperature response after accounting for fan-speed changes'
        )
    )

    class Meta:
        db_table = 'metrics_gpumetric'
        unique_together = ('rig_uuid', 'timestamp', 'gpu_index')
        indexes = [
            models.Index(fields=['rig_uuid', '-timestamp']),
            # Composite index for fleet overview batched GPU query
            # Supports: DISTINCT ON (rig_uuid, gpu_index) ORDER BY rig_uuid, gpu_index, -timestamp
            models.Index(fields=['rig_uuid', 'gpu_index', '-timestamp'],
                         name='gpumetric_rig_gpu_ts_idx'),
        ]


class StorageMetric(models.Model):
    """Per-disk time-series metrics — one row per disk per snapshot.

    Includes capacity (static) and dynamic metrics (usage, temp, smart).
    Disk I/O metrics: throughput (bytes), IOPS (operations), and utilization (%).

    Only DELTA values are stored in the time-series table (bytes/iops per
    sample interval). The cumulative counters (read_bytes, write_bytes,
    read_iops, write_iops, busy_time_ms) live in LatestSnapshot
    (storage_read_bytes_total_json etc.) for the next ingest's delta
    calculation. They are NOT stored in this time-series table because:
    - No chart or report reads cumulative values from this table
    - The chart view reads `*_delta` columns for the historical data
    - The Live Metrics view reads `LatestSnapshot.*_delta_json`
    - The serializer computes deltas from `LatestSnapshot.*_total_json`,
      not from this table's previous row

    Utilization is derived from busy_time delta / sample interval.
    """
    id = models.BigAutoField(primary_key=True)
    snapshot = models.ForeignKey(MetricSnapshot, on_delete=models.CASCADE, related_name='storage_metrics')
    rig_uuid = models.UUIDField(db_index=True)
    timestamp = models.DateTimeField(db_index=True)
    device = models.CharField(max_length=255, blank=True, default='')
    mountpoint = models.CharField(max_length=512, blank=True, default='')
    fstype = models.CharField(max_length=32, blank=True, default='')
    capacity_bytes = models.BigIntegerField(null=True)
    usage_pct = models.FloatField(null=True)
    temp_c = models.FloatField(null=True)
    smart_health = models.CharField(max_length=16, blank=True, default='')

    # Deltas computed during ingest (bytes/sec equivalent over sample interval).
    # These are the only I/O metrics stored in the time-series table — they
    # are read by the chart view and report endpoint.
    read_bytes_delta = models.BigIntegerField(null=True, help_text="Bytes read since last sample")
    write_bytes_delta = models.BigIntegerField(null=True, help_text="Bytes written since last sample")
    read_iops_delta = models.PositiveIntegerField(null=True, help_text="Read operations since last sample")
    write_iops_delta = models.PositiveIntegerField(null=True, help_text="Write operations since last sample")
    # Utilization — derived: busy_time_delta / (sample_interval_s * 1000) * 100
    # (busy_time_delta is computed in the serializer from LatestSnapshot
    # storage_busy_time_ms_total_json — see process_ingest for details)
    utilization_pct = models.FloatField(null=True, help_text="Disk utilization % (0-100)")

    class Meta:
        db_table = 'metrics_storagemetric'
        unique_together = ('rig_uuid', 'timestamp', 'device')
        indexes = [
            models.Index(fields=['rig_uuid', '-timestamp']),
        ]


class NetworkMetric(models.Model):
    """Per-interface time-series metrics — one row per interface per snapshot.

    Stores dynamic per-minute network metrics. Static fields (ipv4,
    link_speed_mbps) are stored in LatestSnapshot.network_ipv4s_json
    and network_speeds_json (current state only) — no historical
    chart or report ever reads them, and they change rarely
    (DHCP lease renewal, NIC reconfiguration).
    """
    id = models.BigAutoField(primary_key=True)
    snapshot = models.ForeignKey(MetricSnapshot, on_delete=models.CASCADE, related_name='network_metrics')
    rig_uuid = models.UUIDField(db_index=True)
    timestamp = models.DateTimeField(db_index=True)
    interface = models.CharField(max_length=64, blank=True, default='')
    rx_bytes = models.BigIntegerField(null=True)
    tx_bytes = models.BigIntegerField(null=True)
    rx_bytes_delta = models.BigIntegerField(null=True, help_text="Bytes received since last reading")
    tx_bytes_delta = models.BigIntegerField(null=True, help_text="Bytes sent since last reading")
    rx_errors = models.PositiveIntegerField(null=True)
    tx_errors = models.PositiveIntegerField(null=True)

    class Meta:
        db_table = 'metrics_networkmetric'
        unique_together = ('rig_uuid', 'timestamp', 'interface')
        indexes = [
            models.Index(fields=['rig_uuid', '-timestamp']),
        ]


class LatestDockerContainer(models.Model):
    """Latest Docker container snapshot per rig — for Live Metrics display.

    Stores the latest payload fields for container status display.
    Delete-before-insert pattern: all rows for a rig are deleted
    before inserting the latest snapshot.
    """
    id = models.BigAutoField(primary_key=True)
    rig_uuid = models.UUIDField(db_index=True)
    container_id = models.CharField(max_length=64, blank=True, default='')
    name = models.CharField(max_length=255, blank=True, default='')
    image = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=32, blank=True, default='')
    created = models.CharField(max_length=64, blank=True, default='')
    status_text = models.CharField(max_length=255, blank=True, default='')
    manifest_json = models.JSONField(default=dict, blank=True)
    logs_json = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'metrics_latest_docker_container'
        constraints = [
            models.UniqueConstraint(
                fields=['rig_uuid', 'container_id'],
                name='unique_rig_container',
            ),
        ]
        indexes = [
            models.Index(fields=['rig_uuid']),
        ]


class LatestSnapshot(models.Model):
    """Denormalized latest snapshot per rig for fast dashboard loading.

    Stores the latest metric values from each heartbeat. GPU data is stored
    as JSON arrays (one entry per GPU) to support variable GPU counts.
    This enables the Fleet Overview to load from a single row per rig
    without querying the GPUMetric timeseries table.
    """
    rig_uuid = models.UUIDField(primary_key=True)
    schema_version = models.CharField(max_length=10, default='1.0')
    timestamp = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    # CPU metrics (dynamic — change every heartbeat)
    cpu_utilization_pct = models.FloatField(null=True)
    cpu_temp_c = models.FloatField(null=True)
    cpu_load_avg_json = models.JSONField(default=list, blank=True)

    # CPU frequency (dynamic — updated every heartbeat)
    cpu_freq_current_mhz = models.FloatField(null=True, blank=True)
    cpu_freq_min_mhz = models.FloatField(null=True, blank=True)
    cpu_freq_max_mhz = models.FloatField(null=True, blank=True)

    # NEW: Per-core metrics (dynamic — updated every heartbeat)
    cpu_utilization_per_core_json = models.JSONField(default=list, blank=True)
    cpu_temp_per_core_json = models.JSONField(default=list, blank=True)
    cpu_freq_per_core_json = models.JSONField(default=list, blank=True)

    # CPU info (static — can change on CPU swap, updated in-place)
    cpu_model = models.CharField(max_length=255, blank=True, default='')
    cpu_physical_cores = models.PositiveIntegerField(null=True)
    cpu_logical_cores = models.PositiveIntegerField(null=True)

    # Memory metrics (dynamic)
    mem_used_bytes = models.BigIntegerField(null=True)
    mem_free_bytes = models.BigIntegerField(null=True)
    mem_cached_bytes = models.BigIntegerField(null=True)
    swap_used_bytes = models.BigIntegerField(null=True)
    # Memory info (static — can change on RAM upgrade, updated in-place)
    mem_total_bytes = models.BigIntegerField(null=True)
    swap_total_bytes = models.BigIntegerField(null=True)

    # Motherboard info (static — can change on mobo swap, updated in-place)
    motherboard_json = models.JSONField(default=dict, blank=True)

    # Software info (static/semi-static — updated in-place on change)
    # Contains: hostname, os_distro, kernel, uptime_s, nvidia_driver, docker_version
    software_json = models.JSONField(default=dict, blank=True)
    agent_version = models.CharField(max_length=20, blank=True, default='')

    # GPU data stored as JSON arrays for fast dashboard access
    # Each array has one entry per GPU, ordered by gpu_index
    gpu_count = models.PositiveSmallIntegerField(default=0)
    gpu_uuids_json = models.JSONField(default=list, blank=True)         # ["GPU-abc-123", "GPU-def-456"]
    gpu_models_json = models.JSONField(default=list, blank=True)       # ["RTX 3060", "RTX 3060"]
    # Static GPU identifiers (AIB board part number) — one entry
    # per GPU, same order as gpu_models_json. Blank when unavailable.
    gpu_board_part_numbers_json = models.JSONField(default=list, blank=True)  # ["ASUS Astral", ""]
    gpu_subvendors_json = models.JSONField(default=list, blank=True)          # ["MSI", ""]
    # Phase 2 static identifiers arrays
    gpu_vbios_json = models.JSONField(default=list, blank=True)              # ["95.02.xx", ""]
    gpu_pci_bus_ids_json = models.JSONField(default=list, blank=True)        # ["0000:01:00.0", ""]
    gpu_architecture_json = models.JSONField(default=list, blank=True)       # ["Ampere", ""]
    gpu_bus_type_json = models.JSONField(default=list, blank=True)           # ["PCIe", ""]
    gpu_board_ids_json = models.JSONField(default=list, blank=True)          # [0, 0]
    gpu_serials_json = models.JSONField(default=list, blank=True)            # ["12345", ""]
    gpu_pci_subsystems_json = models.JSONField(default=list, blank=True)     # ["1043:1234", ""]
    gpu_inforom_json = models.JSONField(default=list, blank=True)            # [{"OEM": "1.2", "VBIOS": "95.02.xx"}, {}]
    # Phase 3 performance / thermal / topology arrays
    gpu_thermal_thresholds_json = models.JSONField(default=list, blank=True)
    gpu_pstates_util_json = models.JSONField(default=list, blank=True)
    gpu_max_clocks_json = models.JSONField(default=list, blank=True)
    gpu_mig_modes_json = models.JSONField(default=list, blank=True)
    gpu_bar1_mb_json = models.JSONField(default=list, blank=True)
    gpu_temps_json = models.JSONField(default=list, blank=True)         # [72.5, 73.1]
    gpu_utils_json = models.JSONField(default=list, blank=True)         # [98.0, 100.0]
    gpu_mem_controller_utils_json = models.JSONField(default=list, blank=True)  # [45.2, 47.1]
    gpu_fans_json = models.JSONField(default=list, blank=True)          # [74, 76]
    gpu_core_clocks_json = models.JSONField(default=list, blank=True)   # [2100, 2100]
    gpu_mem_clocks_json = models.JSONField(default=list, blank=True)    # [8000, 8000]
    gpu_mem_used_json = models.JSONField(default=list, blank=True)      # [8192, 8192]
    gpu_mem_total_json = models.JSONField(default=list, blank=True)     # [12288, 12288]
    gpu_mem_util_pcts_json = models.JSONField(default=list, blank=True)  # [66.7, 66.7]
    gpu_mem_free_json = models.JSONField(default=list, blank=True)       # [4096, 4096]
    gpu_power_draws_json = models.JSONField(default=list, blank=True)   # [350.5, 340.2]
    gpu_power_limits_json = models.JSONField(default=list, blank=True)  # [450, 450]
    gpu_pcie_gen_json = models.JSONField(default=list, blank=True)       # [4, 4]
    gpu_pcie_max_gen_json = models.JSONField(default=list, blank=True)   # [4, 4]
    gpu_pcie_width_json = models.JSONField(default=list, blank=True)     # [16, 16]
    gpu_pcie_max_width_json = models.JSONField(default=list, blank=True) # [16, 16]
    gpu_tx_throughput_json = models.JSONField(default=list, blank=True)   # [1200, 0]
    gpu_rx_throughput_json = models.JSONField(default=list, blank=True)   # [850, 0]

    # Storage data stored as JSON arrays for fast dashboard access
    # Each array has one entry per disk device, ordered by device name
    storage_count = models.PositiveSmallIntegerField(default=0)
    storage_devices_json = models.JSONField(default=list, blank=True)       # ["/dev/sda", "/dev/sdb"]
    storage_fstypes_json = models.JSONField(default=list, blank=True)        # ["ext4", "xfs"]
    storage_mountpoints_json = models.JSONField(default=list, blank=True)    # ["/", "/home"]
    storage_capacities_json = models.JSONField(default=list, blank=True)     # [500107862016, 1000204886016]
    storage_usage_pcts_json = models.JSONField(default=list, blank=True)     # [72.5, 45.2]
    storage_temps_json = models.JSONField(default=list, blank=True)          # [35, 40]
    storage_smart_json = models.JSONField(default=list, blank=True)          # ["OK", "OK"]
    # Static hardware identifiers from sysfs (model, vendor, serial, wwn).
    # One entry per disk, same order as storage_devices_json. None when the
    # sysfs attribute is unavailable (virtual devices, some NVMe drives).
    storage_models_json = models.JSONField(default=list, blank=True)         # ["Samsung SSD 870 EVO 1TB", ...]
    storage_vendors_json = models.JSONField(default=list, blank=True)        # ["Samsung", ...]
    storage_serials_json = models.JSONField(default=list, blank=True)        # ["S6EWNF0R...", ...]
    storage_wwns_json = models.JSONField(default=list, blank=True)           # ["0x5002538d...", ...]
    # Disk I/O metrics — latest deltas for Live Metrics display
    storage_read_bytes_delta_json = models.JSONField(default=list, blank=True)   # [12345678, 9876543] bytes/s
    storage_write_bytes_delta_json = models.JSONField(default=list, blank=True)  # [5678901, 1234567] bytes/s
    storage_read_iops_delta_json = models.JSONField(default=list, blank=True)    # [150, 80] IOPS
    storage_write_iops_delta_json = models.JSONField(default=list, blank=True)   # [200, 45] IOPS
    storage_utilization_pcts_json = models.JSONField(default=list, blank=True)   # [45.2, 12.1] %
    # Disk I/O metrics — cumulative totals since boot (for Total Read/Write display)
    storage_read_bytes_total_json = models.JSONField(default=list, blank=True)   # [37688539648, 1614605331456] bytes
    storage_write_bytes_total_json = models.JSONField(default=list, blank=True)  # [156538570752, 1016877289472] bytes
    storage_read_iops_total_json = models.JSONField(default=list, blank=True)    # [3309393, 43692476] operations
    storage_write_iops_total_json = models.JSONField(default=list, blank=True)   # [6397960, 15305417] operations
    storage_busy_time_ms_total_json = models.JSONField(default=list, blank=True)  # [12345, 67890] milliseconds

    # Network data stored as JSON arrays for fast dashboard access
    # Each array has one entry per network interface, ordered by interface name
    network_count = models.PositiveSmallIntegerField(default=0)
    network_interfaces_json = models.JSONField(default=list, blank=True)     # ["eth0", "wlan0"]
    network_ipv4s_json = models.JSONField(default=list, blank=True)          # ["192.168.1.10", "10.0.0.5"]
    network_speeds_json = models.JSONField(default=list, blank=True)         # [1000, 300]
    network_rx_bytes_json = models.JSONField(default=list, blank=True)       # [1234567890, 987654321]
    network_tx_bytes_json = models.JSONField(default=list, blank=True)       # [567890123, 123456789]
    network_rx_errors_json = models.JSONField(default=list, blank=True)      # [0, 2]
    network_tx_errors_json = models.JSONField(default=list, blank=True)      # [0, 1]

    # Top processes (latest snapshot only — for Live Metrics display)
    # Each entry: [{pid, name, cpu_pct, mem_pct, username, num_threads, cmdline}, ...]
    top_cpu_processes_json = models.JSONField(default=list, blank=True)     # Top 20 by CPU%
    top_mem_processes_json = models.JSONField(default=list, blank=True)     # Top 20 by memory%
    process_count = models.PositiveIntegerField(default=0)                   # Total running processes

    # GPU processes (latest snapshot only — for Live Metrics display)
    # Each entry: [{gpu_index, pid, process_name, type, gpu_mem_mb}, ...]
    # Historical GPU process time-series was removed in migration 0047 because
    # no historical query was ever performed (processes change every minute).
    gpu_processes_json = models.JSONField(default=list, blank=True)         # Current GPU processes
    gpu_process_count = models.PositiveIntegerField(default=0)               # Count of GPU processes

    # Job indicator: True if rig has active GPU process or running Docker container
    has_active_job = models.BooleanField(default=False)

    # Power consumption (latest values — for Live Metrics display)
    # All values are AC (wall) — PSU efficiency already factored in by agent
    power_total_w = models.FloatField(null=True, blank=True)     # Total system power (AC)
    power_gpu_w = models.FloatField(null=True, blank=True)       # Sum of all GPU power (AC)
    power_cpu_w = models.FloatField(null=True, blank=True)       # CPU power (AC)
    power_other_w = models.FloatField(null=True, blank=True)     # Flat 40W for RAM+disks+MB+fans

    class Meta:
        db_table = 'metrics_latest_snapshot'


class RigStatusEvent(models.Model):
    """Tracks rig status transitions over time for uptime reporting.

    Created whenever the rig's status changes (online→stale, stale→offline,
    offline→online, etc.). Also created on every heartbeat to track uptime
    continuity. Enables historical availability charts and downtime analysis.
    """
    id = models.BigAutoField(primary_key=True)
    rig_uuid = models.UUIDField(db_index=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    status = models.CharField(max_length=10, db_index=True)
    previous_status = models.CharField(max_length=10, null=True, blank=True)

    class Meta:
        db_table = 'metrics_rig_status_event'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['rig_uuid', '-timestamp']),
            models.Index(fields=['rig_uuid', 'status']),
        ]





