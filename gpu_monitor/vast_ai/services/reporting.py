from decimal import Decimal, InvalidOperation


def to_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def normalize_disk_bw_mbps_to_mbps(value_mbps):
    """Return disk bandwidth in MB/s. Handles KB/s, MB/s, and GB/s input."""
    d = to_decimal(value_mbps)
    if d is None:
        return None
    # Heuristic based on magnitude:
    # - If value >= 100,000: assume KB/s (e.g., 1,143,962 KB/s = 1,143.962 MB/s)
    # - If value >= 10: assume MB/s (e.g., 1,144 MB/s = 1,144 MB/s)
    # - If value < 10: assume GB/s (e.g., 1.1 GB/s = 1,100 MB/s)
    if d >= 100000:
        return d / 1000  # KB/s -> MB/s
    elif d >= 10:
        return d  # Already MB/s
    else:
        return d * 1000  # GB/s -> MB/s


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


def normalize_memory_mb_to_gb(value_mb):
    """Convert memory from MB to GB. Handles both MB (large values) and GB (small values)."""
    d = to_decimal(value_mb)
    if d is None:
        return None
    # Heuristic: if value >= 10000, assume MB (e.g., 24576 MB = 24.6 GB)
    # If value < 1000, assume already GB (e.g., 32.6 GB)
    if d >= 10000:
        return d / 1000
    return d


def normalize_bandwidth_mbps_to_gbps(value_mbps):
    """Convert memory bandwidth from MB/s to GB/s. Handles both MB/s and GB/s."""
    d = to_decimal(value_mbps)
    if d is None:
        return None
    # Heuristic: if value >= 100000, assume MB/s (e.g., 1008000 MB/s = 1008 GB/s)
    # If value < 1000, assume already GB/s (e.g., 1.5 GB/s)
    if d >= 100000:
        return d / 1000
    return d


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


def normalize_pcie_bw_mbps_to_gbps(value_mbps):
    """Convert PCIe bandwidth from MB/s to GB/s. Handles both MB/s and GB/s."""
    d = to_decimal(value_mbps)
    if d is None:
        return None
    # Heuristic: if value >= 1000, assume MB/s (e.g., 31508 MB/s = 31.5 GB/s)
    # If value < 100, assume already GB/s (e.g., 27 GB/s)
    if d >= 1000:
        return d / 1000
    return d


def normalize_disk_mb_to_gb(value_mb):
    """Convert disk space from MB to GB. Handles both MB and GB."""
    d = to_decimal(value_mb)
    if d is None:
        return None
    # Heuristic: if value >= 10000, assume MB (e.g., 2000000 MB = 2000 GB)
    # If value < 1000, assume already GB (e.g., 902 GB)
    if d >= 10000:
        return d / 1000
    return d


def normalize_disk_bw_mbps_to_mbps(value_mbps):
    """Return disk bandwidth in MB/s. Handles KB/s, MB/s, and GB/s input."""
    d = to_decimal(value_mbps)
    if d is None:
        return None
    # Heuristic based on magnitude:
    # - If value >= 100,000: assume KB/s (e.g., 1,143,962 KB/s = 1,143.962 MB/s)
    # - If value >= 10: assume MB/s (e.g., 1,144 MB/s = 1,144 MB/s)
    # - If value < 10: assume GB/s (e.g., 1.1 GB/s = 1,100 MB/s)
    if d >= 100000:
        return d / 1000  # KB/s -> MB/s
    elif d >= 10:
        return d  # Already MB/s
    else:
        return d * 1000  # GB/s -> MB/s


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


def extract_machine_list(payload):
    if not isinstance(payload, dict):
        raise ValueError("Machines payload must be an object.")
    records = payload.get("machines")
    if records is None:
        records = payload.get("results", [])
    if not isinstance(records, list):
        raise ValueError("Machines payload did not contain a list.")
    return [record for record in records if isinstance(record, dict)]


EARNING_COMPONENT_FIELDS = (
    "gpu_earn",
    "sto_earn",
    "bwu_earn",
    "bwd_earn",
)


def build_machine_earnings_index(earnings_payload, period_days):
    index = {}
    records = earnings_payload.get("per_machine", [])
    if not isinstance(records, list):
        return index

    for record in records:
        if not isinstance(record, dict):
            continue
        machine_id = record.get("machine_id", record.get("id"))
        if machine_id is None:
            continue

        known_values = []
        for field in EARNING_COMPONENT_FIELDS:
            value = to_decimal(record.get(field))
            if value is not None:
                known_values.append(value)

        # Do not turn an entirely absent set of components into zero revenue.
        if not known_values:
            continue

        total = sum(known_values, Decimal("0"))
        key = str(machine_id)
        if key in index:
            # Duplicate rows should be handled deliberately. For this API shape,
            # aggregate component totals rather than silently overwrite.
            index[key]["total"] += total
            index[key]["daily_average"] = (
                index[key]["total"] / Decimal(period_days)
            )
            index[key]["partial_components"] |= (
                len(known_values) != len(EARNING_COMPONENT_FIELDS)
            )
        else:
            index[key] = {
                "total": total,
                "daily_average": total / Decimal(period_days),
                "partial_components": (
                    len(known_values) != len(EARNING_COMPONENT_FIELDS)
                ),
            }

    return index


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
    """Extract per-day earnings data for Chart.js stacked bar chart."""
    per_day = earnings_payload.get("per_day", [])
    if not isinstance(per_day, list):
        return {"labels": [], "datasets": []}

    # Sort by day descending (newest first)
    per_day_sorted = sorted(
        [d for d in per_day if isinstance(d, dict)],
        key=lambda x: x.get("day", 0),
        reverse=True
    )

    if not per_day_sorted:
        return {"labels": [], "datasets": []}

    labels = []
    gpu_earn = []
    sto_earn = []
    bwu_earn = []
    bwd_earn = []

    for day_data in per_day_sorted:
        day = day_data.get("day")
        if day is None:
            continue
        labels.append(str(day))

        gpu = to_decimal(day_data.get("gpu_earn"))
        sto = to_decimal(day_data.get("sto_earn"))
        bwu = to_decimal(day_data.get("bwu_earn"))
        bwd = to_decimal(day_data.get("bwd_earn"))

        gpu_earn.append(float(gpu) if gpu is not None else 0)
        sto_earn.append(float(sto) if sto is not None else 0)
        bwu_earn.append(float(bwu) if bwu is not None else 0)
        bwd_earn.append(float(bwd) if bwd is not None else 0)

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
            "reliability_pct": to_decimal(machine.get("reliability2")) * 100 if machine.get("reliability2") is not None else None,
            "gpu_ram_gb": normalize_memory_mb_to_gb(machine.get("gpu_ram")),
            "total_flops_tflops": normalize_flops_to_tflops(machine.get("total_flops")),
            "gpu_mem_bw_gbps": normalize_bandwidth_mbps_to_gbps(machine.get("gpu_mem_bw")),
            "pcie_bw_gbps": normalize_pcie_bw_mbps_to_gbps(machine.get("pcie_bw")),
            "cpu_ram_gb": normalize_memory_mb_to_gb(machine.get("cpu_ram")),
            "disk_space_gb": normalize_disk_mb_to_gb(machine.get("disk_space")),
            "max_disk_space_gb": normalize_disk_mb_to_gb(machine.get("max_disk_space")),
            "avail_disk_space_gb": normalize_disk_mb_to_gb(machine.get("avail_disk_space")),
            "disk_bw_mbps": normalize_disk_bw_mbps_to_mbps(machine.get("disk_bw")),
            "alloc_disk_space_gb": normalize_disk_mb_to_gb(machine.get("alloc_disk_space")),
            "listed_bool": bool(machine.get("listed")),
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
    summary = earnings.get("summary", {})
    current = earnings.get("current", {})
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
        "username": user.get("username"),
    }

    return {
        "safe_user": safe_user,
        "machine_cards": machine_cards,
        "earnings_summary": {
            "total_gpu": to_decimal(summary.get("total_gpu")),
            "total_storage": to_decimal(summary.get("total_stor")),
            "total_bandwidth_up": to_decimal(summary.get("total_bwu")),
            "total_bandwidth_down": to_decimal(summary.get("total_bwd")),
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
