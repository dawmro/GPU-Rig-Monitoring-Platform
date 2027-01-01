#!/usr/bin/env python3
"""
GPU Rig Monitoring Agent (Windows)

Collects hardware/software metrics and sends them to the monitoring server.
Designed to run via Windows Task Scheduler.

Usage:
    python run.py

Config file: config.yaml (in the same directory as this script)

Dependencies:
    pip install psutil py-cpuinfo requests pyyaml wmi

Optional dependencies:
    pip install nvidia-ml-py   # For NVIDIA GPU monitoring (requires NVIDIA GPU)

Architecture:
    NVML and nvidia-smi calls run in short-lived worker processes under a
    parent-side watchdog, so a hung GPU or driver entry point cannot block the
    reporting cycle. Windows uses the ``spawn`` multiprocessing context and
    ``taskkill /T`` for process-tree cleanup.

Notes:
    - Docker container monitoring uses the `docker` CLI via subprocess.
      No Python SDK required. Docker Desktop must be running on Windows.
    - The `docker` CLI must be in the system PATH.

Versioning:
    - __version__ (MAJOR.MINOR.PATCH): incremented for agent-side changes
      (collectors, payload format, bug fixes).
    - __schema_version__ (MAJOR.MINOR): incremented when payload structure
      changes in a way that affects server serialization/storage.

    After making changes to agent code, you MUST increment __version__ and/or
    __schema_version__ according to the depth of changes:
    - PATCH: bug fixes, minor collector tweaks (e.g. 1.5.0 -> 1.5.1)
    - MINOR: new collectors, new payload fields (e.g. 1.5.0 -> 1.6.0)
    - MAJOR: breaking changes to payload structure (e.g. 1.4 -> 2.0)

    See docs/GPU_Rig_Monitoring_Architecture.md Sec. 3.1a for full versioning rules.
"""

import os
import sys
import json
import re
import time
import random
import math
import signal
import logging
import logging.handlers
import multiprocessing as mp
from multiprocessing.connection import wait as wait_for_connections
import platform
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml
import requests

__version__ = '1.18.1-win'
__schema_version__ = '1.23'

_GPU_COUNT_UNSET = object()

# Module-level logger (configured by setup_logging)
logger = logging.getLogger(__name__)

# == Config ==================================================================

def get_default_config_path():
    """Return platform-appropriate default config path."""
    script_dir = Path(__file__).resolve().parent
    return str(script_dir / 'config.yaml')


def load_config(path=None):
    """Load and validate configuration."""
    if path is None:
        path = get_default_config_path()

    with open(path, 'r') as f:
        config = yaml.safe_load(f) or {}

    required = ['api_key', 'server_endpoint']
    for field in required:
        if not config.get(field):
            print(f"ERROR: Missing required config field: {field}", file=sys.stderr)
            sys.exit(2)

    # Validate server_endpoint has a scheme
    endpoint = config.get('server_endpoint', '')
    if not endpoint.startswith(('http://', 'https://')):
        print(f"ERROR: server_endpoint must start with http:// or https://. Got: {endpoint}", file=sys.stderr)
        sys.exit(2)

    # Auto-generate UUID on first run
    if config.get('rig_uuid') == 'auto' or not config.get('rig_uuid'):
        config['rig_uuid'] = str(uuid.uuid4())
        try:
            config_path = Path(path)
            existing = yaml.safe_load(config_path.read_text()) or {}
            existing['rig_uuid'] = config['rig_uuid']
            config_path.write_text(yaml.dump(existing))
        except Exception:
            pass

    # Set default rig_name from config or hostname
    if not config.get('rig_name'):
        config['rig_name'] = platform.node() or 'Unnamed Rig'

    return config


# == Logging =================================================================

def setup_logging(debug=False):
    log_dir = Path(__file__).resolve().parent / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)

    level = logging.DEBUG if debug else logging.INFO
    fmt = '{"ts":"%(asctime)s","level":"%(levelname)s","module":"%(name)s","msg":"%(message)s"}'

    handler = logging.handlers.RotatingFileHandler(
        log_dir / 'agent.log', maxBytes=10*1024*1024, backupCount=3
    )
    handler.setFormatter(logging.Formatter(fmt))

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(fmt))

    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)
    root.addHandler(console)


def _duration_ms(started_at):
    """Return elapsed monotonic time in milliseconds."""
    return max(0, int((time.monotonic() - started_at) * 1000))


def _log_value(value):
    """Format a value for concise key=value operational log messages."""
    if value is None:
        return 'N/A'
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float):
        return f'{value:.1f}'
    if isinstance(value, (list, tuple, set)):
        return ','.join(str(item) for item in value) or 'none'
    return str(value).replace('\n', ' ').replace('\r', ' ').strip().replace(' ', '_')


def _log_collection_complete(logger_name, stage, started_at, **fields):
    """Emit a standardized INFO message for a completed collection stage."""
    details = ' '.join(
        f'{key}={_log_value(value)}'
        for key, value in fields.items()
    )
    if details:
        logging.getLogger(logger_name).info(
            '%s completed: %s duration_ms=%d',
            stage, details, _duration_ms(started_at),
        )
    else:
        logging.getLogger(logger_name).info(
            '%s completed: duration_ms=%d', stage, _duration_ms(started_at)
        )


def log_payload(payload):
    """Save the latest full JSON payload for local diagnostics.

    Failure to save the local diagnostic copy must never prevent server upload.
    Returns True when the file is written successfully, otherwise False.
    """
    log_dir = Path(__file__).resolve().parent / 'logs'
    payload_path = log_dir / 'payload.json'
    started_at = time.monotonic()

    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, indent=2, default=str) + '\n'
        tmp_path = payload_path.with_suffix('.json.tmp')
        tmp_path.write_text(serialized, encoding='utf-8')
        tmp_path.replace(payload_path)
        logging.getLogger('payload').info(
            'Payload saved locally: path=%s size_bytes=%d duration_ms=%d',
            payload_path,
            len(serialized.encode('utf-8')),
            _duration_ms(started_at),
        )
        return True
    except Exception as e:
        logging.getLogger('payload').warning(
            'Could not save local payload copy: path=%s error=%s duration_ms=%d',
            payload_path, e, _duration_ms(started_at),
        )
        return False


# == Metric Collectors (all-in-one, no duplication) =========================

def collect_cpu():
    """Collect all CPU metrics: static info + time-series data."""
    try:
        import psutil
        # Single call with percpu=True — blocks 1s, returns per-logical-core utilization
        # This replaces the separate aggregate call; aggregate is derived from per-core
        cpu_per_core = psutil.cpu_percent(interval=1, percpu=True)

        # Derive system-wide aggregate from per-core values (average across all logical cores)
        # This matches the semantics of the old psutil.cpu_percent(interval=1) call
        cpu_percent = sum(cpu_per_core) / len(cpu_per_core) if cpu_per_core else 0.0

        cpu_count_phys = psutil.cpu_count(logical=False)
        cpu_count_log = psutil.cpu_count(logical=True)

        # Windows doesn't have os.getloadavg(); use CPU percent as proxy
        load_avg = [cpu_percent / 100.0 * cpu_count_log] * 3

        # NEW: Per-core frequency (Windows psutil may not support percpu=True)
        cpu_freq_per_core = []
        try:
            freq_list = psutil.cpu_freq(percpu=True)
            if freq_list:
                cpu_freq_per_core = [
                    round(f.current, 1) if f.current is not None else None
                    for f in freq_list
                ]
        except (AttributeError, OSError, NotImplementedError):
            pass  # Per-core freq not supported on this platform

        # NEW: Per-core temperature (Windows psutil sensors_temperatures may not have core labels)
        cpu_temp_per_core = []
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                # On Windows, try to find CPU core temperatures
                # Windows may not have "Core N" labels; fall back to first available per sensor
                core_temps = {}
                for name, entries in temps.items():
                    for i, entry in enumerate(entries):
                        if entry.current is not None:
                            # Use index as core index if no explicit label
                            core_temps[i] = entry.current
                    if core_temps:
                        break  # Use first sensor with data

                # Build ordered list matching logical core indices
                for i in range(cpu_count_log):
                    cpu_temp_per_core.append(core_temps.get(i))
        except Exception:
            pass

        # Existing aggregate frequency (for backward compat)
        cpu_freq = None
        try:
            freq = psutil.cpu_freq(percpu=False)
            if freq is not None and freq.current is not None:
                cpu_freq = {
                    'current_mhz': round(freq.current, 1),
                    'min_mhz': round(freq.min, 1) if freq.min is not None else None,
                    'max_mhz': round(freq.max, 1) if freq.max is not None else None,
                }
        except (AttributeError, OSError, NotImplementedError) as e:
            logging.getLogger('cpu').debug('CPU frequency unavailable: %s', e)
        except Exception as e:
            logging.getLogger('cpu').warning('CPU frequency collection failed: %s', e)

        # Existing aggregate temp (for backward compat)
        temp_c = None
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                for name, entries in temps.items():
                    if entries:
                        temp_c = entries[0].current
                        break
        except Exception:
            pass

        model = 'Unknown'
        try:
            import cpuinfo
            info = cpuinfo.get_cpu_info()
            model = info.get('brand_raw', 'Unknown')
        except Exception:
            pass

        # Fallback: use WMI on Windows if cpuinfo didn't work
        if model == 'Unknown' and platform.system() == 'Windows':
            try:
                import wmi
                c = wmi.WMI()
                for proc in c.Win32_Processor():
                    model = proc.Name.strip()
                    break
            except Exception:
                pass

        return {
            'model': model,
            'physical_cores': cpu_count_phys,
            'logical_cores': cpu_count_log,
            'load_avg': load_avg,
            'utilization_pct': cpu_percent,                    # ← Derived aggregate (backward compatible)
            'utilization_per_core_pct': cpu_per_core,           # ← NEW: list of floats per logical core
            'temp_c': temp_c,                                   # ← Existing aggregate temp (backward compatible)
            'temp_per_core_c': cpu_temp_per_core,               # ← NEW: list of temps per logical core
            'freq': cpu_freq,                                   # ← Existing aggregate freq (backward compatible)
            'freq_per_core': cpu_freq_per_core,                 # ← NEW: list of ints (current MHz) per logical core
        }
    except Exception as e:
        logging.getLogger('cpu').warning('CPU collection failed: %s', e)
        return {}


def read_cpu_power_w():
    """Read CPU power consumption via RAPL (Intel/AMD energy counters).

    Returns power in watts, or None if RAPL is not available.
    RAPL is only available on Linux (sysfs). On Windows, always returns None.
    """
    try:
        from pathlib import Path
        rapl_base = Path('/sys/class/powercap')
        if not rapl_base.exists():
            return None

        rapl_zone = None
        for entry in sorted(rapl_base.iterdir()):
            if entry.name.startswith('intel-rapl:') or entry.name.startswith('amd-rapl:'):
                name_file = entry / 'name'
                if name_file.exists():
                    zone_name = name_file.read_text().strip()
                    if zone_name in ('package-0', 'psys', 'pkg'):
                        rapl_zone = entry
                        break
                if entry.name in ('intel-rapl:0', 'amd-rapl:0'):
                    rapl_zone = entry
                    break

        if rapl_zone is None:
            return None

        energy_path = rapl_zone / 'energy_uj'
        max_energy_path = rapl_zone / 'max_energy_range_uj'

        if not energy_path.exists():
            return None

        energy_start = int(energy_path.read_text())
        time.sleep(0.1)
        energy_end = int(energy_path.read_text())

        if max_energy_path.exists():
            max_energy = int(max_energy_path.read_text())
            if energy_end < energy_start:
                energy_end += max_energy

        energy_joules = (energy_end - energy_start) / 1_000_000
        power_watts = energy_joules / 0.1

        if power_watts < 0 or power_watts > 1000:
            return None

        return round(power_watts, 1)

    except Exception:
        return None


def estimate_cpu_power_w(cpu_utilization, cpu_cores):
    """Estimate CPU power from utilization when RAPL is unavailable.

    Uses: cpu_power = 10 + TDP × (0.1 + 0.9 × util)
    - TDP = 8W per core + 25W base (calibrated against 16 real CPUs)
    - 10W constant base (VRM losses, chipset, platform overhead)
    - TDP × 0.1 = proportional idle power (leakage, uncore - scales with core count)
    - TDP × 0.9 × util = dynamic load power

    Validated against Ryzen 3, 5, 7 at various utilizations.

    Args:
        cpu_utilization: CPU utilization as float 0.0-1.0
        cpu_cores: Number of physical CPU cores

    Returns:
        Estimated CPU power in watts
    """
    estimated_tdp = 8 * cpu_cores + 25
    cpu_power = 10 + estimated_tdp * (0.1 + 0.9 * cpu_utilization)
    return round(cpu_power, 1)


def collect_power(cpu_metrics, gpu_metrics):
    """Collect and calculate power consumption data.

    Tries RAPL first for accurate CPU power measurement.
    Falls back to estimation from utilization if RAPL unavailable.
    All power values returned are AC (wall) — PSU efficiency already factored in.

    Args:
        cpu_metrics: dict from collect_cpu() with 'utilization_pct' (0-100) and 'physical_cores'
        gpu_metrics: list returned by collect_gpus(); GPU power is reused from it

    Returns:
        dict with cpu_power_w, gpu_power_w, other_power_w, total_power_w (all AC),
        and metadata about measurement source.
    """
    started_at = time.monotonic()
    try:
        import psutil

        # Use CPU utilization and core count from collect_cpu() to avoid duplicate measurement
        cpu_percent = (cpu_metrics.get('utilization_pct') or 0) / 100.0
        cpu_cores = cpu_metrics.get('physical_cores') or psutil.cpu_count(logical=False) or psutil.cpu_count(logical=True) or 1

        # Try RAPL first for CPU power
        cpu_power_w = read_cpu_power_w()
        cpu_power_source = 'rapl' if cpu_power_w is not None else 'estimate'

        # Fall back to estimation if RAPL not available
        if cpu_power_w is None:
            cpu_power_w = estimate_cpu_power_w(cpu_percent, cpu_cores)

        # Reuse power readings from collect_gpus(). Do not initialize NVML a
        # second time: this avoids a second opportunity for a faulty GPU or
        # driver to block the reporting cycle.
        gpu_power_values = []
        for gpu in gpu_metrics or []:
            value = gpu.get('power_draw_w')
            if (
                isinstance(value, (int, float))
                and math.isfinite(float(value))
                and value >= 0
            ):
                gpu_power_values.append(float(value))

        # Preserve the existing numeric aggregate behaviour when no GPU power
        # values are available (0 W), while making the missing readings visible
        # in the agent log.
        gpu_power_w = sum(gpu_power_values)
        if gpu_metrics and len(gpu_power_values) < len(gpu_metrics):
            logging.getLogger('power').warning(
                'GPU power available for %d of %d collected GPUs',
                len(gpu_power_values), len(gpu_metrics),
            )

        # Flat estimate for other components (RAM + disks + MB + fans)
        other_power_w = 40

        # Calculate total DC power, then apply PSU efficiency to get AC
        PSU_EFFICIENCY = 0.90  # 80 Plus Gold
        total_dc = gpu_power_w + cpu_power_w + other_power_w
        total_power_w = round(total_dc / PSU_EFFICIENCY, 1)

        result = {
            'cpu_power_w': round(cpu_power_w, 1),
            'cpu_power_source': cpu_power_source,
            'gpu_power_w': round(gpu_power_w, 1),
            'other_power_w': other_power_w,
            'total_power_w': total_power_w,
            'cpu_to_gpu_power_ratio': (
                round(cpu_power_w / max(gpu_power_w, 1.0), 4)
                if gpu_power_w > 0 else None
            ),
        }
        _log_collection_complete(
            'power', 'Power calculation', started_at,
            cpu_source=cpu_power_source,
            cpu_power_w=result['cpu_power_w'],
            gpu_power_w=result['gpu_power_w'],
            gpu_power_readings=f'{len(gpu_power_values)}/{len(gpu_metrics or [])}',
            other_power_w=other_power_w,
            total_ac_power_w=total_power_w,
        )
        return result
    except Exception as e:
        logging.getLogger('power').warning('Power collection failed: %s duration_ms=%d', e, _duration_ms(started_at))
        return {}


def collect_memory():
    """Collect all memory metrics: total, used, free, cached, swap."""
    try:
        import psutil
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        return {
            'total_bytes': vm.total,
            'used_bytes': vm.used,
            'free_bytes': vm.available,
            'cached_bytes': getattr(vm, 'cached', None),
            'swap_used_bytes': swap.used,
            'swap_total_bytes': swap.total,
        }
    except Exception as e:
        logging.getLogger('memory').warning('Memory collection failed: %s', e)
        return {}


def collect_motherboard():
    """Collect motherboard/system info via WMI on Windows."""
    result = {}
    if platform.system() == 'Windows':
        try:
            import wmi
            c = wmi.WMI()
            for board in c.Win32_BaseBoard():
                result['manufacturer'] = board.Manufacturer.strip()
                result['model'] = board.Product.strip()
                break
            for bios in c.Win32_BIOS():
                result['bios_version'] = bios.SMBIOSBIOSVersion.strip()
                break
        except Exception:
            pass
    else:
        try:
            for field, path in [
                ('manufacturer', '/sys/class/dmi/id/board_vendor'),
                ('model', '/sys/class/dmi/id/board_name'),
                ('bios_version', '/sys/class/dmi/id/bios_version'),
            ]:
                try:
                    result[field] = Path(path).read_text().strip()
                except Exception:
                    result[field] = 'unknown'
        except Exception:
            pass
    return result


def _get_windows_disk_io():
    """Get per-physical-disk I/O counters on Windows.

    psutil returns keys like 'PhysicalDrive0', 'PhysicalDrive1'.
    Returns dict: { 'PhysicalDrive0': {read_bytes, write_bytes, read_iops, write_iops, busy_time_ms}, ... }
    Note: busy_time_ms is only available on Linux; on Windows it will be None.
    """
    try:
        import psutil
        io = psutil.disk_io_counters(perdisk=True)
        if not io:
            return {}
    except Exception:
        return {}

    result = {}
    for name, counters in io.items():
        if not name.startswith('PhysicalDrive'):
            continue
        result[name] = {
            'read_bytes': counters.read_bytes,
            'write_bytes': counters.write_bytes,
            'read_iops': counters.read_count,
            'write_iops': counters.write_count,
            'busy_time_ms': getattr(counters, 'busy_time', None),
        }
    return result


def _get_drive_to_physical_map():
    """Build a mapping from Windows drive letter to PhysicalDrive name.

    Uses wmic CLI commands to get the association chain:
    1. Win32_LogicalDiskToPartition: logical disk -> partition
    2. Win32_DiskDriveToDiskPartition: disk drive -> partition

    Combines both to build: drive letter -> PhysicalDriveN

    Returns dict: {'C': 'PhysicalDrive0', 'D': 'PhysicalDrive1', ...}
    """
    drive_map = {}

    try:
        # Step 1: Get logical disk -> partition mapping
        # Output format: Node,Antecedent,Dependent
        # Antecedent: Win32_DiskPartition.DeviceID="Disk #0, Partition #0"
        # Dependent: Win32_LogicalDisk.DeviceID="C:"
        logical_to_partition = {}
        out = subprocess.run(
            ['wmic', 'path', 'Win32_LogicalDiskToPartition', 'get',
             'Antecedent,Dependent', '/format:csv'],
            capture_output=True, text=True, timeout=15
        )
        if out.returncode != 0:
            logging.getLogger('storage').debug('wmic LogicalDiskToPartition failed')
            return _get_drive_to_physical_map_wmi()

        import re
        for line in out.stdout.strip().split('\n'):
            line = line.strip()
            if not line or line.startswith('Node') or line.startswith('Antecedent'):
                continue
            # Extract partition info from Antecedent: Disk #N, Partition #M
            part_match = re.search(r'Disk #(\d+), Partition #(\d+)', line)
            # Extract drive letter from Dependent: DeviceID="X:"
            drive_match = re.search(r'DeviceID="([A-Z]):"', line)
            if part_match and drive_match:
                disk_idx = int(part_match.group(1))
                part_idx = int(part_match.group(2))
                letter = drive_match.group(1)
                logical_to_partition[(disk_idx, part_idx)] = letter

        if not logical_to_partition:
            logging.getLogger('storage').debug('wmic LogicalDiskToPartition returned no data')
            return _get_drive_to_physical_map_wmi()

        # Step 2: Get disk drive -> partition mapping
        # Antecedent: Win32_DiskDrive.DeviceID="\\.\PHYSICALDRIVE0"
        # Dependent: Win32_DiskPartition.DeviceID="Disk #0, Partition #0"
        disk_to_partition = {}
        out = subprocess.run(
            ['wmic', 'path', 'Win32_DiskDriveToDiskPartition', 'get',
             'Antecedent,Dependent', '/format:csv'],
            capture_output=True, text=True, timeout=15
        )
        if out.returncode != 0:
            logging.getLogger('storage').debug('wmic DiskDriveToDiskPartition failed')
            return _get_drive_to_physical_map_wmi()

        for line in out.stdout.strip().split('\n'):
            line = line.strip()
            if not line or line.startswith('Node') or line.startswith('Antecedent'):
                continue
            # Extract PhysicalDrive index from Antecedent
            phys_match = re.search(r'PHYSICALDRIVE(\d+)', line)
            # Extract partition info from Dependent: Disk #N, Partition #M
            part_match = re.search(r'Disk #(\d+), Partition #(\d+)', line)
            if phys_match and part_match:
                disk_idx = int(phys_match.group(1))
                part_idx = int(part_match.group(2))
                disk_to_partition[(disk_idx, part_idx)] = disk_idx

        # Step 3: Combine both mappings
        # logical_to_partition: (disk_idx, part_idx) -> letter
        # disk_to_partition: (disk_idx, part_idx) -> disk_idx
        # Result: letter -> PhysicalDriveN
        for (disk_idx, part_idx), letter in logical_to_partition.items():
            if (disk_idx, part_idx) in disk_to_partition:
                drive_map[letter] = f'PhysicalDrive{disk_idx}'

        if drive_map:
            logging.getLogger('storage').debug('Drive map from wmic: %s', drive_map)
            return drive_map

    except Exception as e:
        logging.getLogger('storage').debug('wmic drive mapping failed: %s', e)

    return _get_drive_to_physical_map_wmi()


def _get_drive_to_physical_map_wmi():
    """Fallback: build drive-to-physical map using Python WMI module.

    Iterates through all disk drives, their partitions, and logical disks
    to build the complete mapping.
    """
    drive_map = {}
    try:
        import wmi
        c = wmi.WMI()
        for dd in c.Win32_DiskDrive():
            disk_idx = getattr(dd, 'Index', None)
            if disk_idx is None:
                continue
            for partition in dd.associators("Win32_DiskDriveToDiskPartition"):
                for logical_disk in partition.associators("Win32_LogicalDiskToPartition"):
                    drive_letter = logical_disk.DeviceID[0]  # e.g. 'C'
                    drive_map[drive_letter] = f'PhysicalDrive{disk_idx}'
        logging.getLogger('storage').debug('Drive map from WMI: %s', drive_map)
    except Exception as e:
        logging.getLogger('storage').debug('WMI drive mapping failed: %s', e)
    return drive_map


def _partition_letter_to_physical(device_str):
    """Map a Windows drive letter to its PhysicalDrive name.

    This is a compatibility wrapper that uses the pre-built drive map.
    The actual mapping is done once in collect_storage() via _get_drive_to_physical_map().

    Input: 'C:\\' or 'D:\\'
    Output: 'PhysicalDrive0' or similar, or None if not found.
    """
    # This function is kept for compatibility but the actual mapping
    # is now done via _get_drive_to_physical_map() in collect_storage()
    drive_letter = device_str[0].upper()
    try:
        import wmi
        c = wmi.WMI()
        for ld in c.Win32_LogicalDisk(DriveType=3):
            if ld.DeviceID.startswith(drive_letter):
                for assoc in ld.associators("Win32_LogicalDiskToPartition"):
                    for pdisk in assoc.associators("Win32_DiskPartitionToDiskDrive"):
                        idx = getattr(pdisk, 'Index', None)
                        if idx is not None:
                            return f'PhysicalDrive{idx}'
    except Exception:
        pass
    return None


def _windows_partition_to_physical(device_str):
    """Map a Windows partition device string to its PhysicalDrive name.

    Input: 'C:\\' or 'D:\\' (from psutil.disk_partitions().device)
    Output: 'PhysicalDrive0' or similar, or None if not found.
    """
    try:
        import wmi
        c = wmi.WMI()
        drive_letter = device_str[0].upper()
        for ld in c.Win32_LogicalDisk(DriveType=3):
            if ld.DeviceID.startswith(drive_letter):
                for assoc in ld.associators("Win32_LogicalDiskToPartition"):
                    for pdisk in assoc.associators("Win32_DiskPartitionToDiskDrive"):
                        return pdisk.DeviceID  # e.g. \\.\PHYSICALDRIVE0
    except Exception:
        pass
    return None


def _normalize_physical_drive_name(device_id):
    """Normalize a Windows physical drive ID to a consistent name.

    Input: '\\\\.\\PHYSIVE0' or '\\\\.\\PhysicalDrive0'
    Output: 'PhysicalDrive0'
    """
    import re
    m = re.search(r'(PhysicalDrive\d+)', device_id)
    if m:
        return m.group(1)
    return device_id


def _get_windows_disks_wmi():
    """Fallback: get disk partitions via WMI when psutil returns empty results.

    Returns a list of dicts with device, mountpoint, fstype - same format
    as psutil.disk_partitions() entries.
    """
    try:
        import wmi
        c = wmi.WMI()
        disks = []
        for disk in c.Win32_LogicalDisk(DriveType=3):
            # DriveType=3 = Local Disk (fixed HDD/SSD)
            disks.append(type('Partition', (), {
                'device': disk.DeviceID + '\\',
                'mountpoint': disk.DeviceID + '\\',
                'fstype': disk.FileSystem or '',
                'opts': '',
            })())
        return disks
    except Exception:
        return []


def _get_windows_disk_hardware():
    """Return per-physical-disk hardware identifiers via WMI.

    Maps 'PhysicalDriveN' to model/vendor/serial/wwn. WWN is not exposed
    reliably through Win32_DiskDrive, so it stays None unless a future source
    provides it. Every lookup is best-effort: missing WMI or an unavailable
    field yields None rather than aborting collection.
    """
    hardware = {}
    try:
        import wmi
        c = wmi.WMI()
        for disk in c.Win32_DiskDrive():
            index = getattr(disk, 'Index', None)
            if index is None:
                continue
            name = f'PhysicalDrive{index}'
            model = (getattr(disk, 'Model', None) or '').strip() or None
            vendor = (getattr(disk, 'Manufacturer', None) or '').strip() or None
            serial = (getattr(disk, 'SerialNumber', None) or '').strip() or None
            wwn = None
            hardware[name] = {
                'model': model,
                'vendor': vendor,
                'serial': serial,
                'wwn': wwn,
            }
        logging.getLogger('storage').debug(
            'Disk hardware identifiers discovered: disks=%d', len(hardware)
        )
    except Exception as e:
        logging.getLogger('storage').debug(
            'Disk hardware identifiers unavailable: %s', e
        )
    return hardware


def collect_storage():
    """Collect all storage metrics per disk: capacity, usage, temp, smart,
    plus disk I/O counters (throughput, IOPS, utilization).

    I/O counters are per-physical-disk. All partitions on the same physical
    disk share the same I/O counters. Counters are cumulative; deltas are
    computed server-side during ingest.
    """
    try:
        import psutil
        disks = []
        # Get per-physical-disk I/O counters once
        disk_io = _get_windows_disk_io() if platform.system() == 'Windows' else {}
        # Build drive-to-physical map once for all partitions
        drive_map = _get_drive_to_physical_map() if platform.system() == 'Windows' and disk_io else {}
        # Hardware identifiers keyed by PhysicalDriveN (Windows only)
        disk_hardware = (
            _get_windows_disk_hardware() if platform.system() == 'Windows' else {}
        )
        partitions = psutil.disk_partitions()
        # On Windows, if psutil returns no partitions, fall back to WMI
        if platform.system() == 'Windows' and not partitions:
            partitions = _get_windows_disks_wmi()
        for part in partitions:
            # Skip virtual/special filesystems on non-Windows
            if platform.system() != 'Windows':
                if part.fstype in ('squashfs', 'tmpfs', 'devtmpfs'):
                    continue
            # On Windows, skip CD-ROM and removable drives with no media
            if platform.system() == 'Windows':
                if part.fstype == '' or part.fstype.lower() == 'cdfs':
                    continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
                disk = {
                    'device': part.device,
                    'mountpoint': part.mountpoint,
                    'fstype': part.fstype,
                    'capacity_bytes': usage.total,
                    'usage_pct': round(usage.percent, 1),
                    'temp_c': None,
                    'smart_health': '',
                    'model': None,
                    'vendor': None,
                    'serial': None,
                    'wwn': None,
                }
                # Attach hardware identifiers and I/O counters (Windows)
                if platform.system() == 'Windows' and drive_map:
                    drive_letter = part.device[0].upper()
                    phys_name = drive_map.get(drive_letter)
                    if phys_name:
                        hw = disk_hardware.get(phys_name)
                        if hw:
                            disk['model'] = hw.get('model')
                            disk['vendor'] = hw.get('vendor')
                            disk['serial'] = hw.get('serial')
                            disk['wwn'] = hw.get('wwn')
                        io = disk_io.get(phys_name, {})
                        disk['read_bytes'] = io.get('read_bytes')
                        disk['write_bytes'] = io.get('write_bytes')
                        disk['read_iops'] = io.get('read_iops')
                        disk['write_iops'] = io.get('write_iops')
                        disk['busy_time_ms'] = io.get('busy_time_ms')
                        logging.getLogger('storage').debug(
                            'I/O for %s mapped to %s', part.device, phys_name)
                    else:
                        logging.getLogger('storage').debug(
                            'No physical drive mapping for %s, I/O not attached', part.device)
                elif platform.system() == 'Linux':
                    try:
                        out = subprocess.run(
                            ['sudo', 'smartctl', '-a', part.device],
                            capture_output=True, text=True, timeout=5
                        )
                        for line in out.stdout.splitlines():
                            if 'Temperature' in line and 'Celsius' in line:
                                parts_w = line.split()
                                for i, w in enumerate(parts_w):
                                    if w.replace('.', '').isdigit() and i > 0:
                                        disk['temp_c'] = float(w)
                                        break
                    except Exception:
                        pass
                else:
                    disk['device'] = _get_physical_disk_name(part.device)
                    disk['smart_health'] = 'unsupported'
                disks.append(disk)
            except PermissionError:
                logging.getLogger('storage').debug('Permission denied for %s, skipping', part.device)
                continue
            except OSError as e:
                logging.getLogger('storage').debug('OS error for %s: %s, skipping', part.device, e)
                continue
        return disks
    except Exception as e:
        logging.getLogger('storage').warning('Storage collection failed: %s', e)
        return []


def _get_physical_drive_for_partition(partition_letter):
    """Map a Windows partition letter to a physical drive number using WMI."""
    try:
        import wmi
        c = wmi.WMI()
        drive_letter = partition_letter[0].upper()
        for ld in c.Win32_LogicalDisk(DriveType=3):
            if ld.DeviceID.startswith(drive_letter):
                for assoc in ld.associators("Win32_LogicalDiskToPartition"):
                    for pdisk in assoc.associators("Win32_DiskPartitionToDiskDrive"):
                        return pdisk.DeviceID  # e.g. \\.\PHYSICALDRIVE0
    except Exception:
        pass
    return None


def _read_smart_windows(physical_drive):
    """Read SMART health status from a physical drive on Windows."""
    try:
        import wmi
        c = wmi.WMI(namespace='root\\wmi')
        for disk in c.MSStorageDriver_FailurePredictStatus():
            if disk.PredictFailure:
                return 'FAILING'
            else:
                return 'OK'
    except Exception:
        pass
    return None


def _get_physical_disk_name(device):
    """Get a friendly disk name on Windows."""
    try:
        import wmi
        c = wmi.WMI()
        for disk in c.Win32_DiskDrive():
            return disk.Model
    except Exception:
        pass
    return device


def collect_network():
    """Collect all network metrics per interface."""
    try:
        import psutil
        interfaces = []
        stats = psutil.net_io_counters(pernic=True)
        addrs = psutil.net_if_addrs()
        for iface, snic in stats.items():
            # Skip loopback
            if iface.lower() in ('lo', 'loopback'):
                continue
            entry = {
                'interface': iface,
                'rx_bytes': snic.bytes_recv,
                'tx_bytes': snic.bytes_sent,
                'rx_errors': snic.errin,
                'tx_errors': snic.errout,
            }
            # IPv4
            if iface in addrs:
                for a in addrs[iface]:
                    if a.family.name == 'AF_INET':
                        entry['ipv4'] = a.address
                        break
            # Skip interfaces with loopback IPv4 or no IPv4
            if not entry.get('ipv4') or entry['ipv4'].startswith('127.'):
                continue
            # Link speed on Windows via WMI
            if platform.system() == 'Windows':
                try:
                    import wmi
                    c = wmi.WMI()
                    for nic in c.Win32_NetworkAdapter(NetEnabled=True):
                        for nic_config in nic.associators("Win32_NetworkAdapterSetting"):
                            pass
                        if nic.Speed:
                            entry['link_speed_mbps'] = int(nic.Speed) // 1_000_000
                            break
                except Exception:
                    pass
            else:
                try:
                    speed_path = Path(f'/sys/class/net/{iface}/speed')
                    speed = int(speed_path.read_text().strip())
                    if speed > 0:
                        entry['link_speed_mbps'] = speed
                except Exception:
                    pass
            interfaces.append(entry)
        return interfaces
    except Exception as e:
        logging.getLogger('network').warning('Network collection failed: %s', e)
        return []


# PCI Subvendor ID -> Human-readable name mapping
# Based on PCI ID Repository and common GPU subvendor IDs
GPU_SUBVENDOR_MAP = {
    0x10DE: "NVIDIA",
    0x1043: "ASUS",
    0x1458: "Gigabyte",
    0x1462: "MSI",
    0x19DA: "Zotac",
    0x1E04: "Inno3D",
    0x3842: "EVGA",
    0x1569: "Palit",
    0x107D: "Leadtek",
    0x11A9: "InnoVISION",
    0x1B4C: "Galax / KFA2",
    0x196E: "PNY",
    0x10B0: "Gainward",
    0x103C: "HP",
    0x17AA: "Lenovo",
    0x1028: "Dell",
    0x144D: "Samsung",
    0x1014: "IBM",
    0x152D: "Quanta",
}


def _get_gpu_subvendor_name(pci_subsystem_id):
    """Extract subvendor name from PCI subsystem ID."""
    if pci_subsystem_id is None:
        return None
    subvendor_id = pci_subsystem_id & 0xFFFF
    return GPU_SUBVENDOR_MAP.get(subvendor_id, f"Unknown (0x{subvendor_id:04X})")


def _nvml_bytes_to_str(value):
    """pynvml returns bytes on Python 3; decode to str (None-safe)."""
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    value = value.strip() if isinstance(value, str) else value
    return value or None


def _nvml_call(pynvml, function_name, handle, *args, default=None, gpu_index=None):
    """Call one optional NVML metric function without failing the whole GPU."""
    try:
        function = getattr(pynvml, function_name)
        return function(handle, *args)
    except Exception as e:
        logging.getLogger('gpu').debug(
            'GPU %s metric %s unavailable: %s',
            gpu_index if gpu_index is not None else '?',
            function_name,
            e,
        )
        return default


def collect_single_gpu(index):
    """Collect one GPU's metrics in the current process.

    This function is called by an isolated worker process. Optional metric
    failures become None, while an inability to obtain the device handle is
    reported to the parent worker wrapper. NVML is always shut down in finally.
    """
    import pynvml

    initialized = False
    try:
        pynvml.nvmlInit()
        initialized = True

        handle = pynvml.nvmlDeviceGetHandleByIndex(index)

        # Core telemetry is independently guarded. A card with broken memory
        # or utilization telemetry can still contribute its identity and any
        # other metrics that remain readable.
        info = _nvml_call(
            pynvml, 'nvmlDeviceGetMemoryInfo', handle,
            gpu_index=index,
        )
        if info is None:
            raise RuntimeError('GPU memory information is unavailable')

        util = _nvml_call(
            pynvml, 'nvmlDeviceGetUtilizationRates', handle,
            gpu_index=index,
        )
        if util is None:
            raise RuntimeError('GPU utilization information is unavailable')

        temp = _nvml_call(
            pynvml, 'nvmlDeviceGetTemperature', handle,
            getattr(pynvml, 'NVML_TEMPERATURE_GPU', 0),
            gpu_index=index,
        )
        fan = _nvml_call(
            pynvml, 'nvmlDeviceGetFanSpeed', handle,
            gpu_index=index,
        )

        raw_power = _nvml_call(
            pynvml, 'nvmlDeviceGetPowerUsage', handle,
            gpu_index=index,
        )
        power = raw_power / 1000.0 if raw_power is not None else None

        raw_power_limit = _nvml_call(
            pynvml, 'nvmlDeviceGetEnforcedPowerLimit', handle,
            gpu_index=index,
        )
        power_limit = (
            raw_power_limit / 1000.0
            if raw_power_limit is not None else None
        )

        # PCIe link information: fail each field independently.
        pcie_current_gen = _nvml_call(
            pynvml, 'nvmlDeviceGetCurrPcieLinkGeneration', handle,
            gpu_index=index,
        )
        pcie_max_gen = _nvml_call(
            pynvml, 'nvmlDeviceGetMaxPcieLinkGeneration', handle,
            gpu_index=index,
        )
        pcie_current_width = _nvml_call(
            pynvml, 'nvmlDeviceGetCurrPcieLinkWidth', handle,
            gpu_index=index,
        )
        pcie_max_width = _nvml_call(
            pynvml, 'nvmlDeviceGetMaxPcieLinkWidth', handle,
            gpu_index=index,
        )

        # PCIe throughput in KB/s (NVML samples a byte counter over 20 ms, so
        # this is an instantaneous rate — averaged downstream, never summed).
        # Each counter fails independently; vGPU/MIG raises NOT_SUPPORTED -> None.
        tx_throughput = _nvml_call(
            pynvml, 'nvmlDeviceGetPcieThroughput', handle,
            getattr(pynvml, 'NVML_PCIE_UTIL_TX_BYTES', 0),
            gpu_index=index,
        )
        rx_throughput = _nvml_call(
            pynvml, 'nvmlDeviceGetPcieThroughput', handle,
            getattr(pynvml, 'NVML_PCIE_UTIL_RX_BYTES', 1),
            gpu_index=index,
        )

        # Clock speeds are also independent so one unsupported clock domain
        # does not suppress the other.
        gpu_core_clock_mhz = _nvml_call(
            pynvml, 'nvmlDeviceGetClockInfo', handle,
            getattr(pynvml, 'NVML_CLOCK_GRAPHICS', 0),
            gpu_index=index,
        )
        gpu_mem_clock_mhz = _nvml_call(
            pynvml, 'nvmlDeviceGetClockInfo', handle,
            getattr(pynvml, 'NVML_CLOCK_MEM', 2),
            gpu_index=index,
        )

        # UUID and name are useful identifiers, but their failure should not
        # discard otherwise valid telemetry from this card.
        raw_uuid = _nvml_call(
            pynvml, 'nvmlDeviceGetUUID', handle,
            gpu_index=index,
        )
        raw_name = _nvml_call(
            pynvml, 'nvmlDeviceGetName', handle,
            gpu_index=index,
            default='Unknown',
        ) or 'Unknown'

        raw_uuid = _nvml_bytes_to_str(raw_uuid)
        raw_name = _nvml_bytes_to_str(raw_name) or 'Unknown'
        if not raw_uuid:
            raise RuntimeError('GPU UUID is unavailable; cannot safely identify this GPU')

        # PCI information and board identification.
        pci_info = _nvml_call(
            pynvml, 'nvmlDeviceGetPciInfo', handle,
            gpu_index=index,
        )
        gpu_subvendor = None
        if pci_info and hasattr(pci_info, 'pciSubSystemId'):
            gpu_subvendor = _get_gpu_subvendor_name(pci_info.pciSubSystemId)

        gpu_board_part = _nvml_bytes_to_str(_nvml_call(
            pynvml, 'nvmlDeviceGetBoardPartNumber', handle,
            gpu_index=index,
        ))

        gpu_vbios = _nvml_bytes_to_str(_nvml_call(
            pynvml, 'nvmlDeviceGetVbiosVersion', handle,
            gpu_index=index,
        ))

        pci_bus_id = None
        if pci_info and hasattr(pci_info, 'busId'):
            pci_bus_id = _nvml_bytes_to_str(pci_info.busId)

        # GPU architecture.
        gpu_architecture = None
        arch_val = _nvml_call(
            pynvml, 'nvmlDeviceGetArchitecture', handle,
            gpu_index=index,
        )
        if arch_val is not None:
            arch_map = {
                0: 'Unknown', 1: 'Fermi', 2: 'Kepler', 3: 'Maxwell',
                4: 'Pascal', 5: 'Volta', 6: 'Turing', 7: 'Ampere',
                8: 'Ada', 9: 'Hopper', 10: 'Blackwell',
            }
            gpu_architecture = arch_map.get(
                arch_val, f'Unknown({arch_val})'
            )

        # Bus type.
        gpu_bus_type = None
        bus_type = _nvml_call(
            pynvml, 'nvmlDeviceGetBusType', handle,
            gpu_index=index,
        )
        if bus_type is not None:
            gpu_bus_type = (
                'PCIe' if bus_type in (0, 2)
                else 'NVLink' if bus_type == 1
                else f'Unknown({bus_type})'
            )

        # Board ID and serial number.
        gpu_board_id = _nvml_call(
            pynvml, 'nvmlDeviceGetBoardId', handle,
            gpu_index=index,
        )
        gpu_serial = _nvml_bytes_to_str(_nvml_call(
            pynvml, 'nvmlDeviceGetSerial', handle,
            gpu_index=index,
        ))

        gpu_pci_subsystem = None
        if pci_info and hasattr(pci_info, 'pciSubSystemId'):
            subsys_vendor = pci_info.pciSubSystemId & 0xFFFF
            subsys_device = (pci_info.pciSubSystemId >> 16) & 0xFFFF
            if subsys_vendor != 0 or subsys_device != 0:
                gpu_pci_subsystem = (
                    f'{subsys_vendor:04x}:{subsys_device:04x}'
                )

        # INFOROM versions.
        gpu_inforom = None
        inforom_versions = {}
        get_inforom = getattr(pynvml, 'nvmlDeviceGetInforomVersion', None)
        if get_inforom is not None:
            for rom_type, rom_name in ((0, 'OEM'), (1, 'EFI'), (2, 'VBIOS')):
                try:
                    ver = _nvml_bytes_to_str(get_inforom(handle, rom_type))
                    if ver:
                        inforom_versions[rom_name] = ver
                except Exception as e:
                    logging.getLogger('gpu').debug(
                        'GPU %d INFOROM %s unavailable: %s', index, rom_name, e
                    )
        if inforom_versions:
            gpu_inforom = inforom_versions

        # Thermal thresholds. Build only the constants supported by the
        # installed pynvml version and query each threshold independently.
        thermal_constant_names = (
            ('NVML_TEMPERATURE_THRESHOLD_SHUTDOWN', 'shutdown_c'),
            ('NVML_TEMPERATURE_THRESHOLD_SLOWDOWN', 'slowdown_c'),
            ('NVML_TEMPERATURE_THRESHOLD_MEM_MAX', 'mem_max_c'),
            ('NVML_TEMPERATURE_THRESHOLD_GPU_MAX', 'gpu_max_c'),
            ('NVML_TEMPERATURE_THRESHOLD_ACOUSTIC_MAX', 'acoustic_max_c'),
            ('NVML_TEMPERATURE_THRESHOLD_GPS_CURR', 'gps_current_c'),
        )
        gpu_thermal = {}
        get_temperature_threshold = getattr(
            pynvml, 'nvmlDeviceGetTemperatureThreshold', None
        )
        if get_temperature_threshold is not None:
            for constant_name, field_name in thermal_constant_names:
                threshold = getattr(pynvml, constant_name, None)
                if threshold is None:
                    continue
                try:
                    value = get_temperature_threshold(handle, threshold)
                    gpu_thermal[field_name] = int(value) if value != 0 else None
                except Exception as e:
                    logging.getLogger('gpu').debug(
                        'GPU %d thermal threshold %s unavailable: %s',
                        index, field_name, e,
                    )
                    gpu_thermal[field_name] = None
        if not any(value is not None for value in gpu_thermal.values()):
            gpu_thermal = None

        # Dynamic P-states are not currently collected.
        gpu_pstates = None

        # Maximum clock values per supported domain.
        clock_constant_names = (
            ('NVML_CLOCK_GRAPHICS', 'graphics_mhz'),
            ('NVML_CLOCK_MEM', 'mem_mhz'),
            ('NVML_CLOCK_SM', 'sm_mhz'),
            ('NVML_CLOCK_VIDEO', 'video_mhz'),
        )
        gpu_max_clocks = {}
        get_max_clock = getattr(pynvml, 'nvmlDeviceGetMaxClockInfo', None)
        if get_max_clock is not None:
            for constant_name, field_name in clock_constant_names:
                clock_domain = getattr(pynvml, constant_name, None)
                if clock_domain is None:
                    continue
                try:
                    gpu_max_clocks[field_name] = int(
                        get_max_clock(handle, clock_domain)
                    )
                except Exception as e:
                    logging.getLogger('gpu').debug(
                        'GPU %d maximum clock %s unavailable: %s',
                        index, field_name, e,
                    )
                    gpu_max_clocks[field_name] = None
        if not any(value is not None for value in gpu_max_clocks.values()):
            gpu_max_clocks = None

        # MIG mode.
        gpu_mig_mode = None
        mig_result = _nvml_call(
            pynvml, 'nvmlDeviceGetMigMode', handle,
            gpu_index=index,
        )
        if mig_result is not None:
            try:
                # Some pynvml versions expose (current, pending).
                gpu_mig_mode = int(
                    mig_result[0] if isinstance(mig_result, (tuple, list))
                    else mig_result
                )
            except (TypeError, ValueError, IndexError):
                gpu_mig_mode = None

        # BAR1 memory.
        gpu_bar1 = None
        bar1 = _nvml_call(
            pynvml, 'nvmlDeviceGetBAR1MemoryInfo', handle,
            gpu_index=index,
        )
        if bar1 is not None:
            try:
                gpu_bar1 = {
                    'total_mb': int(bar1.bar1Total) // (1024 * 1024),
                    'used_mb': int(bar1.bar1Used) // (1024 * 1024),
                    'free_mb': int(bar1.bar1Free) // (1024 * 1024),
                }
            except (AttributeError, TypeError, ValueError) as e:
                logging.getLogger('gpu').debug(
                    'GPU %d BAR1 parsing failed: %s', index, e
                )

        # Safely unpack memory and utilization structures.
        mem_total = getattr(info, 'total', None) if info is not None else None
        mem_used = getattr(info, 'used', None) if info is not None else None
        mem_free = getattr(info, 'free', None) if info is not None else None
        gpu_util = getattr(util, 'gpu', None) if util is not None else None
        mem_controller_util = (
            getattr(util, 'memory', None) if util is not None else None
        )

        mem_util_pct = None
        if mem_total and mem_used is not None:
            mem_util_pct = round(mem_used / mem_total * 100, 1)

        vram_bandwidth_saturation = None
        if mem_controller_util is not None and gpu_util is not None:
            vram_bandwidth_saturation = round(
                mem_controller_util / max(gpu_util, 1.0), 4
            )

        return {
            'uuid': raw_uuid,
            'model': raw_name,
            # Static identifiers
            'gpu_subvendor': gpu_subvendor,
            'gpu_board_part_number': gpu_board_part,
            # Phase 2 static identifiers
            'gpu_vbios': gpu_vbios,
            'pci_bus_id': pci_bus_id,
            'gpu_architecture': gpu_architecture,
            'gpu_bus_type': gpu_bus_type,
            'gpu_board_id': gpu_board_id,
            'gpu_serial': gpu_serial,
            'gpu_pci_subsystem': gpu_pci_subsystem,
            'gpu_inforom': gpu_inforom,
            # Phase 3 performance / thermal / topology
            'gpu_thermal_thresholds': gpu_thermal,
            'gpu_pstates_util': gpu_pstates,
            'gpu_max_clocks': gpu_max_clocks,
            'gpu_mig_mode': gpu_mig_mode,
            'gpu_bar1_mb': gpu_bar1,
            'mem_total_mb': (
                mem_total // (1024 * 1024) if mem_total is not None else None
            ),
            'mem_used_mb': (
                mem_used // (1024 * 1024) if mem_used is not None else None
            ),
            'mem_free_mb': (
                mem_free // (1024 * 1024) if mem_free is not None else None
            ),
            'mem_util_pct': mem_util_pct,
            'mem_controller_util_pct': mem_controller_util,
            'gpu_util_pct': gpu_util,
            'vram_bandwidth_saturation': vram_bandwidth_saturation,
            'temp_c': temp,
            'fan_speed_pct': fan,
            'power_draw_w': power,
            'power_limit_w': power_limit,
            'pcie_current_gen': pcie_current_gen,
            'pcie_max_gen': pcie_max_gen,
            'pcie_current_width': pcie_current_width,
            'pcie_max_width': pcie_max_width,
            # NEW: PCIe throughput, KB/s (schema 1.23)
            'tx_throughput': tx_throughput,
            'rx_throughput': rx_throughput,
            'gpu_core_clock_mhz': gpu_core_clock_mhz,
            'gpu_mem_clock_mhz': gpu_mem_clock_mhz,
        }

    finally:
        if initialized:
            try:
                pynvml.nvmlShutdown()
            except Exception as e:
                logging.getLogger('gpu').debug(
                    'GPU %d NVML shutdown failed: %s', index, e
                )


def _enter_worker_process_group():
    """Put an isolated worker and its subprocesses in a private process group.

    On POSIX this isolates nvidia-smi into a private process group. On Windows
    the parent uses taskkill /T instead (see _taskkill_tree).
    """
    if os.name == 'posix':
        try:
            os.setsid()
        except OSError:
            # The parent still has a direct-process terminate/kill fallback.
            pass


def _signal_worker(process, sig):
    """Signal a worker process group, falling back to the worker PID."""
    if process is None or process.pid is None:
        return

    if os.name == 'posix':
        try:
            os.killpg(process.pid, sig)
            return
        except ProcessLookupError:
            pass
        except PermissionError:
            logging.getLogger('gpu').warning(
                'Permission denied signaling worker process group pid=%s',
                process.pid,
            )
        except OSError as e:
            logging.getLogger('gpu').debug(
                'Process-group signal failed for pid=%s: %s', process.pid, e
            )

    try:
        # multiprocessing.Process does not expose send_signal(). Use its
        # supported direct-PID methods when the private process group is not
        # available yet (for example, if the timeout happens before setsid()).
        if sig == signal.SIGTERM:
            process.terminate()
        elif sig == signal.SIGKILL:
            process.kill()
        else:
            os.kill(process.pid, sig)
    except (OSError, ValueError, AssertionError, AttributeError):
        pass


def _gpu_count_worker(conn):
    """Discover the NVML device count in a killable child process."""
    _enter_worker_process_group()
    logging.disable(logging.CRITICAL)
    pynvml = None
    initialized = False
    success = False
    result = None
    try:
        import pynvml
        pynvml.nvmlInit()
        initialized = True
        result = int(pynvml.nvmlDeviceGetCount())
        success = True
    except BaseException as e:
        result = repr(e)
    finally:
        if initialized:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
        try:
            conn.send((success, result))
        except Exception:
            pass
        conn.close()


def _gpu_driver_version_worker(conn):
    """Read the NVIDIA driver version through NVML in an isolated worker."""
    _enter_worker_process_group()
    logging.disable(logging.CRITICAL)
    pynvml = None
    initialized = False
    success = False
    result = None
    try:
        import pynvml
        pynvml.nvmlInit()
        initialized = True
        getter = getattr(pynvml, 'nvmlSystemGetDriverVersion', None)
        if getter is None:
            raise RuntimeError('nvmlSystemGetDriverVersion is unavailable')
        result = _nvml_bytes_to_str(getter())
        success = bool(result)
    except BaseException as e:
        result = repr(e)
    finally:
        if initialized:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
        try:
            conn.send((success, result))
        except Exception:
            pass
        conn.close()


def _gpu_metrics_worker(index, conn):
    """Collect one GPU and return a serializable dictionary to the parent.

    GPU workers inherit the parent's logging handlers when using fork. Disable
    child-side logging so parallel workers never write concurrently to the same
    rotating log file. The parent records each returned success or failure.
    """
    _enter_worker_process_group()
    logging.disable(logging.CRITICAL)
    success = False
    result = None
    try:
        result = collect_single_gpu(index)
        success = isinstance(result, dict)
    except BaseException as e:
        result = repr(e)
    finally:
        try:
            conn.send((success, result))
        except Exception:
            pass
        conn.close()


def _get_gpu_multiprocessing_context():
    """Return the multiprocessing context used for GPU workers.

    On Windows only ``spawn`` is available: the child interpreter re-imports
    this module and receives arguments by pickle. All worker targets are
    module-level functions, NVML is imported only inside the workers, and
    nothing executes at import time.
    """
    # Windows only provides ``spawn``. Child processes re-import this script;
    # the module has no import-time side effects and main() is guarded.
    return mp.get_context('spawn')


def _taskkill_tree(pid):
    """Ask Windows to terminate a worker and every child (nvidia-smi) it owns."""
    if os.name != 'nt' or pid is None:
        return
    try:
        subprocess.run(
            ['taskkill', '/F', '/T', '/PID', str(pid)],
            capture_output=True, text=True, timeout=5,
        )
    except Exception as e:
        logging.getLogger('gpu').debug(
            'taskkill tree cleanup failed for pid=%s: %s', pid, e
        )


def _stop_worker(process, description, force=False):
    """Stop a worker without allowing cleanup to block the telemetry parent.

    ``force=True`` is used after a watchdog timeout. It signals the worker's
    private process group with SIGTERM then SIGKILL, covering an nvidia-smi
    child as well as the Python worker. Joins are always bounded.

    A Windows worker blocked behind a hung GPU driver call cannot disappear
    until that call returns. In that case the parent stops waiting and the
    telemetry parent continues.
    """
    if process is None:
        return

    worker_logger = logging.getLogger('gpu')
    try:
        if force:
            # On Windows terminating the worker does not reap its nvidia-smi
            # grandchild, so request a process-tree kill first.
            _taskkill_tree(process.pid)
            _signal_worker(process, signal.SIGTERM)
            # Do not reap the leader before SIGKILL: the process-group ID is
            # its PID, and a descendant may still be alive after its leader.
            time.sleep(0.15)
            _signal_worker(process, signal.SIGKILL)
            process.join(timeout=0.5)
        else:
            if process.is_alive():
                process.join(timeout=0.2)
            if process.is_alive():
                _signal_worker(process, signal.SIGTERM)
                process.join(timeout=0.25)
            if process.is_alive():
                _signal_worker(process, signal.SIGKILL)
                process.join(timeout=0.5)

        if process.is_alive():
            worker_logger.error(
                '%s remains present after bounded cleanup (possibly uninterruptible kernel sleep); '
                'parent will not wait further',
                description,
            )

            # multiprocessing registers every started Process in its private
            # child set. Its interpreter-exit handler unconditionally joins
            # every registered child, including daemon processes. A worker
            # stuck in an uninterruptible kernel sleep can therefore make
            # Python hang at shutdown even though this watchdog correctly
            # stopped waiting for it above. SIGKILL has already been sent by
            # the cleanup paths; detach an unreaped worker so multiprocessing
            # does not perform an unbounded join during interpreter shutdown.
            # The orphaned task will be re-parented and reaped by the system
            # when the kernel call eventually returns.
            try:
                mp.process._children.discard(process)
                worker_logger.warning(
                    '%s worker detached from multiprocessing shutdown tracking: pid=%s',
                    description,
                    process.pid,
                )
            except Exception as detach_error:
                worker_logger.critical(
                    'Could not detach unreaped %s worker from multiprocessing shutdown tracking: %s',
                    description,
                    detach_error,
                )
    except (OSError, AssertionError, ValueError) as e:
        worker_logger.debug('Could not fully reap %s: %s', description, e)


def _run_isolated_gpu_worker(target, args, timeout_s, description):
    """Run one worker with a hard parent-side timeout."""
    worker_logger = logging.getLogger('gpu')
    parent_conn = None
    child_conn = None
    process = None
    force_cleanup = False

    try:
        ctx = _get_gpu_multiprocessing_context()
        parent_conn, child_conn = ctx.Pipe(duplex=False)
        process = ctx.Process(
            target=target,
            args=tuple(args) + (child_conn,),
            daemon=True,
        )
        process.start()
        child_conn.close()
        child_conn = None

        if not parent_conn.poll(timeout_s):
            force_cleanup = True
            worker_logger.error(
                '%s timed out after %.1fs; terminating worker process group',
                description, timeout_s,
            )
            return False, None

        try:
            success, result = parent_conn.recv()
        except EOFError:
            force_cleanup = True
            worker_logger.warning('%s exited without returning a result', description)
            return False, None

        if not success:
            worker_logger.warning('%s failed: %s', description, result)
            return False, None

        return True, result

    except TimeoutError:
        # Do not convert an externally raised timeout into a normal worker
        # failure; let the caller handle it.
        raise
    except Exception as e:
        worker_logger.warning('%s worker execution failed: %s', description, e)
        return False, None

    finally:
        if parent_conn is not None:
            parent_conn.close()
        if child_conn is not None:
            child_conn.close()
        _stop_worker(process, description, force=force_cleanup)


def _get_gpu_timeouts(config):
    """Read and clamp GPU-specific timeouts from agent configuration."""
    config = config or {}
    try:
        discovery_timeout_s = float(config.get('gpu_discovery_timeout_s', 3.0))
        collection_timeout_s = float(config.get('gpu_collection_timeout_s', 6.0))
        process_timeout_s = float(config.get('gpu_process_timeout_s', 4.0))
        driver_timeout_s = float(config.get('gpu_driver_timeout_s', 2.0))
    except (TypeError, ValueError):
        logging.getLogger('gpu').warning('Invalid GPU timeout configuration; using defaults')
        return 3.0, 6.0, 4.0, 2.0

    return (
        max(0.5, min(discovery_timeout_s, 30.0)),
        max(0.5, min(collection_timeout_s, 60.0)),
        max(0.5, min(process_timeout_s, 30.0)),
        max(0.5, min(driver_timeout_s, 15.0)),
    )


def _collect_gpu_metrics_parallel(device_indices, timeout_s):
    """Collect GPUs concurrently, each in its own killable process.

    All workers share one wall-clock deadline. Ready connections are consumed
    as soon as they complete, so one slow GPU does not delay reporting another
    GPU's actual completion time.
    """
    worker_logger = logging.getLogger('gpu')
    ctx = _get_gpu_multiprocessing_context()
    workers = []
    results = {}
    force_cleanup_indices = set()

    try:
        for index in device_indices:
            parent_conn = None
            child_conn = None
            process = None
            try:
                parent_conn, child_conn = ctx.Pipe(duplex=False)
                process = ctx.Process(
                    target=_gpu_metrics_worker,
                    args=(index, child_conn),
                    daemon=True,
                )
                process.start()
                child_conn.close()
                child_conn = None
                workers.append({
                    'index': index,
                    'process': process,
                    'parent_conn': parent_conn,
                    'started_at': time.monotonic(),
                })
                parent_conn = None
                process = None
            except Exception as e:
                worker_logger.warning(
                    'Could not start worker for GPU %d: %s', index, e
                )
                if parent_conn is not None:
                    parent_conn.close()
                if child_conn is not None:
                    child_conn.close()
                if process is not None:
                    _stop_worker(process, f'GPU {index}')

        deadline = time.monotonic() + timeout_s
        pending = {item['parent_conn']: item for item in workers}

        while pending:
            remaining = max(0.0, deadline - time.monotonic())
            ready_connections = wait_for_connections(
                list(pending.keys()), timeout=remaining
            )
            if not ready_connections:
                break

            for conn in ready_connections:
                item = pending.pop(conn)
                index = item['index']
                try:
                    success, result = conn.recv()
                except EOFError:
                    force_cleanup_indices.add(index)
                    worker_logger.warning(
                        'GPU %d worker exited without returning a result', index
                    )
                    continue
                except (OSError, EOFError) as e:
                    force_cleanup_indices.add(index)
                    worker_logger.warning(
                        'GPU %d worker communication failed: %s', index, e
                    )
                    continue

                if success and isinstance(result, dict):
                    results[index] = result
                    worker_logger.info(
                        'GPU %d collection completed: model=%s uuid=%s pci_bus_id=%s '
                        'temperature_c=%s fan_pct=%s power_w=%s power_limit_w=%s '
                        'gpu_util_pct=%s memory_util_pct=%s duration_ms=%d',
                        index,
                        _log_value(result.get('model')),
                        _log_value(result.get('uuid')),
                        _log_value(result.get('pci_bus_id')),
                        _log_value(result.get('temp_c')),
                        _log_value(result.get('fan_speed_pct')),
                        _log_value(result.get('power_draw_w')),
                        _log_value(result.get('power_limit_w')),
                        _log_value(result.get('gpu_util_pct')),
                        _log_value(result.get('mem_controller_util_pct')),
                        _duration_ms(item['started_at']),
                    )
                else:
                    force_cleanup_indices.add(index)
                    worker_logger.warning(
                        'GPU %d collection failed: %s', index, result
                    )

        for conn, item in pending.items():
            force_cleanup_indices.add(item['index'])
            worker_logger.error(
                'GPU %d collection timed out after %.1fs; worker process group will be terminated', item['index'], timeout_s
            )

        return [results[index] for index in sorted(results)]

    finally:
        for item in workers:
            try:
                item['parent_conn'].close()
            except Exception:
                pass
            _stop_worker(
                item['process'], f"GPU {item['index']}",
                force=item['index'] in force_cleanup_indices,
            )


def collect_gpu_device_count(config=None):
    """Discover GPU count in an isolated worker with a hard parent timeout."""
    started_at = time.monotonic()
    logger = logging.getLogger('gpu')
    discovery_timeout_s, _, _, _ = _get_gpu_timeouts(config)

    success, device_count = _run_isolated_gpu_worker(
        _gpu_count_worker,
        (),
        discovery_timeout_s,
        'GPU enumeration',
    )

    if not success:
        logger.warning('GPU enumeration unavailable; skipping GPU telemetry')
        _log_collection_complete(
            'gpu', 'GPU enumeration', started_at,
            detected=0,
            status='unavailable',
        )
        return None

    try:
        device_count = int(device_count)
    except (TypeError, ValueError):
        logger.warning('GPU enumeration returned an invalid device count: %r', device_count)
        _log_collection_complete(
            'gpu', 'GPU enumeration', started_at,
            detected='unknown',
            status='invalid_result',
        )
        return None

    logger.info(
        'GPU enumeration completed: detected=%d duration_ms=%d',
        device_count, _duration_ms(started_at),
    )
    return max(0, device_count)


def collect_nvidia_driver_version(config=None):
    """Read the NVIDIA driver version through a separately timed NVML worker."""
    started_at = time.monotonic()
    logger = logging.getLogger('software')
    _, _, _, driver_timeout_s = _get_gpu_timeouts(config)

    success, driver_version = _run_isolated_gpu_worker(
        _gpu_driver_version_worker,
        (),
        driver_timeout_s,
        'NVIDIA driver version query',
    )

    if success and driver_version:
        logger.info(
            'NVIDIA driver version collected: version=%s duration_ms=%d',
            _log_value(driver_version), _duration_ms(started_at),
        )
        return driver_version

    logger.warning(
        'NVIDIA driver version unavailable; continuing without it duration_ms=%d',
        _duration_ms(started_at),
    )
    return None


def collect_gpus(config=None, device_count=_GPU_COUNT_UNSET):
    """Collect GPUs concurrently, one killable worker per device."""
    started_at = time.monotonic()
    logger = logging.getLogger('gpu')
    _, collection_timeout_s, _, _ = _get_gpu_timeouts(config)

    if device_count is _GPU_COUNT_UNSET:
        device_count = collect_gpu_device_count(config)

    if device_count is None:
        _log_collection_complete(
            'gpu', 'GPU collection', started_at,
            detected='unavailable', collected=0, failed='enumeration_unavailable',
        )
        return []

    if device_count <= 0:
        _log_collection_complete(
            'gpu', 'GPU collection', started_at,
            detected=0, collected=0, failed=0,
        )
        return []

    gpus = _collect_gpu_metrics_parallel(range(device_count), collection_timeout_s)
    failed_count = device_count - len(gpus)
    if failed_count:
        logger.warning(
            'Collected metrics from %d of %d detected GPUs: failed=%d',
            len(gpus), device_count, failed_count,
        )

    _log_collection_complete(
        'gpu', 'GPU collection', started_at,
        detected=device_count,
        collected=len(gpus),
        failed=failed_count,
    )
    return gpus


def _parse_nvidia_smi_process_table(output, default_gpu_index):
    """Parse the Processes section from one GPU-scoped nvidia-smi output."""
    processes = []
    in_processes = False

    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith('| Processes:'):
            in_processes = True
            continue
        if not in_processes:
            continue
        if stripped.startswith('+') or not stripped:
            if processes:
                break
            continue
        if '---' in stripped or ('GPU' in stripped and 'PID' in stripped):
            continue
        if 'ID' in stripped and 'Usage' in stripped and not stripped.startswith('|'):
            continue

        clean = stripped.replace('|', '').strip()
        if not clean:
            continue
        parts = clean.split()
        if len(parts) < 5:
            continue

        try:
            gpu_index = int(parts[0])
            pid = int(parts[3])
            process_type = parts[4]
            memory_text = parts[-1] if len(parts) >= 6 else 'N/A'
            process_name = ' '.join(parts[5:-1]) if len(parts) >= 6 else ''

            memory_mb = None
            if memory_text not in ('N/A', ''):
                numeric = memory_text.replace('MiB', '').replace('GiB', '').strip()
                try:
                    memory_mb = int(float(numeric))
                    if 'GiB' in memory_text:
                        memory_mb *= 1024
                except ValueError:
                    pass

            processes.append({
                'gpu_index': gpu_index if gpu_index >= 0 else default_gpu_index,
                'pid': pid,
                'type': process_type,
                'name': process_name,
                'gpu_mem_mb': memory_mb,
            })
        except (ValueError, IndexError):
            continue

    return processes


def _gpu_processes_worker(index, conn):
    """Query one GPU only; parent watchdog owns timeout and process cleanup.

    Do not pass subprocess.run(timeout=...) here. If nvidia-smi is blocked in
    a driver ioctl, Python's timeout cleanup can itself block while waiting
    for the child to exit. The parent instead kills this worker's complete
    process group after gpu_process_timeout_s.
    """
    _enter_worker_process_group()
    logging.disable(logging.CRITICAL)
    success = False
    result = None
    try:
        out = subprocess.run(
            ['nvidia-smi', '-i', str(index)],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise RuntimeError(
                f'nvidia-smi -i {index} exited with {out.returncode}: '
                f'{(out.stderr or "").strip()[:200]}'
            )
        result = _parse_nvidia_smi_process_table(out.stdout or '', index)
        success = True
    except BaseException as e:
        result = repr(e)
    finally:
        try:
            conn.send((success, result))
        except Exception:
            pass
        conn.close()


def _collect_gpu_processes_parallel(device_indices, timeout_s):
    """Collect process tables concurrently, with one shared hard deadline."""
    worker_logger = logging.getLogger('gpu_processes')
    ctx = _get_gpu_multiprocessing_context()
    workers = []
    results = {}
    force_cleanup_indices = set()

    try:
        for index in device_indices:
            parent_conn = None
            child_conn = None
            process = None
            try:
                parent_conn, child_conn = ctx.Pipe(duplex=False)
                process = ctx.Process(
                    target=_gpu_processes_worker,
                    args=(index, child_conn),
                    daemon=True,
                )
                process.start()
                child_conn.close()
                child_conn = None
                workers.append({
                    'index': index,
                    'process': process,
                    'parent_conn': parent_conn,
                    'started_at': time.monotonic(),
                })
                parent_conn = None
                process = None
            except Exception as e:
                worker_logger.warning(
                    'Could not start GPU process-query worker: gpu_index=%d error=%s',
                    index, e,
                )
                if parent_conn is not None:
                    parent_conn.close()
                if child_conn is not None:
                    child_conn.close()
                if process is not None:
                    _stop_worker(process, f'GPU {index} process query')

        deadline = time.monotonic() + timeout_s
        pending = {item['parent_conn']: item for item in workers}

        while pending:
            remaining = max(0.0, deadline - time.monotonic())
            ready_connections = wait_for_connections(list(pending), timeout=remaining)
            if not ready_connections:
                break

            for conn in ready_connections:
                item = pending.pop(conn)
                index = item['index']
                try:
                    success, result = conn.recv()
                except (EOFError, OSError) as e:
                    force_cleanup_indices.add(index)
                    worker_logger.warning(
                        'GPU process query worker exited without a result: gpu_index=%d error=%s',
                        index, e,
                    )
                    continue

                if success and isinstance(result, list):
                    results[index] = result
                    worker_logger.info(
                        'GPU process query completed: gpu_index=%d processes=%d duration_ms=%d',
                        index, len(result), _duration_ms(item['started_at']),
                    )
                else:
                    force_cleanup_indices.add(index)
                    worker_logger.warning(
                        'GPU process query failed: gpu_index=%d reason=%s', index, result
                    )

        for item in pending.values():
            force_cleanup_indices.add(item['index'])
            worker_logger.error(
                'GPU process query timed out: gpu_index=%d timeout_s=%.1f; '
                'terminating worker process group',
                item['index'], timeout_s,
            )

        return results

    finally:
        for item in workers:
            try:
                item['parent_conn'].close()
            except Exception:
                pass
            _stop_worker(
                item['process'], f"GPU {item['index']} process query",
                force=item['index'] in force_cleanup_indices,
            )


def collect_gpu_processes(device_count=_GPU_COUNT_UNSET, config=None):
    """Collect GPU process lists using one GPU-scoped nvidia-smi worker per card.

    A faulty GPU cannot hold up process queries for healthy GPUs or the main
    telemetry process. No system-wide `nvidia-smi` invocation is performed.
    """
    started_at = time.monotonic()
    logger = logging.getLogger('gpu_processes')
    _, _, process_timeout_s, _ = _get_gpu_timeouts(config)

    if device_count is _GPU_COUNT_UNSET:
        device_count = collect_gpu_device_count(config)

    if device_count is None:
        logger.warning('GPU process collection skipped: GPU enumeration unavailable')
        _log_collection_complete(
            'gpu_processes', 'GPU process collection', started_at,
            processes=0, gpus_with_processes=0, status='enumeration_unavailable',
        )
        return []

    if device_count <= 0:
        _log_collection_complete(
            'gpu_processes', 'GPU process collection', started_at,
            processes=0, gpus_with_processes=0,
        )
        return []

    per_gpu_results = _collect_gpu_processes_parallel(
        range(device_count), process_timeout_s,
    )
    processes = []
    for index in sorted(per_gpu_results):
        processes.extend(per_gpu_results[index])

    gpu_indices = {process['gpu_index'] for process in processes}
    _log_collection_complete(
        'gpu_processes', 'GPU process collection', started_at,
        processes=len(processes),
        gpus_with_processes=len(gpu_indices),
        queried_gpus=device_count,
        failed_gpus=device_count - len(per_gpu_results),
    )
    return processes


def collect_docker_inspect(containers, docker_prefix):
    """Enrich running containers with inspect data (manifest) and log tail.

    Only processes containers with status == 'running'.
    Adds 'manifest' and 'logs' keys to each container dict.
    """
    import json
    import os

    running = [c for c in containers if c.get('status') == 'running']
    if not running:
        return containers

    for container in running:
        cid = container['container_id']
        try:
            # docker inspect <id>
            result = subprocess.run(
                docker_prefix + ['inspect', cid],
                capture_output=True, text=True, timeout=5,
                encoding='utf-8', errors='replace'
            )
            if result.returncode != 0:
                logging.getLogger('docker').debug('inspect %s failed: %s', cid, result.stderr[:100])
                continue

            data = json.loads(result.stdout)[0]

            # Build manifest dict
            manifest = {}

            # ImageManifestDescriptor (primary request)
            imd = data.get('ImageManifestDescriptor', {})
            if imd:
                manifest['digest'] = imd.get('digest', '')
                manifest['size'] = imd.get('size', 0)
                manifest['media_type'] = imd.get('mediaType', '')
                manifest['platform'] = imd.get('platform', {})
                # Annotations: version, source, url, etc.
                annotations = imd.get('annotations', {})
                if annotations:
                    manifest['annotations'] = {
                        k: v for k, v in annotations.items()
                        if k.startswith(('org.opencontainers.image.', 'com.docker.'))
                    }

            # Config.Image (tag like "alpine:latest" or "nginx")
            config = data.get('Config', {})
            if config.get('Image'):
                manifest['image_tag'] = config['Image']
            if config.get('Labels'):
                manifest['labels'] = config['Labels']

            # State (health/uptime)
            state = data.get('State', {})
            if state:
                manifest['state'] = {
                    'started_at': state.get('StartedAt', ''),
                    'exit_code': state.get('ExitCode', 0),
                    'oom_killed': state.get('OOMKilled', False),
                    'error': state.get('Error', ''),
                }

            # Mounts (volumes)
            mounts = data.get('Mounts', [])
            if mounts:
                manifest['mounts'] = [
                    {'source': m.get('Source', ''), 'destination': m.get('Destination', ''),
                     'type': m.get('Type', ''), 'rw': m.get('RW', False)}
                    for m in mounts
                ]

            # Networks (IP addresses)
            nets = data.get('NetworkSettings', {}).get('Networks', {})
            if nets:
                manifest['networks'] = {
                    net_name: {
                        'ip': net_info.get('IPAddress', ''),
                        'gateway': net_info.get('Gateway', ''),
                        'mac': net_info.get('MacAddress', ''),
                    }
                    for net_name, net_info in nets.items()
                    if net_info.get('IPAddress')
                }

            container['manifest'] = manifest

            # --- ADDITIONAL MANIFEST FIELDS ---
            # Port Bindings
            host_config = data.get('HostConfig', {})
            if host_config.get('PortBindings'):
                manifest['port_bindings'] = host_config['PortBindings']

            # Resource Limits
            resource_limits = {}
            for key in ['CpuShares', 'Memory', 'MemorySwap', 'NanoCpus',
                        'CpuQuota', 'CpuPeriod', 'CpuPeriod', 'BlkioWeight']:
                if host_config.get(key) is not None:
                    resource_limits[key.lower()] = host_config[key]
            if resource_limits:
                manifest['resource_limits'] = resource_limits

            # Restart Policy
            restart_policy = host_config.get('RestartPolicy', {})
            if restart_policy:
                manifest['restart_policy'] = {
                    'name': restart_policy.get('Name'),
                    'max_retry': restart_policy.get('MaximumRetryCount')
                }

            # Resource Reservations
            reservations = {}
            for key in ['MemoryReservation', 'KernelMemory', 'CpuCount', 'CpuPercent']:
                if host_config.get(key) is not None:
                    reservations[key.lower()] = host_config[key]
            if reservations:
                manifest['resource_reservations'] = reservations

            # Restart Count (top-level)
            if data.get('RestartCount') is not None:
                manifest['restart_count'] = data['RestartCount']

            # Created Time
            if data.get('Created'):
                manifest['created'] = data['Created']

            # Exposed Ports
            config = data.get('Config', {})
            if config.get('ExposedPorts'):
                manifest['exposed_ports'] = list(config['ExposedPorts'].keys())

            # Working Directory
            if config.get('WorkingDir'):
                manifest['working_dir'] = config['WorkingDir']

            # Entrypoint / Cmd
            if config.get('Entrypoint'):
                manifest['entrypoint'] = config['Entrypoint']
            if config.get('Cmd'):
                manifest['cmd'] = config['Cmd']

            # User
            if config.get('User'):
                manifest['user'] = config['User']

            # Health Check
            if config.get('Healthcheck'):
                manifest['healthcheck'] = config['Healthcheck']

            # Security
            security = {}
            for key in ['CapAdd', 'CapDrop', 'SecurityOpt', 'Privileged', 'ReadonlyRootfs']:
                if host_config.get(key) is not None:
                    security[key.lower()] = host_config[key]
            if security:
                manifest['security'] = security

            # DNS
            dns = {}
            for key in ['Dns', 'DnsOptions', 'DnsSearch', 'ExtraHosts']:
                if host_config.get(key) is not None:
                    dns[key.lower()] = host_config[key]
            if dns:
                manifest['dns'] = dns

            # Environment Variables
            env_vars = data.get('Config', {}).get('Env', [])
            if env_vars:
                # Parse "KEY=VALUE" pairs into a dict
                parsed_env = {}
                for entry in env_vars:
                    if '=' in entry:
                        k, v = entry.split('=', 1)
                        parsed_env[k] = v
                if parsed_env:
                    manifest['env'] = parsed_env

            container['manifest'] = manifest

            # --- LOG COLLECTION ---
            log_config = data.get('HostConfig', {}).get('LogConfig', {})
            log_collected = False
            
            # Primary: read LogPath directly (fast, no subprocess)
            if log_config.get('Type') == 'json-file':
                log_path = data.get('LogPath', '')
                if log_path and os.path.exists(log_path):
                    try:
                        lines = []
                        with open(log_path, 'r') as f:
                            all_lines = f.readlines()
                            for line in all_lines[-100:]:
                                try:
                                    log_entry = json.loads(line.strip())
                                    msg = log_entry.get('log', '').rstrip('\n')
                                    if msg:
                                        lines.append(msg[:700])
                                except json.JSONDecodeError:
                                    lines.append(line.strip()[:700])
                        if lines:
                            container['logs'] = lines
                            log_collected = True
                        else:
                            logging.getLogger('docker').debug('Log file exists but empty: %s', log_path)
                    except (OSError, PermissionError) as e:
                        logging.getLogger('docker').warning('Cannot read log file %s: %s; falling back to docker logs', log_path, e)
            
            # Fallback: use docker logs (works for all log drivers, handles permissions)
            if not log_collected:
                try:
                    result = subprocess.run(
                        docker_prefix + ['logs', '--tail', '100', cid],
                        capture_output=True, text=True, timeout=10,
                        encoding='utf-8', errors='replace'
                    )
                    if result.returncode == 0 and result.stdout.strip():
                        lines = []
                        for line in result.stdout.strip().split('\n')[-100:]:
                            line = line.strip()
                            if line:
                                lines.append(line[:700])
                        if lines:
                            container['logs'] = lines
                            log_collected = True
                        else:
                            logging.getLogger('docker').debug('docker logs returned empty output for %s', cid)
                    else:
                        logging.getLogger('docker').warning('docker logs failed for %s: %s', cid, result.stderr.strip()[:200])
                except subprocess.TimeoutExpired:
                    logging.getLogger('docker').warning('docker logs timed out for %s', cid)
                except Exception as e:
                    logging.getLogger('docker').warning('docker logs fallback failed for %s: %s', cid, e)

        except subprocess.TimeoutExpired:
            logging.getLogger('docker').warning('inspect %s timed out', cid)
        except Exception as e:
            logging.getLogger('docker').debug('inspect %s error: %s', cid, e)

    return containers


def collect_docker():
    """Collect Docker container metrics using docker CLI via subprocess.

    Tries multiple approaches to access Docker:
    1. Direct 'docker' CLI (default on Windows with Docker Desktop)
    2. Returns empty list if it fails

    Uses subprocess calls instead of the Docker Python SDK because:
    1. The SDK requires direct access to the Docker socket/named pipe
    2. The CLI approach works reliably on both Windows and Linux
    3. No Python SDK dependency needed

    Note: Per-container CPU/memory usage is NOT collected because:
        - 'docker stats' requires elevated permissions and is unreliable
        - GPU compute metrics are covered by NVIDIA GPU collection
    For each container, collects: container_id, name, image, status, created, status_text.
    Running containers additionally get: manifest (inspect data) and logs (tail).
    """
    containers = []

    # On Windows, Docker Desktop manages permissions differently
    # The user running the agent should have Docker access by default
    # Try direct docker CLI access
    docker_prefix = ['docker']

    # Quick test if docker is accessible
    try:
        test = subprocess.run(
            docker_prefix + ['ps', '-a', '--format', '{{.ID}}'],
            capture_output=True, text=True, timeout=10,
            encoding='utf-8', errors='replace'
        )
    except (FileNotFoundError, OSError):
        logging.getLogger('docker').warning(
            'Docker collection failed: docker CLI not found. '
            'Ensure Docker Desktop is installed and docker is in PATH.'
        )
        return []
    if test.returncode != 0:
        logging.getLogger('docker').warning(
            'Docker collection failed: cannot access docker CLI. '
            'Ensure Docker Desktop is running and the user has permissions. '
            f'Error: {test.stderr.strip()[:200]}'
        )
        return []

    try:
        # Step 1: Get list of all containers (including stopped ones)
        # Format: ID|Names|Image|Status|CreatedAt
        result = subprocess.run(
            docker_prefix + ['ps', '-a', '--no-trunc',
             '--format', '{{.ID}}|{{.Names}}|{{.Image}}|{{.Status}}|{{.CreatedAt}}'],
            capture_output=True, text=True, timeout=15,
            encoding='utf-8', errors='replace'
        )
        if result.returncode != 0:
            logging.getLogger('docker').warning(
                'docker ps failed (exit %d): %s',
                result.returncode, result.stderr.strip()[:200]
            )
            return []

        lines = [l for l in result.stdout.strip().split('\n') if l]
        if not lines:
            return []

        for line in lines:
            parts = line.split('|', 4)
            if len(parts) < 5:
                continue
            cid, name, image, status_str, created_str = parts
            container_id = cid[:12]

            # Parse status
            status = 'running' if status_str.startswith('Up') else 'exited'
            if 'Restarting' in status_str:
                status = 'restarting'

            containers.append({
                'container_id': container_id,
                'name': name,
                'image': image,
                'status': status,
                'created': created_str.strip(),
                'status_text': status_str.strip(),
            })

        # Enrich running containers with inspect data and logs
        containers = collect_docker_inspect(containers, docker_prefix)

        return containers

    except subprocess.TimeoutExpired:
        logging.getLogger('docker').warning('Docker collection timed out')
        return []
    except FileNotFoundError:
        logging.getLogger('docker').warning('docker CLI not found')
        return []
    except Exception as e:
        logging.getLogger('docker').warning('Docker collection failed: %s', e)
        return []


def collect_top_processes(limit=20):
    """Collect top processes by CPU and memory usage using psutil.

    Two-pass approach: first pass establishes CPU baseline, second pass
    measures actual CPU%. Process objects are kept alive between passes
    for accurate measurement.

    Works on both Linux and Windows.
    """
    try:
        import psutil
        import time

        procs = []
        proc_objects = {}

        # Pass 1: collect info + establish CPU baseline
        for p in psutil.process_iter(['pid', 'name', 'memory_percent', 'username', 'cmdline']):
            info = p.info
            # Ensure all string fields are actually str, not bytes
            cmdline = info.get('cmdline')
            if cmdline:
                # psutil may return bytes elements; decode them
                cmdline_parts = []
                for part in cmdline:
                    if isinstance(part, bytes):
                        part = part.decode('utf-8', errors='replace')
                    cmdline_parts.append(part)
                info['cmdline'] = ' '.join(cmdline_parts)[:1000]
            else:
                info['cmdline'] = ''
            # Ensure name is str too
            name = info.get('name')
            if isinstance(name, bytes):
                info['name'] = name.decode('utf-8', errors='replace')
            # Ensure username is str
            username = info.get('username')
            if isinstance(username, bytes):
                info['username'] = username.decode('utf-8', errors='replace')
            info['mem_pct'] = info.get('memory_percent', 0.0)
            info['cpu_pct'] = 0.0
            info['status'] = ''
            try:
                proc_obj = psutil.Process(info['pid'])
                proc_obj.cpu_percent(interval=None)  # baseline
                proc_objects[info['pid']] = proc_obj
            except Exception:
                pass
            procs.append(info)

        # Wait for measurement interval
        time.sleep(0.5)

        # Pass 2: get actual CPU% using same Process objects
        for p in procs:
            proc_obj = proc_objects.get(p['pid'])
            if proc_obj:
                try:
                    p['cpu_pct'] = proc_obj.cpu_percent(interval=None)
                except Exception:
                    p['cpu_pct'] = 0.0
            else:
                p['cpu_pct'] = 0.0

        by_cpu = sorted(procs, key=lambda x: x['cpu_pct'], reverse=True)[:limit]
        by_mem = sorted(procs, key=lambda x: x['mem_pct'], reverse=True)[:limit]
        return {'by_cpu': by_cpu, 'by_mem': by_mem, 'total_count': len(procs)}
    except Exception as e:
        logging.getLogger('processes').warning('Process collection failed: %s', e)
        return None


def collect_software(nvidia_driver=None):
    """Collect software/OS info.

    The NVIDIA driver version is read through an isolated NVML worker and
    passed in, so this collector never starts another nvidia-smi process.
    """
    started_at = time.monotonic()
    result = {
        'hostname': platform.node(),
        'os_distro': platform.platform(),
        'kernel': platform.release(),
    }

    try:
        import psutil
        result['uptime_s'] = int(time.time() - psutil.boot_time())
    except Exception as e:
        logging.getLogger('software').debug('System uptime unavailable: %s', e)

    if nvidia_driver:
        result['nvidia_driver'] = nvidia_driver

    # Docker version is optional and must not affect core telemetry.
    try:
        out = subprocess.run(
            ['docker', 'version', '--format', '{{.Server.Version}}'],
            capture_output=True, text=True, timeout=5,
            encoding='utf-8', errors='replace',
        )
        if out.returncode == 0 and out.stdout.strip():
            result['docker_version'] = out.stdout.strip()
        else:
            logging.getLogger('software').debug(
                'Docker version query unavailable: exit_code=%d stderr=%s',
                out.returncode, (out.stderr or '').strip()[:200],
            )
    except Exception as e:
        logging.getLogger('software').debug('Docker version query failed: %s', e)

    _log_collection_complete(
        'software', 'Software collection', started_at,
        hostname=result.get('hostname'),
        kernel=result.get('kernel'),
        nvidia_driver=result.get('nvidia_driver'),
        docker_version=result.get('docker_version'),
        uptime_s=result.get('uptime_s'),
    )
    return result


def collect_errors():
    """Collect recent system errors from Windows Event Log or journalctl."""
    errors = []
    if platform.system() == 'Windows':
        # Use Windows Event Log via PowerShell
        try:
            ps_cmd = (
                "Get-WinEvent -FilterHashtable @{"
                "LogName='Application','System';"
                "Level=1,2,3;"
                "StartTime=(Get-Date).AddMinutes(-5)"
                "} -MaxEvents 20 -ErrorAction SilentlyContinue | "
                "ForEach-Object { $_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss') + ' ' + "
                "$_.ProviderName + ': ' + $_.Message }"
            )
            out = subprocess.run(
                ['powershell', '-Command', ps_cmd],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace'
            )
            if out.returncode == 0 and out.stdout and out.stdout.strip():
                seen = set()
                for line in out.stdout.strip().splitlines():
                    if line not in seen and len(line.strip()) > 0:
                        seen.add(line)
                        parts = line.split(None, 2)
                        errors.append({
                            'source': parts[1].rstrip(':') if len(parts) > 1 else 'windows',
                            'message': line[:200],
                            'timestamp': parts[0] if len(parts) > 0 else '',
                        })
        except Exception as e:
            logging.getLogger('errors').warning('Windows Event Log collection failed: %s', e)
    else:
        # Linux: use journalctl
        try:
            out = subprocess.run(
                ['journalctl', '-p', 'err..crit', '--since', '5 min ago', '--no-pager', '-o', 'short-iso'],
                capture_output=True, text=True, timeout=10
            )
            seen = set()
            for line in out.stdout.strip().splitlines()[:20]:
                if line not in seen:
                    seen.add(line)
                    errors.append({
                        'source': 'kernel',
                        'message': line[:200],
                        'timestamp': line[:23] if len(line) > 23 else '',
                    })
        except Exception as e:
            logging.getLogger('errors').warning('Error collection failed: %s', e)
    return errors


# == Payload & Transport =====================================================

def build_payload(config):
    """Collect all telemetry and assemble the unchanged ingest payload schema."""
    started_at = time.monotonic()
    now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    collection_logger = logging.getLogger('collection')
    collection_logger.info('Starting telemetry collection stages')

    # Discover GPUs once. The result is reused by per-GPU telemetry, process
    # collection and the power calculation, so no global nvidia-smi call and
    # no second NVML initialisation are needed.
    gpu_device_count = collect_gpu_device_count(config)
    gpus = collect_gpus(config, device_count=gpu_device_count)
    gpu_processes = collect_gpu_processes(
        device_count=gpu_device_count,
        config=config,
    )

    # Docker process state also contributes to has_active_job.
    docker_containers = collect_docker()
    has_active_job = bool(gpu_processes) or any(
        container.get('status') == 'running' for container in docker_containers
    )

    # Hardware and operating-system metrics.
    cpu = collect_cpu()
    memory = collect_memory()
    storage = collect_storage()
    network = collect_network()
    top_processes = collect_top_processes()

    motherboard = collect_motherboard()
    nvidia_driver = collect_nvidia_driver_version(config)
    software = collect_software(nvidia_driver=nvidia_driver)
    errors = collect_errors()
    power = collect_power(cpu, gpus)

    metrics = {
        'cpu': cpu,
        'memory': memory,
        'storage': storage,
        'network': network,
        'gpus': gpus,
        'gpu_processes': gpu_processes,
        'docker_containers': docker_containers,
        'top_processes': top_processes,
    }

    payload = {
        'rig_uuid': config['rig_uuid'],
        'rig_name': config.get('rig_name', ''),
        'schema_version': __schema_version__,
        'agent_version': __version__,
        'timestamp': now,
        'metrics': metrics,
        'motherboard': motherboard,
        'software': software,
        'errors': errors,
        'power': power,
        'has_active_job': has_active_job,
    }

    collection_logger.info(
        'Payload construction completed: cpu=%s memory=%s storage_partitions=%d '
        'network_interfaces=%d gpus=%d gpu_processes=%d docker_containers=%d '
        'top_processes=%s errors=%d has_active_job=%s duration_ms=%d',
        'ok' if cpu else 'unavailable',
        'ok' if memory else 'unavailable',
        len(storage),
        len(network),
        len(gpus),
        len(gpu_processes),
        len(docker_containers),
        top_processes.get('total_count', 'unavailable') if isinstance(top_processes, dict) else 'unavailable',
        len(errors),
        str(has_active_job).lower(),
        _duration_ms(started_at),
    )
    return payload


def send_payload(config, payload):
    """Send telemetry to the server with bounded HTTP timeouts and retries."""
    data = json.dumps(payload, default=str).encode('utf-8')
    headers = {
        'Content-Type': 'application/json',
        'X-API-Key': config['api_key'],
        'X-Rig-UUID': config['rig_uuid'],
        'User-Agent': f'rig-monitor-agent/{__version__}',
    }

    transport_logger = logging.getLogger('transport')
    max_retries = max(1, int(config.get('retry_attempts', 3)))
    timeout = (3.0, 10.0)
    endpoint = f"{config['server_endpoint'].rstrip('/')}/api/v1/ingest/"

    for attempt in range(max_retries):
        attempt_started_at = time.monotonic()
        transport_logger.info(
            'Telemetry upload started: attempt=%d/%d payload_size_bytes=%d',
            attempt + 1, max_retries, len(data),
        )
        try:
            resp = requests.post(
                endpoint,
                data=data,
                headers=headers,
                timeout=timeout,
            )
            response_data = resp.json() if resp.content else {}
            transport_logger.info(
                'Ingest response received: status_code=%d response_status=%s duration_ms=%d',
                resp.status_code,
                response_data.get('status', 'N/A') if isinstance(response_data, dict) else 'non_json',
                _duration_ms(attempt_started_at),
            )
            return resp.status_code, response_data
        except requests.exceptions.RequestException as e:
            transport_logger.warning(
                'Telemetry upload attempt failed: attempt=%d/%d error=%s duration_ms=%d',
                attempt + 1, max_retries, e, _duration_ms(attempt_started_at),
            )
            if attempt < max_retries - 1:
                delay = (2 ** attempt) + random.uniform(0, 0.4)
                transport_logger.info(
                    'Telemetry upload retry scheduled: next_attempt=%d delay_seconds=%.2f',
                    attempt + 2, delay,
                )
                time.sleep(delay)

    transport_logger.error('Telemetry upload failed: all_attempts=%d', max_retries)
    return None, {}


# ── Main ────────────────────────────────────────────────────────────────────


# == Acquisition Lock ========================================================

class AcquisitionLock:
    """Cross-platform file lock to prevent overlapping agent runs."""

    def __init__(self):
        self._lock_file = None
        self._locked = False

    def acquire(self):
        """Try to acquire the lock. Returns True if successful."""
        lock_dir = Path(__file__).resolve().parent / 'logs'
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = lock_dir / '.agent.lock'

        try:
            if platform.system() == 'Windows':
                import msvcrt
                self._lock_file = open(lock_path, 'w')
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                self._locked = True
                return True
            else:
                import fcntl
                self._lock_file = open(lock_path, 'w')
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._locked = True
                return True
        except (IOError, OSError):
            if self._lock_file:
                self._lock_file.close()
                self._lock_file = None
            return False

    def release(self):
        """Release the lock."""
        if self._lock_file and self._locked:
            try:
                if platform.system() == 'Windows':
                    import msvcrt
                    self._lock_file.seek(0)
                    msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            finally:
                self._lock_file.close()
                self._lock_file = None
                self._locked = False


# == Windows Task Scheduler Setup Helper =====================================

def print_task_scheduler_instructions():
    """Print instructions for setting up Windows Task Scheduler."""
    script_path = Path(__file__).resolve()
    python_path = sys.executable

    pythonw_path = python_path.replace('python.exe', 'pythonw.exe')
    if not Path(pythonw_path).exists():
        pythonw_path = python_path.replace('python3.exe', 'pythonw.exe')
    if not Path(pythonw_path).exists():
        pythonw_path = python_path

    print()
    print("=" * 60)
    print("  Windows Task Scheduler Setup")
    print("=" * 60)
    print()
    print("The agent should run every 60 seconds.")
    print("Windows Task Scheduler minimum interval is 1 minute.")
    print("The built-in --install-task flag uses 1-minute intervals.")
    print("NOTE: Uses pythonw.exe to run without a visible terminal window.")
    print()
    print("Option 1 - Automatic (run as Administrator):")
    print(f'  python "{script_path}" --install-task')
    print()
    print("Option 2 - Using schtasks command (run as Administrator):")
    print(f'  schtasks /create /tn "GPURigMonitorAgent" '
          f'/tr "\\{pythonw_path}\\" \\"{script_path}\\"" '
          f'/sc minute /mo 1 /f')
    print()
    print("Option 3 - Using Task Scheduler GUI:")
    print("  1. Open Task Scheduler (taskschd.msc)")
    print("  2. Click 'Create Basic Task'")
    print("  3. Name: GPURigMonitorAgent")
    print("  4. Trigger: When the computer starts")
    print("  5. Action: Start a program")
    print(f"  6. Program: {pythonw_path}")
    print('  7. Arguments: "{script_path}"')
    print("  8. Check 'Run whether user is logged on or not'")
    print("  9. Check 'Run with highest privileges' (for SMART/GPU access)")
    print()
    print("To verify: schtasks /query /tn GPURigMonitorAgent")
    print("To remove: schtasks /delete /tn GPURigMonitorAgent /f")
    print()
    print("=" * 60)


def create_windows_task():
    """Attempt to create a Windows Task Scheduler entry automatically."""
    if platform.system() != 'Windows':
        print("This function is only available on Windows.")
        return

    script_path = Path(__file__).resolve()
    python_path = sys.executable

    pythonw_path = python_path.replace('python.exe', 'pythonw.exe')
    if not Path(pythonw_path).exists():
        pythonw_path = python_path.replace('python3.exe', 'pythonw.exe')
    if not Path(pythonw_path).exists():
        pythonw_path = python_path

    task_name = "GPURigMonitorAgent"
    arguments = f'"{pythonw_path}" "{script_path}"'

    cmd = [
        'schtasks', '/create',
        '/tn', task_name,
        '/tr', arguments,
        '/sc', 'minute',
        '/mo', '1',
        '/ru', 'SYSTEM',
        '/f',
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            print(f"Task '{task_name}' created successfully.")
            print("The agent will run every 1 minute (hidden window).")
            print(f"To verify: schtasks /query /tn {task_name}")
            print(f"To remove: schtasks /delete /tn {task_name} /f")
        else:
            print(f"Failed to create task: {result.stderr}")
            print("Try running as Administrator, or set up manually:")
            print_task_scheduler_instructions()
    except Exception as e:
        print(f"Error creating task: {e}")
        print_task_scheduler_instructions()


def remove_windows_task():
    """Remove the Windows Task Scheduler entry."""
    if platform.system() != 'Windows':
        print("This function is only available on Windows.")
        return

    task_name = "GPURigMonitorAgent"
    try:
        result = subprocess.run(
            ['schtasks', '/delete', '/tn', task_name, '/f'],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0:
            print(f"Task '{task_name}' removed successfully.")
        else:
            print(f"Failed to remove task: {result.stderr}")
    except Exception as e:
        print(f"Error removing task: {e}")


def _detect_server():
    """Try to auto-detect the server on common local/test IP ranges."""
    import socket

    print()
    print("=" * 60)
    print("  Server Auto-Detection")
    print("=" * 60)
    print()

    hostname = socket.gethostname()
    try:
        local_ip = socket.gethostbyname(hostname)
        print(f"  This machine: {hostname} ({local_ip})")
    except Exception:
        print(f"  This machine: {hostname}")

    candidates = [
        ("192.168.253.1", "VMware NAT (VMnet8) gateway"),
        ("192.168.40.1", "VMware Host-Only (VMnet1) gateway"),
        ("192.168.8.1", "Common gateway (192.168.8.x)"),
        ("192.168.0.1", "Common gateway (192.168.0.x)"),
        ("192.168.1.1", "Common gateway (192.168.1.x)"),
        ("127.0.0.1", "Localhost (same machine)"),
    ]

    try:
        local_parts = local_ip.rsplit('.', 1)
        if len(local_parts) == 2:
            subnet_gw = f"{local_parts[0]}.1"
            candidates.insert(0, (subnet_gw, f"Detected gateway (subnet {local_parts[0]}.x)"))
    except Exception:
        pass

    print("  Probing candidates...")
    found = []
    for ip, label in candidates:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2)
            result = sock.connect_ex((ip, 80))
            sock.close()
            if result == 0:
                print(f"  {ip:20s} - {label} (port 80 open)")
                found.append(ip)
            else:
                print(f"  {ip:20s} - {label} (no response)")
        except Exception:
            print(f"  {ip:20s} - {label} (error)")

    if found:
        best = found[0]
        print()
        print(f"  Recommended server_endpoint: http://{best}")
        print(f"  Or try: https://{best}")
        if best == "192.168.253.1":
            print()
            print("  NOTE: This is the VMware NAT gateway. The VM itself may use")
            print("  a different IP like 192.168.253.xxx. Try probing higher IPs:")
            for i in range(128, 140):
                probe = f"192.168.253.{i}"
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(0.5)
                    r = s.connect_ex((probe, 80))
                    s.close()
                    if r == 0:
                        print(f"  {probe} responds on port 80 - try: http://{probe}")
                except Exception:
                    pass
    else:
        print()
        print("  No server found on common addresses.")
        print("  Check that the server is running and the IP is correct.")

    print()
    print("=" * 60)


# == Main ====================================================================

def bootstrap_check_update(config):
    """
    Bootstrap migration: if check_update.py still contains GitHub URL,
    fetch the new version from server and replace it.
    This runs once on old agents to migrate them to server-based updates.
    """
    check_update_path = Path(__file__).resolve().parent / 'check_update.py'
    if not check_update_path.exists():
        return
    
    try:
        content = check_update_path.read_text(encoding='utf-8')
        # Detect old check_update.py by checking for GitHub URL
        if 'raw.githubusercontent.com' in content and 'GPU-Rig-Monitoring-Platform' in content:
            # Old version detected - fetch new one from server
            server_endpoint = config.get('server_endpoint', '').rstrip('/')
            if server_endpoint:
                new_url = f"{server_endpoint}/agent_windows/check_update.py"
                import urllib.request
                with urllib.request.urlopen(new_url, timeout=30) as resp:
                    new_content = resp.read().decode('utf-8')
                
                # Validate syntax
                import subprocess
                import tempfile
                with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False, dir=str(check_update_path.parent)) as tmp:
                    tmp.write(new_content)
                    tmp_path = Path(tmp.name)
                try:
                    result = subprocess.run(
                        [sys.executable, '-m', 'py_compile', str(tmp_path)],
                        capture_output=True, text=True, timeout=10
                    )
                    if result.returncode == 0:
                        # Atomic replace (Windows)
                        import os
                        os.replace(str(tmp_path), str(check_update_path))
                        logger.info('Bootstrapped new check_update.py from server')
                    else:
                        logger.warning('Downloaded check_update.py has invalid syntax')
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink()
    except Exception as e:
        logger.debug('Bootstrap check_update.py failed (non-fatal): %s', e)


def main():
    # Handle command-line arguments for task management and diagnostics
    if '--install-task' in sys.argv:
        create_windows_task()
        return
    if '--remove-task' in sys.argv:
        remove_windows_task()
        return
    if '--help-task' in sys.argv:
        print_task_scheduler_instructions()
        return
    if '--detect-server' in sys.argv:
        _detect_server()
        return

    # Load config first (needed for bootstrap and logging)
    config = load_config()
    
    # Setup logging early so bootstrap can log
    setup_logging(debug=config.get('debug_mode', False))
    # Module-level logger is now configured
    
    # Bootstrap check_update.py migration (runs before jitter/collection)
    bootstrap_check_update(config)
    
    # Random jitter to spread load across the reporting interval
    jitter_s = random.uniform(0, 25)
    time.sleep(jitter_s)

    # Acquire lock to prevent overlapping runs
    lock = AcquisitionLock()
    if not lock.acquire():
        logger.warning('Another instance is already running. Exiting.')
        sys.exit(0)

    cycle_started_at = time.monotonic()
    gpu_timeouts = _get_gpu_timeouts(config)
    logger.info(
        'GPU timeouts configured: count_s=%.1f driver_s=%.1f '
        'collection_s=%.1f processes_s=%.1f',
        gpu_timeouts[0], gpu_timeouts[1], gpu_timeouts[2], gpu_timeouts[3],
    )

    try:
        logger.info('Starting collection for rig %s', config['rig_uuid'])
        collection_started_at = time.monotonic()
        payload = build_payload(config)
        collection_ms = _duration_ms(collection_started_at)
        logger.info(
            'Collection cycle finished: duration_ms=%d collection_ms=%d',
            _duration_ms(cycle_started_at), collection_ms,
        )

        payload_saved = log_payload(payload)
        status_code, response = send_payload(config, payload)
        if status_code in (200, 202):
            logger.info(
                'Payload accepted: status_code=%d response_status=%s '
                'total_duration_ms=%d',
                status_code, response.get('status', 'unknown'),
                _duration_ms(cycle_started_at),
            )
        else:
            logger.error(
                'Payload rejected: status_code=%s response=%s payload_saved=%s '
                'total_duration_ms=%d',
                status_code, response, payload_saved,
                _duration_ms(cycle_started_at),
            )
            sys.exit(1)
    except Exception as e:
        logger.exception('Unexpected error: %s', e)
        sys.exit(1)
    finally:
        lock.release()


if __name__ == '__main__':
    # Required on Windows so a spawned worker re-import does not restart main().
    mp.freeze_support()
    main()
