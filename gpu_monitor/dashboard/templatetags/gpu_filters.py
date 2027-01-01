from django import template
import re
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from django.utils.safestring import mark_safe
from datetime import timedelta

# Separator between multi-GPU / multi-device values in a cell.
# Single space (not '·') because the fleet table columns are narrow
# and the dots add visual noise. The values are still distinct because:
#   - Color coding is per-value (each GPU has its own color)
#   - The title attribute shows the full per-GPU breakdown
#   - The values are numeric and visually distinct anyway
GRM_MULTI_VALUE_SEPARATOR = ' '

register = template.Library()

# Short time units — pgettext keeps one-letter msgids from colliding.
_DAYS = pgettext_lazy('short time unit', 'd')
_HOURS = pgettext_lazy('short time unit', 'h')
_MINUTES = pgettext_lazy('short time unit', 'm')
_SECONDS = pgettext_lazy('short time unit', 's')


@register.filter
def gpu_model_name(value):
    """Clean up GPU model name for display.

    Strips common vendor prefixes and shows the meaningful model number.
    Examples:
        'NVIDIA GeForce RTX 3060' -> 'RTX 3060'
        'NVIDIA GeForce RTX 4090 Ti' -> 'RTX 4090 Ti'
        'AMD Radeon RX 7900 XTX' -> 'RX 7900 XTX'
        'Intel Arc A770' -> 'Arc A770'
        'NVIDIA A100-SXM4-40GB' -> 'A100-SXM4-40GB'
    """
    if not value:
        return value

    # Common vendor prefixes to strip
    prefixes = [
        r'NVIDIA\s+GeForce\s+',
        r'NVIDIA\s+',
        r'AMD\s+Radeon\s+',
        r'AMD\s+',
        r'Intel\s+Arc\s+',
        r'Intel\s+',
    ]

    result = value.strip()
    for prefix in prefixes:
        result = re.sub(prefix, '', result, flags=re.IGNORECASE)
        if result != value.strip():
            break  # Stop after first match

    return result.strip() or value


@register.filter
def gpu_model_short(value):
    """Extract just the GPU model number for compact display.

    Strips vendor prefixes (NVIDIA, AMD, Intel) and model prefixes (RTX, GTX, RX).
    Examples:
        'NVIDIA GeForce RTX 3060' -> '3060'
        'NVIDIA GeForce RTX 4090 Ti' -> '4090'
        'AMD Radeon RX 7900 XTX' -> '7900'
        'NVIDIA A100-SXM4-40GB' -> 'A100'
    """
    if not value:
        return value

    # Try to extract model number pattern (e.g., RTX 3060, RX 7900, Arc A770)
    match = re.search(r'(?:RTX|GTX|RX|Titan|V100|H100)\s*(\d{3,4})', value, re.IGNORECASE)
    if match:
        return match.group(1)
    # Handle Arc models: "Arc A770" -> "770"
    match = re.search(r'Arc\s+[A-Z]?(\d{3,4})', value, re.IGNORECASE)
    if match:
        return match.group(1)
    # Handle letter-prefix models like A100, H100, B100
    match = re.search(r'\b([A-Z])(\d{3,4})\b', value, re.IGNORECASE)
    if match and match.group(0).lower() not in ('rtx', 'gtx', 'rx', 'arc', 'titan'):
        return match.group(0).upper()

    # Fallback: strip vendor prefixes and return cleaned name
    cleaned = gpu_model_name(value)
    # Try to extract any remaining number
    num_match = re.search(r'(\d{3,4})', cleaned)
    if num_match:
        return num_match.group(1)

    return cleaned


@register.filter
def gpu_compact_summary_json(snapshot):
    """Build compact GPU model summary from LatestSnapshot JSON fields.

    Works with the denormalized GPU data stored in LatestSnapshot
    instead of querying GPUMetric timeseries table.

    Examples:
        8x same model          -> "3060×8"
        4x same + 4x other     -> "5080×4 + ..."
        single card            -> "3060"
        no GPUs                -> "—"
    """
    if not snapshot or not snapshot.gpu_count:
        return "—"

    from collections import OrderedDict
    model_counts = OrderedDict()
    for model in snapshot.gpu_models_json:
        short = gpu_model_short(model) if model else "?"
        model_counts[short] = model_counts.get(short, 0) + 1

    sorted_models = sorted(model_counts.items(), key=lambda x: x[1], reverse=True)

    if len(sorted_models) == 1:
        model, count = sorted_models[0]
        return f"{model}×{count}" if count > 1 else model

    top_model, top_count = sorted_models[0]
    if top_count > 1:
        return f"{top_model}×{top_count} + ..."
    return f"{top_model} + ..."


@register.simple_tag
def gpu_temp_cell_json(snapshot):
    """Render color-coded GPU temperature values from LatestSnapshot JSON.

    Each value gets the text-{color}-400 class from Tailwind.
    The bare color name (red/orange/yellow/green/gray) is the filter output.
    Thresholds are centralized in DEFAULT_THRESHOLDS["gpu_temp"].
    """
    return _render_tier_cell(snapshot, "gpu_temps_json", "gpu_temp", "text-gray-400")


@register.simple_tag
def gpu_util_cell_json(snapshot):
    """Render color-coded GPU utilization values from LatestSnapshot JSON.

    Thresholds from DEFAULT_THRESHOLDS["gpu_util"] (inverted: high = good).
    """
    return _render_tier_cell(snapshot, "gpu_utils_json", "gpu_util", "text-gray-400")


@register.simple_tag
def gpu_fan_cell_json(snapshot):
    """Render color-coded GPU fan speed values from LatestSnapshot JSON.

    Thresholds from DEFAULT_THRESHOLDS["gpu_fan"].
    """
    return _render_tier_cell(snapshot, "gpu_fans_json", "gpu_fan", "text-gray-400")


def _render_tier_cell(snapshot, json_field, threshold_name, no_data_class):
    """Helper: render a multi-GPU cell with tier-based coloring.

    Used by the gpu_*_cell_json simple_tags. Each value in the JSON
    array becomes a `<span class="text-{color}-400">value</span>`.
    Missing values get the no_data_class (e.g. "text-gray-400").

    Args:
        snapshot: LatestSnapshot instance.
        json_field: Name of the JSON list field (e.g. 'gpu_temps_json').
        threshold_name: Key in DEFAULT_THRESHOLDS to look up.
        no_data_class: Full Tailwind class for missing values.
    """
    thresholds = DEFAULT_THRESHOLDS[threshold_name]
    values = getattr(snapshot, json_field, None) if snapshot else None
    if not values:
        return mark_safe(f'<span class="{no_data_class}">—</span>')

    parts = []
    for value in values:
        if value is None:
            parts.append(f'<span class="{no_data_class}">—</span>')
        else:
            color = _resolve_color(value, thresholds)
            if not color:
                # Threshold returned None (e.g. "no color override" spec)
                # Render as plain text, no color class
                parts.append(f'<span>{_format_one(value)}</span>')
            else:
                # Compose the Tailwind class. The tier system returns
                # bare color names (red, yellow, etc.); templates compose
                # them as `text-X-400` (Tailwind 400-series is the dark-mode
                # shade that passes WCAG AA against the gray-800 card).
                parts.append(f'<span class="text-{color}-400">{_format_one(value)}</span>')
    return mark_safe(GRM_MULTI_VALUE_SEPARATOR.join(parts))


def _format_one(value):
    """Format a single value for the multi-GPU cell.

    The gpu_*_cell_json simple_tags historically rendered values as
    ".0f" (no decimals). Keep that behavior for consistency.
    """
    try:
        return f"{float(value):.0f}"
    except (ValueError, TypeError):
        return "—"


@register.filter
def time_since(seconds):
    """Convert seconds to human-readable uptime string.

    Examples:
        3600 -> '1h 0m'
        86400 -> '1d 0h'
        1778196 -> '20d 15h 39m'
        0 -> '0s'
        None -> '—'
    """
    if seconds is None:
        return '—'
    try:
        seconds = int(seconds)
    except (ValueError, TypeError):
        return '—'
    if seconds <= 0:
        return f'0{_SECONDS}'
    td = timedelta(seconds=seconds)
    days = td.days
    hours, remainder = divmod(td.seconds, 3600)
    minutes, _rem = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f'{days}{_DAYS}')
    if hours:
        parts.append(f'{hours}{_HOURS}')
    if minutes and not days:
        parts.append(f'{minutes}{_MINUTES}')
    if not parts:
        parts.append(f'0{_SECONDS}')
    return ' '.join(str(part) for part in parts)


@register.filter
def last_seen_short(value):
    """Format a datetime as a short relative time string.

    Units come from the active locale so all languages keep the compact
    shape (e.g. "2d, 3h") instead of falling back to `timesince()` prose.
    """
    if not value:
        return _('Never')
    from datetime import datetime, timezone
    try:
        now = datetime.now(timezone.utc)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        diff_s = int((now - value).total_seconds())
    except Exception:
        return '—'
    if diff_s < 0:
        diff_s = 0
    if diff_s < 60:
        return f'{diff_s}{_SECONDS}'
    if diff_s >= 7 * 86400:
        return f'{diff_s // 86400}{_DAYS}'
    days, rem = divmod(diff_s, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f'{days}{_DAYS}')
    if hours:
        parts.append(f'{hours}{_HOURS}')
    if minutes and not days:
        parts.append(f'{minutes}{_MINUTES}')
    return ', '.join(str(part) for part in parts) if parts else f'0{_SECONDS}'


@register.filter
def format_iops(value):
    """Format IOPS value with k/M suffix for readability."""
    if value is None:
        return '—'
    try:
        value = int(value)
    except (ValueError, TypeError):
        return '—'
    if value >= 1_000_000:
        return f'{number_format(value / 1_000_000, 1)}M'
    elif value >= 1_000:
        return f'{number_format(value / 1_000, 1)}k'
    return number_format(value, 0)


@register.filter
def format_throughput_mb(value):
    """Format bytes/s value as MB/s with 1 decimal."""
    if value is None:
        return '—'
    try:
        return number_format(float(value) / (1024 * 1024), 1)
    except (ValueError, TypeError):
        return '—'


@register.filter
def kbs_to_mbs(value):
    """Format a KB/s throughput value as MB/s with 1 decimal.

    NVML nvmlDeviceGetPcieThroughput reports KB/s (not bytes/s): 1 MB/s =
    1024 KB/s. x1024 converts to bytes/s, which format_throughput_mb divides
    by 1024^2 — net effect is exactly /1024. Reuses the existing formatter so
    PCIe (KB/s) and disk (bytes/s) throughputs print identically.

    Note: number_format truncates rather than rounds, so anything below
    1024 KB/s prints as 0.0 MB/s.
    """
    if value is None:
        return '—'
    try:
        return format_throughput_mb(float(value) * 1024)
    except (ValueError, TypeError):
        return '—'


@register.filter
def max_disk_util(values):
    """Return the maximum utilization value from a list of disk utilization percentages.

    Used in fleet overview to show the highest disk utilization across all disks.
    Returns 0 if the list is empty or contains only None values.
    Example: [45.2, None, 12.1] -> 45.2
    """
    if not values:
        return 0
    try:
        valid = [float(v) for v in values if v is not None]
        return max(valid) if valid else 0
    except (ValueError, TypeError):
        return 0


@register.filter
def format_bytes_total(value):
    """Format cumulative bytes as human-readable size (GB/TB).

    Examples:
        37688539648 -> '35.1 GB'
        1614605331456 -> '1.5 TB'
        None -> '—'
    """
    if value is None:
        return '—'
    try:
        value = float(value)
    except (ValueError, TypeError):
        return '—'
    if value >= 1_000_000_000_000:
        return f'{number_format(value / 1_000_000_000_000, 1)} TB'
    elif value >= 1_000_000_000:
        return f'{number_format(value / 1_000_000_000, 1)} GB'
    elif value >= 1_000_000:
        return f'{number_format(value / 1_000_000, 1)} MB'
    elif value >= 1_000:
        return f'{number_format(value / 1_000, 1)} KB'
    return f'{number_format(value, 0)} B'


@register.filter
def multiply(value, arg):
    """Multiply value by arg. Usage: {{ value|multiply:arg }}"""
    try:
        return float(value) * float(arg)
    except (ValueError, TypeError):
        return 0


@register.filter
def divide(value, arg):
    """Divide value by arg. Usage: {{ value|divide:arg }}"""
    try:
        divisor = float(arg)
        if divisor == 0:
            return 0
        return float(value) / divisor
    except (ValueError, TypeError):
        return 0


@register.filter
def filter_running(containers):
    """Return only running containers from a list of container dicts.
    
    Usage: {% for c in docker_metrics|filter_running %}
    """
    if not containers:
        return []
    return [c for c in containers if c.get('status') == 'running']


@register.filter
def trim(value):
    """Strip leading and trailing whitespace from a string.

    Usage: {% if line|trim %}...{% endif %}
    """
    if value is None:
        return ''
    return value.strip()


# =====================================================================
# 5-tier color threshold system (Phase 0.3, simplified in 0.5)
# ---------------------------------------------------------------------
#
# The fleet table, live metrics cards, and chart legends all need to
# color a value (CPU temp, GPU temp, disk util, etc.) based on
# thresholds. The previous inline chains were repeated 14+ times with
# inconsistent thresholds and required editing 14 places to retune
# one threshold.
#
# This module centralizes the thresholds in DEFAULT_THRESHOLDS below.
# The tier_text / tier_fill filters return the full Tailwind class
# (e.g. 'text-red-400'); templates use them directly:
#
#   {% color_tier_thresholds "cpu_temp" as ct %}
#   <span class="{{ snapshot.cpu_temp_c|tier_text:ct }}">
#
# Each spec is a list of (min_value, color_name) tuples, highest
# first. First match wins. The last entry should be (None, color) to
# set a default, or (None, None) for "no color override" (the cell
# stays uncolored for very low values).

# Built-in threshold specs. Add new specs here when you need a new
# metric; do NOT inline the thresholds in templates.
DEFAULT_THRESHOLDS = {
    # CPU temperature (Celsius) — same in fleet table and live metrics
    "cpu_temp": [
        (85, "red"),
        (70, "yellow"),
        (None, "green"),  # default for values below the lowest threshold
    ],
    # GPU temperature (Celsius) — slightly tighter thresholds than CPU
    "gpu_temp": [
        (80, "red"),
        (70, "yellow"),
        (None, "green"),
    ],
    # CPU utilization (%) — 5-tier matching disk util
    "cpu_util": [
        (80, "red"),
        (60, "orange"),
        (40, "yellow"),
        (20, "green"),
        (None, "gray"),
    ],
    # GPU utilization (%) — INVERTED (high = good for miners)
    # Miners want to see their GPUs working hard. The threshold of 90%
    # was too high (real mining rigs run at 80-95% most of the time and
    # would all show as "gray" = "no info"). Use a 4-tier scale:
    #   >=90 green: fully maxed (good)
    #   >=70 yellow: busy (good)
    #   >=40 blue:   moderate (acceptable)
    #   <40  gray:   idle (underutilized)
    # This gives 80% util a clear "yellow/busy" indicator rather than
    # making it look like the color coding was broken.
    "gpu_util": [
        (90, "green"),
        (70, "yellow"),
        (40, "blue"),
        (None, "gray"),
    ],
    # GPU fan speed (%)
    "gpu_fan": [
        (80, "red"),
        (60, "yellow"),
        (None, "gray"),
    ],
    # Memory usage (%)
    "mem_pct": [
        (85, "red"),
        (70, "yellow"),
        (None, "blue"),
    ],
    # Storage usage (%)
    "storage_pct": [
        (90, "red"),
        (75, "yellow"),
        (None, "blue"),
    ],
    # Disk utilization (%) — 5-tier like cpu_util
    "disk_util": [
        (80, "red"),
        (60, "orange"),
        (40, "yellow"),
        (20, "green"),
        (None, "gray"),
    ],
    # Top-process CPU % (in process list — lower thresholds since each
    # process can use a lot)
    "process_cpu": [
        (50, "red"),
        (20, "yellow"),
        (None, None),  # no color (default text)
    ],
    # Top-process memory %
    "process_mem": [
        (10, "red"),
        (5, "yellow"),
        (None, None),
    ],
}


@register.simple_tag
def color_tier_thresholds(name, varname=None):
    """Define a named threshold spec as a context variable.

    Usage:
        {% color_tier_thresholds "cpu_temp" as cpu_temp_thresholds %}
        <span class="{{ val|tier_text:cpu_temp_thresholds }}">

    Or, to set in the context and not assign to a variable:
        {% color_tier_thresholds "cpu_temp" %}

    The `name` must be a key in DEFAULT_THRESHOLDS. Custom specs can
    be added by extending DEFAULT_THRESHOLDS (in a settings module or
    in a tests file).

    Returns the spec list so the simple_tag form can be assigned to
    a variable via `as`.
    """
    if name not in DEFAULT_THRESHOLDS:
        raise KeyError(
            f"Unknown threshold spec '{name}'. Known specs: "
            f"{', '.join(sorted(DEFAULT_THRESHOLDS.keys()))}. "
            f"Add the spec to DEFAULT_THRESHOLDS in "
            f"dashboard/templatetags/gpu_filters.py."
        )
    return DEFAULT_THRESHOLDS[name]


def _resolve_color(value, thresholds):
    """Apply a threshold spec to a numeric value.

    `thresholds` is a list of (min_value, color_name) pairs, highest
    first. The first pair where `min_value` is None OR `value > min_value`
    determines the returned color. If `color_name` is None, the function
    returns None (signaling "no color override").

    Returns None if the value can't be coerced to a number (NaN-like
    inputs). The caller decides what to do with None — typically
    substitute a default color like 'gray'.
    """
    if thresholds is None:
        return None
    if value is None:
        return None
    try:
        v = float(value)
    except (ValueError, TypeError):
        return None
    for min_value, color in thresholds:
        if min_value is None:
            # Default color (must be last entry)
            return color
        if v > min_value:
            return color
    # If we get here, all thresholds had a non-None min_value but none
    # matched (shouldn't happen if DEFAULT_THRESHOLDS is well-formed).
    # Return the last color as a safe fallback.
    return thresholds[-1][1]


@register.filter(name="tier_text")
def tier_text(value, thresholds):
    """Convenience filter: return the full Tailwind class.

    Use this when you don't need to compose the class with others:
        <span class="{{ x|tier_text:cpu_temp_thresholds }}">

    Returns 'text-{color}-400' (Tailwind 400-series) for matching
    thresholds, or the empty string '' if the spec says "no color
    override" (e.g. low process CPU usage). Returns '' on bad input
    too (no class = no style).

    The 400 shade was chosen because it has WCAG AA contrast against
    the gray-800 card background (#1f2937) for all colors we use.
    """
    color = _resolve_color(value, thresholds)
    if not color:
        return ""
    return f"text-{color}-400"


@register.filter
def subtract(value, arg):
    try:
        return float(value) - float(arg)
    except (TypeError, ValueError):
        return value

@register.filter
def cpu_temp_bar_width(value):
    """Calculate temperature bar width percentage with 20-100°C clamping.

    Maps 20°C -> 0%, 100°C -> 100%, linear interpolation in between.
    Below 20°C -> 0%, Above 100°C -> 100%.
    """
    if value is None:
        return 0
    try:
        temp = float(value)
        if temp <= 20:
            return 0
        elif temp >= 100:
            return 100
        else:
            # Linear interpolation: (temp - 20) / (100 - 20) * 100
            return round((temp - 20) * 100 / 80)
    except (TypeError, ValueError):
        return 0


@register.filter
def cpu_freq_bar_width(current_mhz, snapshot):
    """Calculate CPU frequency bar width percentage using min/max from snapshot.

    Uses snapshot.cpu_freq_min_mhz and snapshot.cpu_freq_max_mhz as the range.
    If min/max not available or invalid (<=0), returns 50% as neutral fallback.
    """
    if current_mhz is None:
        return 0
    try:
        current = float(current_mhz)
        min_mhz = getattr(snapshot, 'cpu_freq_min_mhz', None)
        max_mhz = getattr(snapshot, 'cpu_freq_max_mhz', None)

        # Check for None or invalid (<=0) values
        if min_mhz is None or max_mhz is None:
            return 50  # Neutral fallback when range unknown

        min_val = float(min_mhz)
        max_val = float(max_mhz)

        # Handle case where min/max are 0 or invalid (psutil sometimes returns 0.0)
        if min_val <= 0 or max_val <= 0 or max_val <= min_val:
            return 50  # Avoid division by zero or invalid range

        # Clamp current to min/max range
        if current <= min_val:
            return 0
        elif current >= max_val:
            return 100
        else:
            # Linear interpolation within the min/max range
            return round((current - min_val) * 100 / (max_val - min_val))
    except (TypeError, ValueError, AttributeError):
        return 0


@register.filter
def subtract(value, arg):
    try:
        return float(value) - float(arg)
    except (TypeError, ValueError):
        return value

@register.filter
def tier_fill(value, thresholds):
    """Convenience filter: return the full Tailwind bg-{color}-400 class.

    Use this for progress bar fills:
        <div class="grm-progress">
          <div class="{{ x|tier_fill:cpu_util_thresholds }}"
               style="width: {{ x }}%"></div>
        </div>

    Returns 'bg-{color}-400' (Tailwind 400-series) for matching
    thresholds, or the empty string '' for "no color override".

    Note: progress bar fills
    typically have a default color (e.g. 'gray' for "no data"), so the
    spec should not return None for default unless the caller wants an
    invisible fill.
    """
    color = _resolve_color(value, thresholds)
    if not color:
        return ""
    return f"bg-{color}-400"


@register.filter
def dict_values_sum(dict_obj, key):
    """Sum a specific key across all dict values.
    
    Usage: {{ my_dict|dict_values_sum:"rows" }}
    """
    if not dict_obj:
        return 0
    total = 0
    for v in dict_obj.values():
        if isinstance(v, dict) and key in v:
            total += v[key] or 0
    return total
