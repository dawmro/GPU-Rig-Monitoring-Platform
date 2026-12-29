from decimal import Decimal, InvalidOperation
from datetime import date, timedelta


EPOCH_DATE = date(1970, 1, 1)


def normalize_epoch_day(value):
    """
    Convert a number of days since 1970-01-01 into a date.

    Returns:
        datetime.date or None if the input is invalid.
    """
    day_index = to_decimal(value)

    if day_index is None or day_index != day_index.to_integral_value():
        return None

    try:
        return EPOCH_DATE + timedelta(days=int(day_index))
    except (ValueError, OverflowError):
        return None


def to_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def normalize_timestamp(value):
    """Convert Unix timestamp to ISO format string."""
    d = to_decimal(value)
    if d is None:
        return None
    try:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(int(d), tz=timezone.utc).strftime("%H:%M %d/%m/%Y")
    except (ValueError, OSError, OverflowError):
        return None


def normalize_mb_to_gb(value_mb):
    """Convert memory from MB to GB."""
    d = to_decimal(value_mb)

    if d is None:
        return None

    # Decimal MB-to-GB conversion, consistent with Vast.ai's CLI display.
    return d / Decimal("1000")


def normalize_flops_to_tflops(value_flops):
    """Convert FLOPS to TFLOPS. Handles both FLOPS and TFLOPS."""
    d = to_decimal(value_flops)
    if d is None:
        return None
    # Heuristic: if value >= 1e12 (1 trillion), assume FLOPS
    # If value < 1000, assume already TFLOPS
    if d >= 1000000000000:
        return d / 1000000000000
    return d


# Fields that make up the historical machine total. `sla_earn` is shown in the
# per-machine breakdown but is not part of this sum: the account-level earnings
# summary has no SLA component, so including it would break comparability.
CORE_EARNING_FIELDS = (
    "gpu_earn",
    "sto_earn",
    "bwu_earn",
    "bwd_earn",
)
EARNING_COMPONENT_FIELDS = CORE_EARNING_FIELDS + ("sla_earn",)

# (key, API field, English label, Tailwind colour class) in display order.
# Colours reuse the dashboard palette: GPU blue, storage green, bandwidth
# up/down yellow/red (as in the earnings chart), SLA purple.
EARNINGS_BREAKDOWN_SPEC = (
    ("gpu", "gpu_earn", "GPU Earnings", "text-blue-400"),
    ("storage", "sto_earn", "Storage Earnings", "text-green-400"),
    ("bw_up", "bwu_earn", "Bandwidth Up Earnings", "text-yellow-400"),
    ("bw_down", "bwd_earn", "Bandwidth Down Earnings", "text-red-400"),
    ("sla", "sla_earn", "SLA Earnings", "text-purple-400"),
)


def build_machine_earnings_index(earnings_payload, period_days):
    index = {}
    records = earnings_payload.get("per_machine", [])
    if not isinstance(records, list):
        return index

    days = Decimal(period_days)

    for record in records:
        if not isinstance(record, dict):
            continue
        machine_id = record.get("machine_id", record.get("id"))
        if machine_id is None:
            continue

        components = {}
        for field in EARNING_COMPONENT_FIELDS:
            value = to_decimal(record.get(field))
            if value is not None:
                components[field] = value

        # Do not turn an entirely absent set of components into zero revenue.
        if not components:
            continue

        core_known = [
            components[field]
            for field in CORE_EARNING_FIELDS
            if field in components
        ]
        total = sum(core_known, Decimal("0"))
        partial = len(core_known) != len(CORE_EARNING_FIELDS)

        key = str(machine_id)
        entry = index.get(key)
        if entry is None:
            entry = {
                "total": Decimal("0"),
                "daily_average": Decimal("0"),
                "partial_components": False,
                "components": {},
                "component_daily_average": {},
            }
            index[key] = entry

        # Duplicate machine rows are aggregated component-wise rather than
        # silently overwriting earlier data.
        entry["total"] += total
        entry["daily_average"] = entry["total"] / days
        entry["partial_components"] |= partial

        for field, value in components.items():
            component_total = entry["components"].get(field, Decimal("0")) + value
            entry["components"][field] = component_total
            entry["component_daily_average"][field] = component_total / days

    return index


def build_earnings_breakdown(earnings_info):
    """Build the ordered, colour-coded per-machine earnings breakdown rows."""
    components = earnings_info.get("components", {})
    daily = earnings_info.get("component_daily_average", {})

    return [
        {
            "key": key,
            "value": daily.get(field),
            "total": components.get(field),
            "color": color,
            "label": label,
        }
        for key, field, label, color in EARNINGS_BREAKDOWN_SPEC
    ]


SENSITIVE_KEY_FRAGMENTS = {
    "token", "api_key", "authorization", "password", "secret",
    "ssh_key", "sid", "cookie", "credential", "private_key",
}


def sanitize_machine_payload(machine: dict) -> dict:
    """Remove sensitive keys from a machine payload for safe display."""
    if not isinstance(machine, dict):
        return {}
    sanitized = {}
    for key, value in machine.items():
        if any(frag in key.lower() for frag in SENSITIVE_KEY_FRAGMENTS):
            sanitized[key] = "***REDACTED***"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_machine_payload(value)
        elif isinstance(value, list):
            sanitized[key] = [
                sanitize_machine_payload(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            sanitized[key] = value
    return sanitized


def build_earnings_chart_data(earnings_payload):
    """Build per-day earnings data for the Chart.js stacked bar chart."""

    per_day = earnings_payload.get("per_day", [])

    if not isinstance(per_day, list):
        per_day = []

    # Convert day indexes into date objects.
    # Invalid records and invalid dates are ignored.
    dated_records = []

    for record in per_day:
        if not isinstance(record, dict):
            continue

        day_date = normalize_epoch_day(record.get("day"))

        if day_date is None:
            continue

        dated_records.append((day_date, record))

    # Sort newest first.
    dated_records.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    labels = []
    gpu_earn = []
    sto_earn = []
    bwu_earn = []
    bwd_earn = []

    for day_date, day_data in dated_records:

        # Format date as DD-MM-YYYY.
        labels.append(day_date.strftime("%d-%m-%Y"))

        gpu = to_decimal(day_data.get("gpu_earn"))
        sto = to_decimal(day_data.get("sto_earn"))
        bwu = to_decimal(day_data.get("bwu_earn"))
        bwd = to_decimal(day_data.get("bwd_earn"))

        gpu_earn.append(float(gpu) if gpu is not None else 0)
        sto_earn.append(float(sto) if sto is not None else 0)
        bwu_earn.append(float(bwu) if bwu is not None else 0)
        bwd_earn.append(float(bwd) if bwd is not None else 0)

    # Always return exactly four datasets, including when there is no data.
    return {
        "labels": labels,
        "datasets": [
            {
                "label": "GPU Earnings",
                "data": gpu_earn,
                "backgroundColor": "rgba(59, 130, 246, 0.8)",
                "borderColor": "#3b82f6",
                "borderWidth": 1,
            },
            {
                "label": "Storage Earnings",
                "data": sto_earn,
                "backgroundColor": "rgba(34, 197, 94, 0.8)",
                "borderColor": "#22c55e",
                "borderWidth": 1,
            },
            {
                "label": "Bandwidth Up Earnings",
                "data": bwu_earn,
                "backgroundColor": "rgba(245, 158, 11, 0.8)",
                "borderColor": "#f59e0b",
                "borderWidth": 1,
            },
            {
                "label": "Bandwidth Down Earnings",
                "data": bwd_earn,
                "backgroundColor": "rgba(239, 68, 68, 0.8)",
                "borderColor": "#ef4444",
                "borderWidth": 1,
            },
        ],
    }
    

def is_machine_verified(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {
        "verified",
        "true",
        "yes",
        "1",
    }
    
    
def is_machine_listed(value):
    if isinstance(value, bool):
        return value

    if isinstance(value, (int, Decimal)):
        return value != 0

    return str(value or "").strip().lower() in {
        "true",
        "yes",
        "1",
        "listed",
    }


def build_report_context(payloads: dict, period_days: int = 30) -> dict:
    """Build complete template context for the Vast.ai report page."""
    user = payloads.get("user", {})
    earnings = payloads.get("earnings", {})
    invoices = payloads.get("invoices", {})
    machines = payloads.get("machines", [])

    # Machine earnings index
    earnings_index = build_machine_earnings_index(earnings, period_days)

    # Build machine cards with earnings data
    machine_cards = []
    for machine in machines:
        if not isinstance(machine, dict):
            continue
        machine_id = str(machine.get("id", machine.get("machine_id", "")))
        sanitized = sanitize_machine_payload(machine)

        earnings_info = earnings_index.get(machine_id, {})
        historical_daily_avg = earnings_info.get("daily_average")
        historical_total = earnings_info.get("total")
        partial_components = earnings_info.get("partial_components", False)

        machine_cards.append({
            "raw": sanitized,
            "machine_id": machine_id,
            "earn_hour": to_decimal(machine.get("earn_hour")),
            "earn_day": to_decimal(machine.get("earn_day")),
            "historical_daily_average": historical_daily_avg,
            "historical_total": historical_total,
            "partial_components": partial_components,
            "earnings_breakdown": (
                build_earnings_breakdown(earnings_info) if earnings_info else []
            ),
            "reliability_pct": to_decimal(machine.get("reliability2")) * Decimal("100") if to_decimal(machine.get("reliability2")) is not None else None,
            "gpu_ram_gb": normalize_mb_to_gb(machine.get("gpu_ram")),
            "cpu_ram_gb": normalize_mb_to_gb(machine.get("cpu_ram")),
            "gpu_mem_bw_gbps": to_decimal(machine.get("gpu_mem_bw")),
            "disk_space_gb": to_decimal(machine.get("disk_space")),
            "max_disk_space_gb": to_decimal(machine.get("max_disk_space")),
            "avail_disk_space_gb": to_decimal(machine.get("avail_disk_space")),
            "alloc_disk_space_gb": to_decimal(machine.get("alloc_disk_space")),
            "disk_bw_mbps": to_decimal(machine.get("disk_bw")),
            "pcie_bw_gbps": to_decimal(machine.get("pcie_bw")),
            "total_flops_tflops": normalize_flops_to_tflops(machine.get("total_flops")),
            "listed_bool": is_machine_listed(machine.get("listed")),
            "verified_bool": is_machine_verified(machine.get("verification")),
            "end_date_str": normalize_timestamp(machine.get("end_date")),
            "client_end_date_str": normalize_timestamp(machine.get("client_end_date")),
            "current_rentals_running_on_demand": to_decimal(machine.get("current_rentals_running_on_demand")),
            "current_rentals_reserved": to_decimal(machine.get("current_rentals_reserved")),
            "current_rentals_resident": to_decimal(machine.get("current_rentals_resident")),
            "current_rentals_running": to_decimal(machine.get("current_rentals_running")),
            "current_rentals_on_demand": to_decimal(machine.get("current_rentals_on_demand")),
            "listed_gpu_cost": to_decimal(machine.get("listed_gpu_cost")),
            "listed_storage_cost": to_decimal(machine.get("listed_storage_cost")),
            "listed_inet_up_cost": to_decimal(machine.get("listed_inet_up_cost")),
            "listed_inet_down_cost": to_decimal(machine.get("listed_inet_down_cost")),
            "listed_volume_cost": to_decimal(machine.get("listed_volume_cost")),
            "min_bid_price": to_decimal(machine.get("min_bid_price")),
        })

    # Global earnings summary
    summary = earnings.get("summary") or {}
    current = earnings.get("current") or {}

    def decimal_or_zero(value):
        result = to_decimal(value)
        return result if result is not None else Decimal("0")

    total_gpu = decimal_or_zero(summary.get("total_gpu"))
    total_storage = decimal_or_zero(summary.get("total_stor"))
    total_bandwidth_up = decimal_or_zero(summary.get("total_bwu"))
    total_bandwidth_down = decimal_or_zero(summary.get("total_bwd"))

    total_bandwidth = total_bandwidth_up + total_bandwidth_down

    total_earnings = (
        total_gpu
        + total_storage
        + total_bandwidth
    )
    per_day = earnings.get("per_day", [])

    # Invoice results (latest 3)
    invoice_results = invoices.get("results", []) if isinstance(invoices, dict) else []
    if not isinstance(invoice_results, list):
        invoice_results = []

    # Convert invoice timestamps to formatted date strings
    from datetime import datetime, timezone
    for invoice in invoice_results:
        # Convert start timestamp to Invoice Date
        start_ts = invoice.get("start")
        if start_ts is not None:
            try:
                invoice["invoice_date_str"] = datetime.fromtimestamp(float(start_ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
            except (ValueError, OSError, OverflowError, TypeError):
                invoice["invoice_date_str"] = "Invalid date"
        else:
            invoice["invoice_date_str"] = None
        
        # Convert end timestamp to Paid Date
        end_ts = invoice.get("end")
        if end_ts is not None:
            try:
                invoice["paid_date_str"] = datetime.fromtimestamp(float(end_ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
            except (ValueError, OSError, OverflowError, TypeError):
                invoice["paid_date_str"] = "Invalid date"
        else:
            invoice["paid_date_str"] = None

    # Safe user display (no ssh_key, sid)
    safe_user = {
        "id": user.get("id"),
        "email": user.get("email"),
        "balance": to_decimal(user.get("balance")),
        "key_id": user.get("key_id"),
        "username": user.get("username") or earnings.get("username"),
    }

    return {
        "safe_user": safe_user,
        "machine_cards": machine_cards,
        "earnings_summary": {
            "total_gpu": total_gpu,
            "total_storage": total_storage,
            "total_bandwidth_up": total_bandwidth_up,
            "total_bandwidth_down": total_bandwidth_down,
            "total_bandwidth": total_bandwidth,
            "total": total_earnings,
        },
        "earnings_current": {
            "balance": to_decimal(current.get("balance")),
            "service_fee": to_decimal(current.get("service_fee")),
            "total": to_decimal(current.get("total")),
            "credit": to_decimal(current.get("credit")),
        },
        "earnings_chart": build_earnings_chart_data(earnings),
        "invoice_results": invoice_results,
        "machine_count": len(machine_cards),
        "period_days": period_days,
    }
