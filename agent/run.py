#!/usr/bin/env python3
"""
GPU Rig Monitoring Agent

Collects hardware/software metrics and sends them to the monitoring server.
Designed to run via cron every 60 seconds.

Usage:
    python3 run.py

Config file: /etc/monitoring-agent/config.yaml

Versioning:
    - __version__ (MAJOR.MINOR.PATCH): incremented for agent-side changes
      (collectors, payload format, bug fixes).
    - __schema_version__ (MAJOR.MINOR): incremented when payload structure
      changes in a way that affects server serialization/storage.

    After making changes to agent code, you MUST increment __version__ and/or
    __schema_version__ according to the depth of changes:
    - PATCH: bug fixes, minor collector tweaks (e.g. 1.4.0 → 1.4.1)
    - MINOR: new collectors, new payload fields (e.g. 1.4.0 → 1.5.0)
    - MAJOR: breaking changes to payload structure (e.g. 1.4 → 2.0)

    See docs/GPU_Rig_Monitoring_Architecture.md §3.1a for full versioning rules.
"""

import os
import sys
import json
import re
import signal
import time
import random
import logging
import logging.handlers
import math
import multiprocessing as mp
from multiprocessing.connection import wait as wait_for_connections
import platform
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml
import requests

__version__ = '1.18.1'
__schema_version__ = '1.23'

_GPU_COUNT_UNSET = object()

# Module-level logger (configured by setup_logging)
logger = logging.getLogger(__name__)

# ── Config ──────────────────────────────────────────────────────────────────

DEFAULT_CONFIG_PATH = '/etc/monitoring-agent/config.yaml'

def load_config(path=DEFAULT_CONFIG_PATH):
    """Load and validate configuration."""
    with open(path, 'r') as f:
        config = yaml.safe_load(f) or {}

    required = ['api_key', 'server_endpoint']
    for field in required:
        if not config.get(field):
            print(f"ERROR: Missing required config field: {field}", file=sys.stderr)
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


# ── Logging ─────────────────────────────────────────────────────────────────

def setup_logging(debug=False):
    log_dir = Path('/opt/monitoring-agent/var/log')
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        # Fallback to /tmp if /var/log is not writable (e.g., during testing)
        log_dir = Path('/tmp/monitoring-agent')
        log_dir.mkdir(parents=True, exist_ok=True)

    level = logging.DEBUG if debug else logging.INFO
    fmt = '{"ts":"%(asctime)s","level":"%(levelname)s","module":"%(name)s","msg":"%(message)s"}'

    try:
        handler = logging.handlers.RotatingFileHandler(
            log_dir / 'agent.log', maxBytes=10*1024*1024, backupCount=3
        )
        handler.setFormatter(logging.Formatter(fmt))
    except PermissionError:
        # If we can't write to the log file, just use console
        handler = logging.StreamHandler()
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
    log_dir = Path('/opt/monitoring-agent/var/log')
    payload_path = log_dir / 'payload.json'
    started_at = time.monotonic()

    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, indent=2, default=str) + '\n'
        payload_path.write_text(serialized, encoding='utf-8')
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


# ── Metric Collectors (all-in-one, no duplication) ─────────────────────────

def collect_cpu():
    """Collect all CPU metrics: static info + time-series data."""
    started_at = time.monotonic()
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
        load_avg = os.getloadavg()

        # NEW: Per-core frequency (Linux/FreeBSD only; returns list with single element on other platforms)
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

        # NEW: Per-core temperature (from sensors_temperatures)
        # Strategy: find coretemp/k10temp/zenpower sensors, extract Core 0, Core 1, etc. temps
        cpu_temp_per_core = []
        try:
            temps = psutil.sensors_temperatures()
            # Priority order for CPU temperature sensors
            cpu_sensor_names = ('coretemp', 'k10temp', 'zenpower')
            core_temps = {}
            for name in cpu_sensor_names:
                if name in temps:
                    for entry in temps[name]:
                        # Match "Core 0", "Core 1", etc. labels (Intel)
                        if entry.label and entry.label.startswith('Core '):
                            try:
                                core_idx = int(entry.label.split()[1])
                                if entry.current is not None:
                                    core_temps[core_idx] = entry.current
                            except (ValueError, IndexError):
                                pass
                        # Also match AMD Ryzen labels: Tctl, Tdie, Tccd1, etc.
                        if entry.label and entry.current is not None:
                            label_lower = entry.label.lower()
                            if label_lower in ('tctl', 'tdie'):
                                # Package temperature - store for fallback
                                package_temp = entry.current
                            elif label_lower.startswith('tccd'):
                                # CCD temperature - could map to cores in that CCD
                                pass
                    if core_temps:
                        break  # Found core temps in preferred sensor
            # If still no core_temps, try zenpower for per-core temps
            if not core_temps and 'zenpower' in temps:
                for entry in temps['zenpower']:
                    if entry.label and entry.current is not None:
                        label_lower = entry.label.lower()
                        if label_lower.startswith('core') and entry.current is not None:
                            try:
                                core_idx = int(''.join(filter(str.isdigit, entry.label)))
                                core_temps[core_idx] = entry.current
                            except (ValueError, IndexError):
                                pass
            # If still no core_temps, use package temperature for all cores as fallback
            if not core_temps:
                # Find package temperature (Tctl, Tdie, or first available)
                package_temp = None
                for name in cpu_sensor_names:
                    if name in temps:
                        for entry in temps[name]:
                            if entry.current is not None:
                                label_lower = entry.label.lower() if entry.label else ''
                                if label_lower in ('tctl', 'tdie', 'package', 'cpu'):
                                    package_temp = entry.current
                                    break
                        if package_temp is not None:
                            break
                if package_temp is not None:
                    # Assign package temp to all cores as fallback
                    for i in range(cpu_count_log):
                        core_temps[i] = package_temp

            # Build ordered list matching logical core indices
            # If we have fewer core temps than logical cores, fill with None
            for i in range(cpu_count_log):
                cpu_temp_per_core.append(core_temps.get(i))
        except Exception as e:
            logging.getLogger('cpu').warning('Per-core temperature collection failed: %s', e)
            pass

        # Existing aggregate frequency (for backward compat + non-Linux)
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
                cpu_sensor_names = ('coretemp', 'k10temp')
                best_temp = None
                for name in cpu_sensor_names:
                    if name in temps:
                        for entry in temps[name]:
                            if entry.current is not None:
                                if best_temp is None or entry.current > best_temp:
                                    best_temp = entry.current
                if best_temp is None:
                    for name, entries in temps.items():
                        for entry in entries:
                            if entry.current is not None and 'Core' in entry.label:
                                if best_temp is None or entry.current > best_temp:
                                    best_temp = entry.current
                if best_temp is None:
                    for name, entries in temps.items():
                        if entries and entries[0].current is not None:
                            best_temp = entries[0].current
                            break
                temp_c = best_temp
        except Exception:
            pass

        model = 'Unknown'
        try:
            import cpuinfo
            info = cpuinfo.get_cpu_info()
            model = info.get('brand_raw', 'Unknown')
        except Exception:
            pass

        result = {
            'model': model,
            'physical_cores': cpu_count_phys,
            'logical_cores': cpu_count_log,
            'load_avg': list(load_avg),
            'utilization_pct': cpu_percent,                    # ← Derived aggregate (backward compatible)
            'utilization_per_core_pct': cpu_per_core,           # ← NEW: list of floats per logical core
            'temp_c': temp_c,                                   # ← Existing aggregate temp (backward compatible)
            'temp_per_core_c': cpu_temp_per_core,               # ← NEW: list of temps per logical core
            'freq': cpu_freq,                                   # ← Existing aggregate freq (backward compatible)
            'freq_per_core': cpu_freq_per_core,                 # ← NEW: list of ints (current MHz) per logical core
        }
        _log_collection_complete(
            'cpu', 'CPU collection', started_at,
            model=model,
            physical_cores=cpu_count_phys,
            logical_cores=cpu_count_log,
            utilization_pct=round(cpu_percent, 1),
            temperature_c=round(temp_c, 1) if temp_c is not None else None,
        )
        return result
    except Exception as e:
        logging.getLogger('cpu').warning('CPU collection failed: %s duration_ms=%d', e, _duration_ms(started_at))
        return {}


def read_cpu_power_w():
    """Read CPU power consumption via RAPL (Intel/AMD energy counters).

    Returns power in watts, or None if RAPL is not available.

    RAPL (Running Average Power Limit) provides hardware energy counters
    built into modern Intel (Sandy Bridge+) and AMD (Zen 2+) CPUs.
    Exposed via Linux sysfs at /sys/class/powercap/intel-rapl/
    """
    try:
        rapl_base = Path('/sys/class/powercap')
        if not rapl_base.exists():
            return None

        # Find RAPL zone (intel-rapl:0 or amd-rapl:0)
        rapl_zone = None
        for entry in sorted(rapl_base.iterdir()):
            if entry.name.startswith('intel-rapl:') or entry.name.startswith('amd-rapl:'):
                # Verify it's a package-level zone (not subzone)
                name_file = entry / 'name'
                if name_file.exists():
                    zone_name = name_file.read_text().strip()
                    if zone_name in ('package-0', 'psys', 'pkg'):
                        rapl_zone = entry
                        break
                # Fallback: use first intel-rapl:0 or amd-rapl:0
                if entry.name in ('intel-rapl:0', 'amd-rapl:0'):
                    rapl_zone = entry
                    break

        if rapl_zone is None:
            return None

        energy_path = rapl_zone / 'energy_uj'
        max_energy_path = rapl_zone / 'max_energy_range_uj'

        if not energy_path.exists():
            return None

        # Read energy at two time points (100ms sample window)
        energy_start = int(energy_path.read_text())
        time.sleep(0.1)
        energy_end = int(energy_path.read_text())

        # Handle counter wraparound
        if max_energy_path.exists():
            max_energy = int(max_energy_path.read_text())
            if energy_end < energy_start:
                energy_end += max_energy

        # Convert to watts: energy (J) / time (s) = power (W)
        energy_joules = (energy_end - energy_start) / 1_000_000
        power_watts = energy_joules / 0.1  # 0.1 second sample window

        # Sanity check: reject obviously wrong values
        if power_watts < 0 or power_watts > 1000:
            return None

        return round(power_watts, 1)

    except (OSError, PermissionError, ValueError) as e:
        logging.getLogger('power').debug('RAPL read failed: %s', e)
        return None
    except Exception as e:
        logging.getLogger('power').warning('RAPL read error: %s', e)
        return None


def estimate_cpu_power_w(cpu_utilization, cpu_cores):
    """Estimate CPU power from utilization when RAPL is unavailable.

    Uses: cpu_power = 10 + TDP × (0.1 + 0.9 × util)
    - TDP = 8W per core + 25W base (calibrated against 16 real CPUs)
    - 10W constant base (VRM losses, chipset, platform overhead)
    - TDP × 0.1 = proportional idle power (leakage, uncore — scales with core count)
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
    started_at = time.monotonic()
    try:
        import psutil
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        result = {
            'total_bytes': vm.total,
            'used_bytes': vm.used,
            'free_bytes': vm.available,
            'cached_bytes': getattr(vm, 'cached', None),
            'swap_used_bytes': swap.used,
            'swap_total_bytes': swap.total,
        }
        mb = 1024 * 1024
        _log_collection_complete(
            'memory', 'Memory collection', started_at,
            total_mb=round(vm.total / mb),
            used_mb=round(vm.used / mb),
            available_mb=round(vm.available / mb),
            swap_used_mb=round(swap.used / mb),
        )
        return result
    except Exception as e:
        logging.getLogger('memory').warning('Memory collection failed: %s duration_ms=%d', e, _duration_ms(started_at))
        return {}


def collect_motherboard():
    """Collect motherboard manufacturer, model and BIOS version."""
    started_at = time.monotonic()
    result = {}

    for field, path in (
        ('manufacturer', '/sys/class/dmi/id/board_vendor'),
        ('model', '/sys/class/dmi/id/board_name'),
        ('bios_version', '/sys/class/dmi/id/bios_version'),
    ):
        try:
            value = Path(path).read_text(encoding='utf-8').strip()
            result[field] = value or 'unknown'
        except Exception as e:
            result[field] = 'unknown'
            logging.getLogger('motherboard').debug(
                'Motherboard field unavailable: field=%s error=%s', field, e
            )

    missing = [key for key, value in result.items() if value == 'unknown']
    if missing:
        logging.getLogger('motherboard').warning(
            'Motherboard information partially available: missing_fields=%s',
            ','.join(missing),
        )

    _log_collection_complete(
        'motherboard', 'Motherboard collection', started_at,
        manufacturer=result.get('manufacturer'),
        model=result.get('model'),
        bios_version=result.get('bios_version'),
    )
    return result



def _get_disk_io_counters():
    """Get per-physical-disk I/O counters from psutil.

    Returns a dict keyed by disk name (e.g. 'sda', 'nvme0n1') with:
      read_bytes, write_bytes, read_iops, write_iops, busy_time_ms
    Filters out partitions (e.g. sda1, sda2) and virtual devices (loop, sr, dm).
    """
    try:
        import psutil
        io = psutil.disk_io_counters(perdisk=True)
        if not io:
            return {}
    except Exception:
        return {}

    # Identify whole-disk devices (not partitions)
    # Whole disks: sda, nvme0n1, vda, hda (no trailing digits, or nvme pattern)
    # Partitions: sda1, sda2, nvme0n1p1 (have trailing digits after base name)
    import re
    whole_disks = {}
    for name, counters in io.items():
        # Skip loop devices, sr (CD-ROM), dm (device mapper virtual)
        if name.startswith('loop') or name.startswith('sr') or name.startswith('dm-'):
            continue
        # Skip partitions: names ending in digits that aren't pure NVMe
        # NVMe whole disk: nvme0n1 (ends in digit but has 'p' before it for partitions)
        # SATA whole disk: sda, vda, hda (no digits at all)
        # Partition: sda1, nvme0n1p1
        if re.match(r'^[a-z]+\d+$', name) and not name.startswith('nvme'):
            # Ends in digits, not NVMe → partition (sda1, vda2, etc.)
            continue
        if re.match(r'^nvme\dn\d+p\d+$', name):
            # NVMe partition: nvme0n1p1
            continue
        whole_disks[name] = {
            'read_bytes': counters.read_bytes,
            'write_bytes': counters.write_bytes,
            'read_iops': counters.read_count,
            'write_iops': counters.write_count,
            'busy_time_ms': getattr(counters, 'busy_time', None),
        }
    return whole_disks


def _disk_to_whole_disk(device_name):
    """Map a partition device to its parent whole-disk device.

    Examples:
        /dev/sda1 -> sda
        /dev/sda  -> sda
        /dev/nvme0n1p1 -> nvme0n1
        /dev/nvme0n1 -> nvme0n1
    """
    import re
    # Strip /dev/ prefix
    name = device_name.split('/')[-1]
    # NVMe: nvme0n1p1 -> nvme0n1, nvme0n1 -> nvme0n1
    nvme_match = re.match(r'^(nvme\d+n\d+)', name)
    if nvme_match:
        return nvme_match.group(1)
    # SATA/SCSI: sda1 -> sda, vda2 -> vda, sda -> sda
    sat_match = re.match(r'^([a-z]+)', name)
    if sat_match:
        return sat_match.group(1)
    return name


def _read_sysfs(path):
    """Read a sysfs attribute as a stripped string, or None on any failure."""
    try:
        text = Path(path).read_text().strip()
        return text or None
    except Exception:
        return None


def _get_disk_hardware_info(whole_disk):
    """Collect static disk hardware identifiers from sysfs.

    No new dependencies and no sudo required — plain read-only sysfs access.
    Handles both SCSI/ATA whole disks (/sys/block/sda/device/...) and
    NVMe whole disks (/sys/block/nvme0n1/device -> nvme controller attrs).

    Returns a dict with model, vendor, serial, wwn — each None when the
    attribute is absent (e.g. virtual devices, some NVMe drives omit wwn).
    """
    info = {'model': None, 'vendor': None, 'serial': None, 'wwn': None}
    if not whole_disk:
        return info
    base = f'/sys/block/{whole_disk}/device'
    for field, attr in (('model', 'model'), ('vendor', 'vendor'),
                        ('serial', 'serial'), ('wwn', 'wwn')):
        val = _read_sysfs(f'{base}/{attr}')
        if val:
            info[field] = val
    return info


def collect_storage():
    """Collect all storage metrics per disk: capacity, usage, temp, smart,
    hardware identifiers (model, vendor, serial, wwn from sysfs),
    plus disk I/O counters (throughput, IOPS, utilization).

    I/O counters are per-physical-disk (whole disk, not partition).
    All partitions on the same physical disk share the same I/O counters.
    Counters are cumulative; deltas are computed server-side during ingest.
    """
    started_at = time.monotonic()
    try:
        import psutil
        disks = []
        # Get per-physical-disk I/O counters once, reuse for all partitions
        disk_io = _get_disk_io_counters()
        for part in psutil.disk_partitions():
            if part.fstype in ('squashfs', 'tmpfs', 'devtmpfs'):
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
                whole_disk = _disk_to_whole_disk(part.device)
                io = disk_io.get(whole_disk, {})
                hw = _get_disk_hardware_info(whole_disk)
                disk = {
                    'device': part.device,
                    'mountpoint': part.mountpoint,
                    'fstype': part.fstype,
                    'capacity_bytes': usage.total,
                    'usage_pct': round(usage.percent, 1),
                    'temp_c': None,
                    'smart_health': '',
                    # Static hardware identifiers from sysfs (per physical disk)
                    'model': hw['model'],
                    'vendor': hw['vendor'],
                    'serial': hw['serial'],
                    'wwn': hw['wwn'],
                    # Disk I/O counters (cumulative, per-physical-disk)
                    'read_bytes': io.get('read_bytes'),
                    'write_bytes': io.get('write_bytes'),
                    'read_iops': io.get('read_iops'),
                    'write_iops': io.get('write_iops'),
                    'busy_time_ms': io.get('busy_time_ms'),
                }
                # Try SMART for temperature
                try:
                    out = subprocess.run(
                        ['sudo', 'smartctl', '-a', part.device],
                        capture_output=True, text=True, timeout=5
                    )
                    for line in out.stdout.splitlines():
                        line_lower = line.lower()
                        if 'temperature' in line_lower:
                            # Parse temperature value from various formats:
                            # SATA: "Temperature_Celsius     0x0022   40   60   40  Old_age   Always       -       40 (Min/Max 32/62)"
                            # NVME: "Temperature:                        45 Celsius"
                            parts_w = line.split()
                            for i, w in enumerate(parts_w):
                                # Match numbers like "45", "45.0", but skip hex like "0x0022"
                                clean = w.replace('.', '').replace('-', '')
                                if clean.isdigit() and i > 0:
                                    val = float(w)
                                    # Skip unrealistic values (>150°C is likely a raw SMART value, not temp)
                                    if 0 < val <= 120:
                                        disk['temp_c'] = val
                                        break
                            if disk['temp_c'] is not None:
                                break
                except Exception:
                    pass
                # Fallback: try nvme CLI for NVMe drives
                if disk['temp_c'] is None and 'nvme' in part.device:
                    try:
                        out = subprocess.run(
                            ['sudo', 'nvme', 'smart-log', part.device],
                            capture_output=True, text=True, timeout=5
                        )
                        for line in out.stdout.splitlines():
                            if 'temperature' in line.lower():
                                # Format: "temperature : 45 Celsius" or "temperature : 318 Kelvin"
                                parts_w = line.split(':')
                                if len(parts_w) >= 2:
                                    val_str = parts_w[1].split()[0]
                                    try:
                                        val = float(val_str)
                                        # Convert Kelvin to Celsius if needed
                                        if 'kelvin' in line.lower():
                                            val = val - 273.15
                                        if 0 < val <= 120:
                                            disk['temp_c'] = round(val, 1)
                                            break
                                    except ValueError:
                                        pass
                    except Exception:
                        pass
                disks.append(disk)
            except PermissionError as e:
                logging.getLogger('storage').debug(
                    'Storage partition skipped due to permission error: device=%s mountpoint=%s error=%s',
                    part.device, part.mountpoint, e,
                )
                continue

        # A mounted partition is a payload row, but hardware logging is grouped
        # by its parent physical device to avoid duplicate disk-success messages.
        physical_disks = {}
        for disk in disks:
            whole_disk = _disk_to_whole_disk(disk.get('device', ''))
            summary = physical_disks.setdefault(whole_disk, {
                'model': disk.get('model'),
                'vendor': disk.get('vendor'),
                'temp_c': disk.get('temp_c'),
                'partitions': 0,
            })
            summary['partitions'] += 1
            if summary.get('temp_c') is None and disk.get('temp_c') is not None:
                summary['temp_c'] = disk['temp_c']
            if summary.get('model') in (None, '') and disk.get('model'):
                summary['model'] = disk['model']
            if summary.get('vendor') in (None, '') and disk.get('vendor'):
                summary['vendor'] = disk['vendor']

        for device, summary in sorted(physical_disks.items()):
            logging.getLogger('storage').info(
                'Physical disk collected: device=%s model=%s vendor=%s partitions=%d temperature_c=%s',
                device,
                _log_value(summary.get('model')),
                _log_value(summary.get('vendor')),
                summary['partitions'],
                _log_value(summary.get('temp_c')),
            )

        _log_collection_complete(
            'storage', 'Storage collection', started_at,
            physical_disks=len(physical_disks),
            partitions=len(disks),
            io_devices=len(disk_io),
        )
        return disks
    except Exception as e:
        logging.getLogger('storage').warning(
            'Storage collection failed: %s duration_ms=%d', e, _duration_ms(started_at)
        )
        return []


def collect_network():
    """Collect all network metrics per interface."""
    started_at = time.monotonic()
    try:
        import psutil
        interfaces = []
        stats = psutil.net_io_counters(pernic=True)
        addrs = psutil.net_if_addrs()
        for iface, snic in stats.items():
            # Skip loopback and common virtual interfaces
            if iface == 'lo':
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
            # Link speed
            try:
                speed_path = Path(f'/sys/class/net/{iface}/speed')
                speed = int(speed_path.read_text().strip())
                if speed > 0:
                    entry['link_speed_mbps'] = speed
            except Exception:
                pass
            interfaces.append(entry)
            logging.getLogger('network').info(
                'Network interface collected: name=%s ipv4=%s link_speed_mbps=%s rx_errors=%s tx_errors=%s',
                iface,
                entry.get('ipv4', 'N/A'),
                entry.get('link_speed_mbps', 'N/A'),
                entry.get('rx_errors', 0),
                entry.get('tx_errors', 0),
            )
        _log_collection_complete(
            'network', 'Network collection', started_at,
            interfaces=len(interfaces),
        )
        return interfaces
    except Exception as e:
        logging.getLogger('network').warning(
            'Network collection failed: %s duration_ms=%d', e, _duration_ms(started_at)
        )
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
    # Extract lower 16 bits = subvendor ID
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

    This is especially important for nvidia-smi: if the CLI blocks in a driver
    call, the parent can signal the complete worker process group without
    waiting for subprocess.run() to finish its own cleanup.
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
    """Return the safest multiprocessing context for the Linux GPU agent.

    The agent runs on Linux. Using ``spawn`` makes the child interpreter
    re-import this script and change to the parent's current working
    directory. That can fail when the agent was launched from a workspace
    directory that is no longer accessible to the service/cron user.

    ``fork`` inherits the already-running process environment and does not
    perform that child-side ``chdir``. It is appropriate here because the
    agent is a short-lived, single-threaded cron process and NVML is imported
    and initialized only inside the GPU child processes, never in the parent.
    """
    available = mp.get_all_start_methods()
    if 'fork' in available:
        return mp.get_context('fork')

    # Defensive fallback for platforms without fork. GPU rigs are expected
    # to run Linux, so this path is not used on the supported deployment.
    return mp.get_context('spawn')


def _stop_worker(process, description, force=False):
    """Stop a worker without allowing cleanup to block the telemetry parent.

    ``force=True`` is used after a watchdog timeout. It signals the worker's
    private process group with SIGTERM then SIGKILL, covering an nvidia-smi
    child as well as the Python worker. Joins are always bounded.

    A Linux task in uninterruptible kernel sleep (D state) cannot disappear
    until its kernel call returns. In that case the parent stops waiting;
    SIGKILL remains pending and the telemetry parent continues.
    """
    if process is None:
        return

    worker_logger = logging.getLogger('gpu')
    try:
        if force:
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

    started_at = time.monotonic()
    docker_logger = logging.getLogger('docker')
    running = [c for c in containers if c.get('status') == 'running']
    if not running:
        docker_logger.info('Docker inspection skipped: running_containers=0')
        return containers

    for container in running:
        container_started_at = time.monotonic()
        cid = container['container_id']
        try:
            # docker inspect <id>
            result = subprocess.run(
                docker_prefix + ['inspect', cid],
                capture_output=True, text=True, timeout=5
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
            logs_source = None
            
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
                            logs_source = 'json-file'
                        else:
                            logging.getLogger('docker').debug('Log file exists but empty: %s', log_path)
                    except (OSError, PermissionError) as e:
                        logging.getLogger('docker').warning('Cannot read log file %s: %s; falling back to docker logs', log_path, e)
            
            # Fallback: use docker logs (works for all log drivers, handles permissions)
            if not log_collected:
                try:
                    result = subprocess.run(
                        docker_prefix + ['logs', '--tail', '100', cid],
                        capture_output=True, text=True, timeout=10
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
                            logs_source = 'docker-cli'
                        else:
                            logging.getLogger('docker').debug('docker logs returned empty output for %s', cid)
                    else:
                        logging.getLogger('docker').warning('docker logs failed for %s: %s', cid, result.stderr.strip()[:200])
                except subprocess.TimeoutExpired:
                    logging.getLogger('docker').warning('docker logs timed out for %s', cid)
                except Exception as e:
                    logging.getLogger('docker').warning('docker logs fallback failed for %s: %s', cid, e)

            docker_logger.debug(
                'Docker container inspection completed: container=%s manifest_fields=%d',
                cid, len(manifest),
            )
            docker_logger.debug(
                'Docker container enrichment duration: container=%s duration_ms=%d',
                cid, _duration_ms(container_started_at),
            )
            if log_collected:
                docker_logger.debug(
                    'Docker container logs collected: container=%s lines=%d source=%s',
                    cid, len(container.get('logs', [])), logs_source or 'unknown',
                )

        except subprocess.TimeoutExpired:
            logging.getLogger('docker').warning('inspect %s timed out', cid)
        except Exception as e:
            logging.getLogger('docker').debug('inspect %s error: %s', cid, e)

    inspected = sum(1 for container in running if 'manifest' in container)
    logs_collected = sum(1 for container in running if container.get('logs'))
    inspection_failed = len(running) - inspected
    if inspection_failed:
        docker_logger.warning(
            'Docker inspection partially completed: inspected=%d failed=%d running=%d',
            inspected, inspection_failed, len(running),
        )
    _log_collection_complete(
        'docker', 'Docker inspection', started_at,
        running=len(running), inspected=inspected,
        failed=inspection_failed, logs_collected=logs_collected,
    )
    return containers


def collect_docker():
    """Collect Docker container metrics using docker CLI via subprocess.

    Tries multiple approaches to access Docker:
    1. Direct 'docker' CLI (works if user is in docker group)
    2. 'sudo docker' CLI (works if sudoers is configured)
    3. Returns empty list if both fail

    For each container, collects: container_id, name, image, status, created, status_text.
    Running containers additionally get: manifest (inspect data) and logs (tail).
    """
    started_at = time.monotonic()
    docker_logger = logging.getLogger('docker')
    containers = []

    # Try docker access methods: direct first, then sudo
    docker_cmds_to_try = [
        ['docker'],           # Direct access (docker group member)
        ['sudo', 'docker'],   # Sudo access (sudoers configured)
    ]

    docker_prefix = None
    for prefix in docker_cmds_to_try:
        try:
            test = subprocess.run(
                prefix + ['ps', '-a', '--format', '{{.ID}}'],
                capture_output=True, text=True, timeout=10
            )
            if test.returncode == 0:
                docker_prefix = prefix
                access_method = 'sudo' if prefix[0] == 'sudo' else 'direct'
                docker_logger.info(
                    'Docker connection established: access_method=%s', access_method
                )
                break
        except (FileNotFoundError, OSError):
            # Docker binary not found or not accessible — try next method
            continue

    if docker_prefix is None:
        logging.getLogger('docker').warning(
            'Docker collection failed: cannot access docker CLI '
            '(tried direct and sudo). Check docker group membership or sudoers config. duration_ms=%d',
            _duration_ms(started_at),
        )
        return []

    try:
        # Step 1: Get list of all containers (including stopped ones)
        # Format: ID|Names|Image|Status|CreatedAt
        result = subprocess.run(
            docker_prefix + ['ps', '-a', '--no-trunc',
             '--format', '{{.ID}}|{{.Names}}|{{.Image}}|{{.Status}}|{{.CreatedAt}}'],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode != 0:
            logging.getLogger('docker').warning(
                'docker ps failed (exit %d): %s',
                result.returncode, result.stderr.strip()[:200]
            )
            docker_logger.warning(
                'Docker container discovery failed: duration_ms=%d', _duration_ms(started_at)
            )
            return []

        lines = [line for line in result.stdout.strip().split('\n') if line]
        if not lines:
            docker_logger.info(
                'Docker container discovery completed: total=0 running=0 exited=0 restarting=0'
            )
            _log_collection_complete(
                'docker', 'Docker collection', started_at,
                total=0, running=0, inspected=0, logs_collected=0,
            )
            return []

        for line in lines:
            parts = line.split('|', 4)
            if len(parts) < 5:
                continue
            cid, name, image, status_str, created_str = parts
            container_id = cid[:12]

            # Parse status: "Up 2 hours" or "Exited (0) 3 hours ago" or "Restarting (1) 5 seconds ago"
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

        running_count = sum(1 for container in containers if container['status'] == 'running')
        exited_count = sum(1 for container in containers if container['status'] == 'exited')
        restarting_count = sum(1 for container in containers if container['status'] == 'restarting')
        docker_logger.info(
            'Docker container discovery completed: total=%d running=%d exited=%d restarting=%d',
            len(containers), running_count, exited_count, restarting_count,
        )

        # Enrich running containers with inspect data and logs.
        containers = collect_docker_inspect(containers, docker_prefix)
        inspected_count = sum(1 for container in containers if 'manifest' in container)
        logs_count = sum(1 for container in containers if container.get('logs'))
        _log_collection_complete(
            'docker', 'Docker collection', started_at,
            total=len(containers),
            running=running_count,
            exited=exited_count,
            restarting=restarting_count,
            inspected=inspected_count,
            inspect_failed=running_count - inspected_count,
            logs_collected=logs_count,
        )
        return containers

    except subprocess.TimeoutExpired:
        logging.getLogger('docker').warning('Docker collection timed out: duration_ms=%d', _duration_ms(started_at))
        return []
    except FileNotFoundError:
        logging.getLogger('docker').warning('docker CLI not found: duration_ms=%d', _duration_ms(started_at))
        return []
    except Exception as e:
        logging.getLogger('docker').warning('Docker collection failed: %s duration_ms=%d', e, _duration_ms(started_at))
        return []


def collect_top_processes(limit=20):
    """Collect top processes by CPU and memory usage using psutil.

    Two-pass approach: first pass establishes CPU baseline, second pass
    measures actual CPU%. Process objects are kept alive between passes
    for accurate measurement.

    Works on both Linux and Windows.
    """
    started_at = time.monotonic()
    try:
        import psutil

        # `time` is imported at module level. Do not import it locally here:
        # a local import would make `time` a local variable throughout this
        # function and break the earlier `time.monotonic()` call.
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
        result = {'by_cpu': by_cpu, 'by_mem': by_mem, 'total_count': len(procs)}
        _log_collection_complete(
            'processes', 'Process collection', started_at,
            total_processes=len(procs),
            top_cpu=len(by_cpu),
            top_memory=len(by_mem),
        )
        return result
    except Exception as e:
        logging.getLogger('processes').warning(
            'Process collection failed: %s duration_ms=%d', e, _duration_ms(started_at)
        )
        return None


def collect_software(nvidia_driver=None):
    """Collect OS, kernel, uptime, NVIDIA driver and Docker version."""
    started_at = time.monotonic()
    result = {
        'hostname': platform.node(),
        'os_distro': ' '.join(platform.dist()) if hasattr(platform, 'dist') else platform.platform(),
        'kernel': platform.release(),
    }

    try:
        import psutil
        result['uptime_s'] = int(time.time() - psutil.boot_time())
    except Exception as e:
        logging.getLogger('software').debug('System uptime unavailable: %s', e)

    # NVIDIA driver version is collected separately through an isolated NVML
    # worker. Never call system-wide nvidia-smi from the main agent process.
    if nvidia_driver:
        result['nvidia_driver'] = nvidia_driver

    # Docker version is optional and must not affect core telemetry.
    try:
        out = subprocess.run(
            ['docker', 'version', '--format', '{{.Server.Version}}'],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            result['docker_version'] = out.stdout.strip()
        else:
            logging.getLogger('software').debug(
                'Docker version query unavailable: exit_code=%d stderr=%s',
                out.returncode, out.stderr.strip()[:200],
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
    """Collect recent system errors from journalctl."""
    started_at = time.monotonic()
    errors = []
    
    # Explicit list of journalctl UI artifacts to ignore. It must be tuple(), not list[]. 
    # Using a tuple allows startswith() to check multiple prefixes efficiently.
    # This lets us observe any other unexpected messages that might slip through.
    IGNORE_PREFIXES = (
        "-- Logs begin at",
        "-- No entries",
    )
    
    try:
        out = subprocess.run(
            ['sudo', 'journalctl', '-p', 'err..crit', '--since', '5 min ago', '--no-pager', '-o', 'short-iso'],
            capture_output=True, text=True, timeout=10
        )
        seen = set()
        for line in out.stdout.strip().splitlines()[:20]:
            # Skip known journalctl UI artifacts
            if line.startswith(IGNORE_PREFIXES):
                continue
                
            if line not in seen:
                seen.add(line)
                errors.append({
                    'source': 'kernel',
                    'message': line[:200],
                    'timestamp': line[:24] if len(line) > 24 else '',
                })
    except Exception as e:
        logging.getLogger('errors').warning(
            'Error collection failed: %s duration_ms=%d', e, _duration_ms(started_at)
        )
        return errors

    _log_collection_complete(
        'errors', 'System error collection', started_at,
        journal_entries=len(errors),
    )
    return errors


# ── Payload & Transport ─────────────────────────────────────────────────────

def build_payload(config):
    """Collect all telemetry and assemble the unchanged ingest payload schema."""
    started_at = time.monotonic()
    now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    collection_logger = logging.getLogger('collection')
    collection_logger.info('Starting telemetry collection stages')

    # Discover GPUs once. The result is reused by both per-GPU telemetry and
    # process collection so no global nvidia-smi call is needed.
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

    storage_physical_devices = {
        _disk_to_whole_disk(disk.get('device', '')) for disk in storage
        if disk.get('device')
    }
    collection_logger.info(
        'Payload construction completed: cpu=%s memory=%s physical_disks=%d '
        'disk_partitions=%d network_interfaces=%d gpus=%d gpu_processes=%d '
        'docker_containers=%d top_processes=%s journal_entries=%d has_active_job=%s duration_ms=%d',
        'ok' if cpu else 'unavailable',
        'ok' if memory else 'unavailable',
        len(storage_physical_devices),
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

def bootstrap_check_update(config):
    """
    Bootstrap migration: if check_update.py still contains GitHub URL,
    fetch the new version from server and replace it.
    This runs once on old agents to migrate them to server-based updates.
    """
    check_update_path = Path('/opt/monitoring-agent/check_update.py')
    if not check_update_path.exists():
        return
    
    try:
        content = check_update_path.read_text(encoding='utf-8')
        # Detect old check_update.py by checking for GitHub URL
        if 'raw.githubusercontent.com' in content and 'GPU-Rig-Monitoring-Platform' in content:
            # Old version detected - fetch new one from server
            server_endpoint = config.get('server_endpoint', '').rstrip('/')
            if server_endpoint:
                new_url = f"{server_endpoint}/agent/check_update.py"
                
                import urllib.request
                request = urllib.request.Request(
                    new_url,
                    headers={
                        "User-Agent": "ZETOS-Monitor-Agent-Updater/1.0",
                        "Accept": "text/plain, */*",
                    },
                )
                with urllib.request.urlopen(request, timeout=30) as resp:
                    new_content = resp.read().decode("utf-8")
                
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
                        # Atomic replace
                        tmp_path.replace(check_update_path)
                        os.chmod(str(check_update_path), 0o755)
                        logger.info('Bootstrapped new check_update.py from server')
                    else:
                        logger.warning('Downloaded check_update.py has invalid syntax')
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink()
    except Exception as e:
        logger.debug('Bootstrap check_update.py failed (non-fatal): %s', e)


def main():
    """Run one monitoring cycle and upload the collected telemetry."""
    config = load_config()
    setup_logging(debug=config.get('debug_mode', False))

    logger.info(
        'Agent initialized: version=%s schema_version=%s rig_uuid=%s hostname=%s',
        __version__, __schema_version__, config['rig_uuid'], platform.node(),
    )

    # Bootstrap migration is deliberately non-fatal.
    bootstrap_check_update(config)

    # Spread requests across rigs to reduce synchronized ingest bursts.
    jitter_s = random.uniform(0, 25)
    logger.debug('Applying reporting jitter: delay_seconds=%.2f', jitter_s)
    time.sleep(jitter_s)

    collection_budget_s = max(1, int(config.get('collection_timeout_s', 35)))
    logger.info(
        'Collection configuration: gpu_discovery_timeout_s=%s gpu_collection_timeout_s=%s '
        'gpu_process_timeout_s=%s gpu_driver_timeout_s=%s collection_budget_s=%d retry_attempts=%s',
        config.get('gpu_discovery_timeout_s', 3.0),
        config.get('gpu_collection_timeout_s', 6.0),
        config.get('gpu_process_timeout_s', 4.0),
        config.get('gpu_driver_timeout_s', 2.0),
        collection_budget_s,
        config.get('retry_attempts', 3),
    )

    # Do not use SIGALRM around subprocess operations. Python's subprocess.run()
    # timeout cleanup can itself wait while reaping a child blocked in a driver
    # ioctl; interrupting that cleanup can leave the main agent stuck. GPU work
    # now has dedicated parent-supervised process deadlines instead.
    cycle_started_at = time.monotonic()
    collection_completed = False
    upload_accepted = False
    payload_saved = False

    try:
        logger.info('Starting telemetry cycle: rig_uuid=%s', config['rig_uuid'])
        payload = build_payload(config)
        collection_completed = True

        collection_duration_s = time.monotonic() - cycle_started_at
        if collection_duration_s > collection_budget_s:
            logger.warning(
                'Telemetry collection exceeded soft budget: duration_s=%.2f budget_s=%d; '
                'continuing to save and upload the collected payload',
                collection_duration_s, collection_budget_s,
            )

        payload_saved = log_payload(payload)
        status_code, response = send_payload(config, payload)

        if status_code in (200, 202):
            upload_accepted = True
            logger.info(
                'Payload accepted: status_code=%d server_status=%s',
                status_code,
                response.get('status', 'unknown') if isinstance(response, dict) else 'unknown',
            )
        else:
            logger.error(
                'Payload rejected or not delivered: status_code=%s response=%s',
                status_code, response,
            )

    except TimeoutError:
        logger.error('Agent cycle interrupted by a timeout raised by a collector')
        sys.exit(1)
    except Exception as e:
        logger.exception('Unexpected agent cycle error: %s', e)
        sys.exit(1)
    finally:
        logger.info(
            'Agent cycle completed: collection=%s payload_saved=%s upload=%s total_duration_ms=%d',
            'assembled' if collection_completed else 'failed',
            str(payload_saved).lower(),
            'accepted' if upload_accepted else 'not_accepted',
            _duration_ms(cycle_started_at),
        )


if __name__ == '__main__':
    mp.freeze_support()
    main()
