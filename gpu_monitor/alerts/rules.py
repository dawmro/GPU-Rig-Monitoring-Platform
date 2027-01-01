"""Fixed catalog of alert rules.

Every rule reads a ``LatestSnapshot`` column (or, for status rules, ``Rig.status``);
the evaluator only iterates what the extractor returns. Each extractor yields
``(subject, value)`` pairs, where subject is ``''`` for a rig-level value,
``gpu:<index>`` for a GPU, or ``disk:<device>`` for a disk.

Labels and descriptions are English msgids — translated at display/render time with
gettext, never at import time.
"""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Threshold:
    default: float
    min: float
    max: float
    unit: str
    clear_margin: float


@dataclass(frozen=True)
class RuleSpec:
    key: str
    label: str
    description: str
    group: str
    default_enabled: bool
    threshold: 'Threshold | None'
    duration_s: int
    is_status: bool = False
    extract: 'Callable | None' = None


# Display grouping for the Profile page (key, English msgid label)
GROUPS = [
    ('status', 'Rig status'),
    ('gpu', 'GPU'),
    ('cpu_memory', 'CPU and memory'),
    ('storage', 'Disk'),
]


def _gpu_temps(snapshot):
    return [
        (f'gpu:{index}', value)
        for index, value in enumerate(snapshot.gpu_temps_json or [])
        if value is not None
    ]


def _cpu_temp(snapshot):
    if snapshot.cpu_temp_c is None:
        return []
    return [('', snapshot.cpu_temp_c)]


def _storage_usage(snapshot):
    devices = snapshot.storage_devices_json or []
    percentages = snapshot.storage_usage_pcts_json or []
    return [
        (f'disk:{device}', pct)
        for device, pct in zip(devices, percentages)
        if pct is not None
    ]


def _gpu_fans(snapshot):
    return [
        (f'gpu:{index}', value)
        for index, value in enumerate(snapshot.gpu_fans_json or [])
        if value is not None
    ]


def _swap_usage(snapshot):
    used = snapshot.swap_used_bytes
    total = snapshot.swap_total_bytes
    if used is None or not total:
        return []
    return [('', used / total * 100)]


def _memory_usage(snapshot):
    used = snapshot.mem_used_bytes
    total = snapshot.mem_total_bytes
    if used is None or not total:
        return []
    return [('', used / total * 100)]


_SPECS = [
    RuleSpec(
        key='rig_offline',
        label='Rig offline',
        description='Rig stopped reporting: offline after 10 minutes without a heartbeat.',
        group='status',
        default_enabled=True,
        threshold=None,
        duration_s=0,
        is_status=True,
    ),
    RuleSpec(
        key='rig_recovered',
        label='Rig back online',
        description='Send a recovery email when a rig that was reported offline reports again.',
        group='status',
        default_enabled=True,
        threshold=None,
        duration_s=0,
        is_status=True,
    ),
    RuleSpec(
        key='gpu_temp',
        label='GPU temperature',
        description='Any GPU reaches the threshold temperature.',
        group='gpu',
        default_enabled=False,
        threshold=Threshold(default=85.0, min=50.0, max=110.0, unit='°C', clear_margin=5.0),
        duration_s=300,
        extract=_gpu_temps,
    ),
    RuleSpec(
        key='gpu_fan',
        label='GPU fan',
        description='Any GPU fan speed reaches the threshold.',
        group='gpu',
        default_enabled=False,
        threshold=Threshold(default=80.0, min=40.0, max=100.0, unit='%', clear_margin=10.0),
        duration_s=300,
        extract=_gpu_fans,
    ),
    RuleSpec(
        key='cpu_temp',
        label='CPU temperature',
        description='CPU temperature reaches the threshold.',
        group='cpu_memory',
        default_enabled=False,
        threshold=Threshold(default=85.0, min=50.0, max=110.0, unit='°C', clear_margin=5.0),
        duration_s=300,
        extract=_cpu_temp,
    ),
    RuleSpec(
        key='storage_usage',
        label='Disk usage',
        description='Any disk reaches the threshold usage.',
        group='storage',
        default_enabled=False,
        threshold=Threshold(default=90.0, min=50.0, max=100.0, unit='%', clear_margin=5.0),
        duration_s=300,
        extract=_storage_usage,
    ),
    RuleSpec(
        key='memory_usage',
        label='Memory usage',
        description='System memory reaches the threshold usage.',
        group='cpu_memory',
        default_enabled=False,
        threshold=Threshold(default=95.0, min=50.0, max=100.0, unit='%', clear_margin=5.0),
        duration_s=300,
        extract=_memory_usage,
    ),
    RuleSpec(
        key='swap_usage',
        label='Swap usage',
        description='System swap usage reaches the threshold usage.',
        group='cpu_memory',
        default_enabled=False,
        threshold=Threshold(default=80.0, min=30.0, max=100.0, unit='%', clear_margin=10.0),
        duration_s=300,
        extract=_swap_usage,
    ),
]

# Insertion order is the Profile display order.
RULES: dict[str, RuleSpec] = {spec.key: spec for spec in _SPECS}


def effective_threshold(spec: RuleSpec, rule_row=None) -> float:
    """Threshold in effect: the user's saved value, else the catalog default."""
    if spec.threshold is None:
        return 0.0
    if rule_row is not None and rule_row.threshold is not None:
        return rule_row.threshold
    return spec.threshold.default


def effective_enabled(spec: RuleSpec, rule_row=None) -> bool:
    """Whether the rule runs for this user: saved choice, else catalog default."""
    if rule_row is not None:
        return rule_row.is_enabled
    return spec.default_enabled


def split_subject(subject: str):
    """Split a subject key into ``(kind, value)`` for display.

    ``''`` -> ``(None, '')``; ``'gpu:0'`` -> ``('gpu', '0')``;
    ``'disk:/dev/sda'`` -> ``('disk', '/dev/sda')``.
    """
    if not subject:
        return None, ''
    kind, _, value = subject.partition(':')
    return kind, value