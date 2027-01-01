# GPU Rig Monitoring Agent — Windows

**Version:** 1.18.1-win | **Schema:** 1.23

Windows-compatible agent for the GPU Rig Monitoring Platform. Collects hardware/software metrics and sends them to the monitoring server via HTTPS.

## Requirements

- Windows 10 or later
- Python 3.10+
- Network access to the monitoring server

## Quick Start

### 0. Create a Virtual Environment (Recommended)

Using a virtual environment keeps the agent's dependencies isolated from your system Python:

```powershell
cd agent_windows
python -m venv venv
.\venv\Scripts\Activate.ps1
```

> **Note:** If you get an execution policy error, run `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` first, or use `.\venv\Scripts\activate.bat` in Command Prompt instead.

After activating the venv, your prompt should show `(venv)`. All `pip install` and `python run.py` commands below should be run inside the activated venv.

To deactivate when done:
```powershell
deactivate
```

### 1. Install Python Dependencies

Install core dependencies inside the activated venv:

```powershell
pip install psutil py-cpuinfo requests pyyaml wmi
```

Optional dependencies:

```powershell
pip install nvidia-ml-py   # For NVIDIA GPU monitoring (Requires NVIDIA GPU with drivers)
```

**Note:** Docker container monitoring uses the `docker` CLI directly (via subprocess) and does NOT require the `docker` Python SDK. Docker Desktop must be installed and running.

### 1b. Freeze Dependencies (Optional)

To record exact versions for reproducibility:

```powershell
pip freeze > requirements.txt
```

To install from a requirements file on another machine:

```powershell
pip install -r requirements.txt
```

### 2. Configure

Copy the example config and edit it:

```powershell
copy config.yaml.example config.yaml
notepad config.yaml
```

Set these values:

```yaml
rig_uuid: "auto"
api_key: "your-api-key-from-dashboard"
server_endpoint: "http://192.168.253.1"
expected_gpu_count: 0
retry_attempts: 3
debug_mode: true
```

> **Important:** The `server_endpoint` must include the scheme — `http://` or `https://`. For example, if your server is at `192.168.253.1`, use `http://192.168.253.1` (not just `192.168.253.1`).

**To get an API key:** Log in to the monitoring dashboard → click **API Keys** → create a new key → copy it immediately (shown only once).

### 3. Test

```powershell
python run.py
```

You should see JSON log output. On success:

```json
{"ts":"2026-06-01T17:35:04","level":"INFO","module":"main","msg":"Starting collection for rig a1b2c3d4-..."}
{"ts":"2026-06-01T17:35:06","level":"INFO","module":"transport","msg":"Ingest response: 200 {\"status\": \"new\"}"}
{"ts":"2026-06-01T17:35:06","level":"INFO","module":"main","msg":"Payload accepted: new"}
```

### 4. Set Up Automatic Scheduling

> **Note:** The agent is designed to run every 60 seconds (matching the Linux cron schedule). Windows Task Scheduler's minimum interval is 1 minute. The `--install-task` flag configures 1-minute intervals, which is the closest practical equivalent. The built-in file lock prevents overlapping runs.

**Option A — Automatic (run CMD as Administrator):**

```cmd
call venv/Scripts/activate
python run.py --install-task
```

This creates a Windows Task Scheduler entry that runs the agent every 1 minute using `pythonw.exe` (hidden window).

Verify it was created:

```powershell
schtasks /query /tn GPURigMonitorAgent
```

**Option B — Manual via Task Scheduler GUI:**

```powershell
python run.py --help-task
```

Then follow the printed instructions.

**Option C — Manual via command line (run as Administrator):**

```powershell
schtasks /create /tn "GPURigMonitorAgent" /tr "python C:\path\to\agent_windows\run.py" /sc minute /mo 1 /f
```

### 5. Remove Scheduled Task

```powershell
python run.py --remove-task
```

Or:

```powershell
schtasks /delete /tn GPURigMonitorAgent /f
```

## Config Reference

| Field | Default | Description |
|-------|---------|-------------|
| `rig_uuid` | `"auto"` | Auto-generates a permanent UUID on first run. |
| `api_key` | — | **Required.** API key from the dashboard. |
| `server_endpoint` | — | **Required.** Server URL, must include `http://` or `https://`. |
| `expected_gpu_count` | `0` | `0` = auto-detect. Set your GPU count to flag mismatches. |
| `retry_attempts` | `3` | Retries on transient failures (exponential backoff: 1s → 2s → 4s). |
| `gpu_discovery_timeout_s` | `3.0` | NVML GPU enumeration worker timeout (clamped 0.5–30 s). |
| `gpu_collection_timeout_s` | `6.0` | Shared deadline for all per-GPU collection workers (clamped 0.5–60 s). |
| `gpu_process_timeout_s` | `4.0` | Per-GPU `nvidia-smi` process query timeout (clamped 0.5–30 s). |
| `gpu_driver_timeout_s` | `2.0` | NVML driver-version worker timeout (clamped 0.5–15 s). |
| `debug_mode` | `false` | `true` = verbose logging. |

### GPU Isolation

Every NVML and per-GPU `nvidia-smi` call runs in a short-lived worker process
using the Windows `spawn` context, watched by the parent process:

- Each GPU is collected and its process table queried in its own worker, all
  sharing one deadline (`gpu_collection_timeout_s` / `gpu_process_timeout_s`).
  A hung GPU is abandoned and cleaned up with `taskkill /F /T`, while healthy
  GPUs still report.
- NVML is initialised only inside workers, never in the parent. Power is
  computed from the already-collected GPU readings, so there is no second
  `nvmlInit()`.
- The unstable `nvmlDeviceGetDynamicPstatesInfo` and `nvmlDeviceGetPciInfoExt`
  calls are **not** used (removed for stability on Linux in 1.17.8).
  `gpu_pstates_util` is reported as `null`; `gpu_pci_subsystem` comes from the
  stable `nvmlDeviceGetPciInfo()` `pciSubSystemId` field.

**To get an API key:** Log in to the monitoring dashboard → click **API Keys** → create a new key → copy it immediately (shown only once).

## File Layout

```
agent_windows/
├── run.py                   # Agent script (1079 lines)
├── check_update.py          # Auto-update checker (separate script)
├── config.yaml.example      # Config template
├── config.yaml              # Your config (create from example)
└── logs/                    # Created automatically
    ├── agent.log            # Structured JSON log (rotated at 10 MB × 3 backups)
    └── payload.json         # Latest full JSON payload sent to server (overwritten each run)
```

## What Gets Collected

| Metric | Source | Windows | Linux |
|--------|--------|---------|-------|
| CPU model, cores, load, temp, utilization, frequency (current/min/max) | psutil + cpuinfo + WMI | ✅ | ✅ |
| Memory (total, used, free, cached, swap) | psutil | ✅ | ✅ |
| Motherboard (manufacturer, model, BIOS) | WMI (`Win32_BaseBoard`, `Win32_BIOS`) | ✅ | ✅ |
| Storage (partitions, capacity, usage, SMART, read/write bytes, IOPS) | psutil + WMI | ✅ | ✅ |
| Network (interfaces, bytes, errors, speed) | psutil + WMI | ✅ | ✅ |
| GPU (model, memory, util, temp, power, fan, PCIe link, **PCIe TX/RX throughput (KB/s)**, core/mem clocks, **AIB subvendor**, **board part number**) | `nvidia-ml-py` | ✅* | ✅* |
|| GPU **Phase 3: thermal thresholds, max clocks (graphics/mem/SM/video), MIG mode, BAR1 memory, VRAM bandwidth saturation** | `nvidia-ml-py` | ✅* | ✅* |
|| GPU processes (per-process: name, type C/G, memory) | `nvidia-smi` (per-GPU) | ✅* | ✅* |
| Docker containers (name, image, status, container_id, uptime) | `docker` CLI (subprocess) | ✅† | ✅† |
| Top processes (top 20 by CPU and memory) | psutil two-pass | ✅ | ✅ |
| OS info (hostname, OS, kernel, uptime) | `platform` + psutil | ✅ | ✅ |
| NVIDIA driver version | `nvidia-smi` subprocess | ✅* | ✅* |
| System errors (with dedup, up to 1000 entries) | PowerShell `Get-WinEvent` | ✅ | ✅ |
| Power consumption (CPU, GPU, total system) | isolated NVML (reuses GPU power) + estimation | ✅ | ✅ |

\* Requires NVIDIA GPU with drivers and `nvidia-ml-py` installed.
† Requires Docker Desktop running.

## Power Collection Details

The agent collects power consumption data and calculates total system power. All power values sent to the server are **AC (wall) watts** — PSU efficiency is already factored in.

### Collection Steps

1. **GPU Power** — Reuses `power_draw_w` from the already-collected GPU metrics instead of opening NVML a second time.

2. **CPU Power (Estimate)** — On Windows, RAPL is not available, so CPU power is always estimated: `cpu_power = 10 + (8 × cores + 25) × (0.1 + 0.9 × utilization)`. Validated against Ryzen 3, 5, 7.

3. **Other Components** — Flat 40W estimate for RAM, disks, motherboard, and fans.

4. **Total Calculation** — `total_dc = gpu_power + cpu_power + 40`, then `total_ac = total_dc / 0.90` (PSU efficiency: 80 Plus Gold default).

### Payload Format

```json
{
  "power": {
    "cpu_power_w": 45.2,
    "cpu_power_source": "estimate",
    "gpu_power_w": 338.8,
    "other_power_w": 40,
    "total_power_w": 471.1
  }
}
```

`cpu_power_source` is `"estimate"` on Windows (RAPL is Linux-only). It would be `"rapl"` on Linux.

### Server Storage

The server stores power data in two places:
- **LatestSnapshot** — latest values for Live Metrics display (`power_total_w`, `power_gpu_w`, `power_cpu_w`, `power_other_w`)
- **PowerReading** — historical timeseries, one row per minute (throttled), used for charts and cost estimation

## Permissions

The agent needs **administrator access** for some hardware queries (disk SMART via WMI, Windows Event Log). When using Task Scheduler, enable **"Run with highest privileges"** — this is configured automatically by `--install-task`.

GPU monitoring does NOT require admin — NVML reads from the NVIDIA driver interface, accessible to all users.

## Auto-Update

Auto-update is handled by a separate `check_update.py` script (not built into `run.py`). The update mechanism:

1. Checks the monitoring server for a newer agent version (same major version only)
2. Downloads the new `run.py` and `check_update.py` from the server
3. Backs up the current versions to `run.py.bak` and `check_update.py.bak`
4. Validates the new versions syntax
5. Atomically replaces the running scripts
6. New code is used on the next scheduler cycle (no restart needed)

**Update source:** The monitoring server (nginx serves agent files at `/agent/run.py`, `/agent/check_update.py`, `/agent_windows/run.py`, `/agent_windows/check_update.py`). No longer uses GitHub.

Manual check:
```powershell
python check_update.py
```

Logs: `logs/update.log`

**Bootstrap migration:** On first run after server upgrade, `run.py` detects old `check_update.py` (containing GitHub URLs) and automatically fetches the new version from the server.

## Differences from Linux Agent

| Feature | Linux (`agent/`) | Windows (`agent_windows/`) |
|---------|-----------------|--------------------------|
| **Scheduling** | cron (every 60s) | Windows Task Scheduler (every 1 min) |
| **Lock file** | `flock` on `/var/lock/` | `msvcrt.locking` on `./logs/.agent.lock` |
| **Watchdog** | `signal.SIGALRM` + isolated GPU workers | isolated GPU workers + `taskkill /T` (lock-based run guard) |
| **Error collection** | `journalctl` | PowerShell `Get-WinEvent` |
| **System info** | `/sys/class/dmi/` | WMI (`Win32_BaseBoard`, `Win32_BIOS`) |
| **Disk SMART** | `sudo smartctl` / `nvme` | WMI `MSStorageDriver_FailurePredictStatus` |
| **Network speed** | `/sys/class/net/*/speed` | WMI `Win32_NetworkAdapter.Speed` |
| **Config path** | `/etc/monitoring-agent/config.yaml` | `./config.yaml` (alongside script) |
|| **Log path** | `/opt/monitoring-agent/var/log/` | `./logs/` (alongside script) |
| **Python deps** | `psutil py-cpuinfo requests pyyaml docker` | Same + `wmi` (+ `nvidia-ml-py`, `docker` optional) |
| **Installation** | `install.sh` (bash) | `--install-task` flag or manual Task Scheduler |
| **Auto-update** | Separate `check_update.py` script via cron | Separate `check_update.py` script via Task Scheduler |
| **CLI flags** | None (run directly) | `--install-task`, `--remove-task`, `--help-task`, `--detect-server` |
| **Hidden window** | N/A | `pythonw.exe` |

## Command-Line Options

```
python run.py                    # Collect and send metrics
python run.py --detect-server    # Auto-detect server IP on local network
python run.py --install-task     # Create Windows Task Scheduler entry (Admin required)
python run.py --remove-task      # Remove Windows Task Scheduler entry (Admin required)
python run.py --help-task        # Print Task Scheduler setup instructions
```

## Troubleshooting

### Agent won't start

```powershell
# Run with debug output
python run.py
# Check the logs directory
type logs\agent.log
```

### API key errors (401)

- Regenerate the key on the dashboard
- Update `config.yaml` with the new key
- Ensure no extra spaces or quotes

### Connection errors

```powershell
# Test connectivity to the server
curl https://monitor.example.com/api/v1/health/
```

### Connection errors / WinError 10061 (Connection refused)

The server is not reachable at the configured `server_endpoint`. Common causes:

**Wrong IP address:** The VMware NAT gateway (`192.168.253.1`) is not the VM's IP. The VM gets a DHCP address in the `192.168.253.x` range (e.g., `192.168.253.131`).

Use the auto-detect tool:

```powershell
python run.py --detect-server
```

Or find the VM's IP manually from the VM:

```bash
ip addr show | grep 'inet ' | awk '{print $2}'
```

Then update `config.yaml`:

```yaml
server_endpoint: "http://192.168.253.131"
```

**Server not running:** Check the server from the VM:

```bash
curl -s http://localhost/api/v1/health/ | python3 -m json.tool
```

**Firewall on VM:** Ensure port 80 is open:

```bash
sudo iptables -L INPUT -n | grep 80
```

### GPU metrics empty

Install NVIDIA support:

```powershell
pip install nvidia-ml-py
```

Requires NVIDIA GPU with up-to-date drivers.

> **Note:** Install `nvidia-ml-py` (the official package), not the deprecated `pynvml` distribution. Both provide the `pynvml` import module, but only `nvidia-ml-py` ships current NVML bindings.

### SMART disk data unavailable

Ensure Task Scheduler is configured with **"Run with highest privileges"** — SMART queries require administrator access.

### Docker metrics empty

**Linux:** The agent uses `sudo docker` to collect container data. Ensure the `monitoring-agent` user has passwordless sudo access to `/usr/bin/docker` and `/usr/local/bin/docker`. The install script configures this automatically. Verify with:
```bash
sudo -u monitoring-agent sudo docker ps -a
```

**Windows:** The agent uses `docker` CLI. Ensure Docker Desktop is running and the user has permissions to run `docker ps`.

If containers still don't appear, check the agent logs:
```bash
# Linux
tail -50 /opt/monitoring-agent/var/log/agent.log | grep docker

# Windows
type logs\agent.log | findstr docker
```

### High CPU during collection

The agent collects CPU metrics with a 1-second `psutil.cpu_percent(interval=1)` call. This is normal and only happens once per run.
