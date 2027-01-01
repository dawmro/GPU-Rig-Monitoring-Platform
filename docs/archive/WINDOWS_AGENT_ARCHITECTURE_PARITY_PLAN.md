# Windows Agent — Linux Architecture Parity Plan

**Branch:** `fix/windows-agent-linux-architecture`
**Target version:** `1.18.0-win` (from `1.17.6-win`) — schema stays `1.22`
**Status:** implemented on the branch above; not merged.

## 1. Context

The Windows agent (`agent_windows/run.py`) has lagged behind the Linux agent
(`agent/run.py`, 1.17.15) in two separate ways:

1. **Stability**: it still calls the two NVML entry points that the Linux agent
   removed in 1.17.8 because they crashed real rigs
   (`nvmlDeviceGetDynamicPstatesInfo`, `nvmlDeviceGetPciInfoExt`) and still
   documents the deprecated `pynvml` package instead of `nvidia-ml-py`.
2. **Architecture**: all NVML work runs inline in the main agent process with no
   watchdog. A single hung GPU query blocks the whole reporting cycle, and
   `collect_power()` initialises NVML a second time for every cycle.

The payload schema itself is already at 1.22 and most field names match, so this
work is primarily about *how* the data is collected, plus the few remaining
field gaps (disk hardware identifiers).

Docs are also stale: `agent_windows/README.md` still claims `1.14.0-win` /
schema `1.19`, and `docs/GPU_Rig_Monitoring_Architecture.md` still tells readers
the Windows agent has unstable NVML calls pending.

## 2. Current state — measured differences

Structural comparison of every shared function (difflib similarity) and of the
field keys returned by each collector:

| Area | Linux | Windows (before) | Impact |
|------|-------|------------------|--------|
| GPU discovery | separate isolated worker | inline `nvmlDeviceGetCount` | hung driver blocks cycle |
| Per-GPU collection | one subprocess per GPU, shared deadline | inline loop | one slow GPU delays all; no timeout |
| GPU process table | per-GPU `nvidia-smi -i N` in killable worker | single global `nvidia-smi` with `timeout=10` in parent | subprocess timeout cleanup can block the parent |
| Driver version | isolated NVML worker, reused by `collect_software()` | extra `nvidia-smi` subprocess | slower, another hang point |
| Power | reuses `gpu['power_draw_w']` | second `nvmlInit()` + query | duplicate driver entry points, silent `except: pass` |
| NVML error handling | `_nvml_call()` per metric, per-metric debug logs | large try blocks per field | one failure can discard a whole card |
| P-states / PciInfoExt | removed, `gpu_pstates_util=None` | still called | known segfault / version-mismatch crash class |
| GPU timeouts | configurable `gpu_*_timeout_s`, clamped | none | no operator control |
| Stage logging | `_duration_ms`, `_log_value`, `_log_collection_complete`, payload summary | mostly absent | silent failures, no timing |
| `log_payload` | returns bool, logs failure | write, unguarded | write error aborts upload |
| Storage | per-disk model/vendor/serial/wwn + I/O | I/O only | missing hardware identifiers |
| Locking | cron `flock` (installer) | `AcquisitionLock` in agent | Windows-specific, must be kept |
| CLI helper flags | — | `--install-task`, `--remove-task`, `--help-task`, `--detect-server` | Windows-specific, must be kept |

## 3. Design decisions

1. **Port the Linux isolation model, don't import it.** Both agents are shipped
   as independent single files (`/agent/run.py`, `/agent_windows/run.py`), so
   the Windows agent gets its own copy of the worker infrastructure. No shared
   module, no server-side change.
2. **`spawn` context on Windows.** `fork` does not exist on Windows. Windows
   worker functions must be importable module-level functions, and the script
   must keep an `if __name__ == '__main__'` guard plus `mp.freeze_support()` so
   the re-imported child does not start a second agent cycle. No code may run at
   import time beyond constant/function definitions.
3. **Process-tree cleanup via `taskkill`.** POSIX uses `setsid()` + `killpg()`,
   which have no Windows equivalent. On Windows a terminated worker can leave
   its `nvidia-smi` grandchild alive, so forced cleanup calls
   `taskkill /F /T /PID <worker pid>` (bounded, non-fatal) before
   `process.kill()`.
4. **Remove the unstable NVML calls rather than guarding them.** Consistent
   with the Linux 1.17.8 decision: a crash cannot be caught in-process.
   `gpu_pstates_util` stays in the payload as `None`;
   `gpu_pci_subsystem` is derived from the stable `nvmlDeviceGetPciInfo()`
   `pciSubSystemId`, matching Linux.
5. **Keep everything Windows-specific**: `AcquisitionLock`, Task Scheduler
   helpers, server auto-detect, WMI/WMIC disk mapping, Windows Event Log
   collection, `logs/` next to the script, `-win` version suffix, `config.yaml`
   next to the script.
6. **No payload schema change.** Every field already exists in schema 1.22, so
   `__schema_version__` stays `1.22`. Version bumps to `1.18.0-win` (minor: new
   collector architecture and new config keys).
7. **Config keys**: add the four Linux `gpu_*_timeout_s` keys to
   `agent_windows/config.yaml.example` with the same defaults (3.0 / 6.0 / 4.0 /
   2.0 s) and clamping (`_get_gpu_timeouts`).

## 4. Implementation steps

### Step 1 — Module setup and dependency

- Docstring: `pynvml` → `nvidia-ml-py` (the import name remains `pynvml`).
- Imports: `math`, `signal`, `multiprocessing as mp`,
  `multiprocessing.connection.wait`, `os` (already present).
- Version: `1.18.0-win`.

### Step 2 — Logging helpers

Port `_duration_ms`, `_log_value`, `_log_collection_complete` from Linux.
`setup_logging` keeps the local `logs/` path. `log_payload` returns `bool`,
writes atomically via temp file, and logs size/duration/failure without raising.

### Step 3 — NVML safety helpers

Add `_nvml_call(pynvml, function_name, handle, *args, default=None, gpu_index=None)`
and use it for every optional metric. Replace block-level try/except with
per-metric calls so one bad metric does not discard the card.

### Step 4 — GPU isolation infrastructure

Port, adapted for `spawn`:

- `_enter_worker_process_group()` — `setsid()` only on POSIX (`os.name` guard).
- `_signal_worker()`, `_stop_worker()` — plus Windows `taskkill /F /T` forced
  tree kill.
- `_gpu_count_worker`, `_gpu_driver_version_worker`, `_gpu_metrics_worker`,
  `_gpu_processes_worker` — module-level, `logging.disable(logging.CRITICAL)`
  in the child, result sent over a one-way `Pipe`.
- `_get_gpu_multiprocessing_context()` — `spawn` (only context on Windows).
- `_run_isolated_gpu_worker()`, `_get_gpu_timeouts()`,
  `_collect_gpu_metrics_parallel()`.

### Step 5 — GPU collectors

- `collect_single_gpu(index)` — the Linux implementation: handle acquisition,
  independently guarded core metrics, Phase 2/3 identifiers, thermal
  thresholds, max clocks, MIG, BAR1, `vram_bandwidth_saturation`. No P-states
  call, no PciInfoExt call; `gpu_pci_subsystem` from `pciSubSystemId`.
- `collect_gpu_device_count(config=None)`.
- `collect_nvidia_driver_version(config=None)`.
- `collect_gpus(config=None, device_count=...)`.
- `_parse_nvidia_smi_process_table()` + `collect_gpu_processes()` with per-GPU
  parallel workers and `gpu_process_timeout_s`.

`nvidia-smi` remains the process source on Windows (NVML process queries are
Linux-only in this codebase).

### Step 6 — Power

`collect_power(cpu_metrics, gpu_metrics)` reuses `power_draw_w` from collected
GPUs; validates `isfinite` and non-negative; warns when readings are missing;
adds `cpu_to_gpu_power_ratio`, timing and stage log. No second `nvmlInit()`.

### Step 7 — Storage hardware identifiers

Add `_get_windows_disk_hardware(physical_name)` using WMI `Win32_DiskDrive`
(`Model`, `Manufacturer`, `SerialNumber`) with `None` fallbacks; WWN is not
exposed reliably on Windows and stays `None`. Attach `model`, `vendor`,
`serial`, `wwn` to each partition row and emit a per-physical-disk summary log,
mirroring Linux. Keep existing WMIC/WMI drive mapping and I/O counters.

### Step 8 — Payload assembly and cycle

- `build_payload(config)`: discover GPUs once via `collect_gpu_device_count`,
  pass `device_count` to `collect_gpus` and `collect_gpu_processes`, pass
  `nvidia_driver=collect_nvidia_driver_version(config)` to `collect_software`,
  call `collect_power(cpu, gpus)`, then log a payload summary (counts,
  `has_active_job`, duration).
- `collect_software(nvidia_driver=None)`: use the isolated result instead of
  spawning `nvidia-smi`; keep Docker version query.
- `main()`: keep CLI flags and `AcquisitionLock`; add config timeout log line,
  soft collection-budget warning, cycle outcome log (collection / payload_saved
  / upload / total duration), exit codes unchanged. Add `mp.freeze_support()`.

### Step 9 — Docs

- `agent_windows/README.md`: correct version/schema header, `nvidia-ml-py`
  dependency, isolation + timeout config documentation, note P-states disabled,
  add a troubleshooting/architecture note.
- `docs/GPU_Rig_Monitoring_Architecture.md`: remove the "Windows agent update
  pending" note; document parity and the Windows-specific differences.
- `docs/future_plans/WINDOWS_AGENT_ARCHITECTURE_PARITY_PLAN.md`: this document.

## 5. Verification

Cannot be executed on real Windows/NVIDIA hardware from this Linux workspace.
What is verified here:

1. `python3 -m py_compile agent_windows/run.py` — syntax.
2. Import and unit-exercise the pure helpers under Linux:
   `_parse_nvidia_smi_process_table` (fixture output), `_get_gpu_timeouts`
   (defaults, invalid values, clamping), `_nvml_call` (missing function,
   exception, success), `_log_value`, `_duration_ms`.
3. Static assertions: no `nvmlDeviceGetDynamicPstatesInfo`, no
   `nvmlDeviceGetPciInfoExt`, no `pynvml` install instruction, no second
   `nvmlInit()` inside `collect_power`.
4. Confirm `build_payload` output shape is unchanged vs. git HEAD by comparing
   the serialized payload keys of old vs. new code with NVML stubbed out.
5. `spawn` smoke test on Linux: run the worker plumbing with a stub target to
   confirm Pipe/parent-deadline/timeout cleanup works with `spawn`.

Manual check required on Windows (documented in the PR description):

- `pip install nvidia-ml-py`, run `python run.py`, confirm payload contains
  thermal/max clocks/MIG/BAR1 and `gpu_pstates_util: null`.
- Confirm no segfault with a multi-GPU rig, and that a hung GPU is abandoned at
  `gpu_collection_timeout_s` while other GPUs still report.
- Confirm disk `model`/`serial` populated and Task Scheduler run still works.

## 6. Risks and rollback

| Risk | Mitigation |
|------|-----------|
| `spawn` child re-imports `run.py` and starts a cycle | module-level code is definitions only; `if __name__ == '__main__'` guard; `mp.freeze_support()` |
| `taskkill` unavailable/blocked | bounded subprocess (5 s), exception swallowed, then `process.kill()` |
| WMI absent on a rig | `_get_windows_disk_hardware` returns empty values; collection continues |
| Windows agent regression | branch only, no merge; rollback is `git revert` of the branch merge; previous file shipped at `/opt/agent_windows/run.py` |

## 7. Out of scope

- Server-side ingest/serializer changes (schema unchanged).
- Linux agent changes.
- Windows installer script (none exists in repo; README covers setup).