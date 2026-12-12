"""Vast.ai API response fixtures for testing."""
import json


# Sample sparse machine (from handoff §13.4 - machine 158488)
SPARSE_MACHINE = {
    "id": 158488,
    "machine_id": 158488,
    "hostname": None,
    "geolocation": None,
    "public_ipaddr": "46.228.83.78",
    "num_gpus": 0,
    "gpu_name": None,
    "gpu_ram": None,
    "total_flops": None,
    "gpu_max_cur_temp": None,
    "gpu_lanes": None,
    "gpu_mem_bw": None,
    "bw_nvlink": None,
    "pci_gen": None,
    "pcie_bw": None,
    "cuda_max_good": None,
    "gpu_occupancy": "",
    "cpu_name": None,
    "cpu_ram": None,
    "cpu_cores": None,
    "cpu_arch": "amd64",
    "mobo_name": None,
    "disk_name": None,
    "disk_space": 0,
    "max_disk_space": None,
    "alloc_disk_space": 0,
    "avail_disk_space": None,
    "disk_bw": None,
    "volume_total_size": 0.0,
    "volume_rented_size": 0.0,
    "inet_up": 0.0,
    "inet_down": 0.0,
    "direct_port_count": None,
    "earn_hour": 0.0,
    "earn_day": 0.0,
    "listed": False,
    "verification": "unverified",
    "start_date": None,
    "end_date": None,
    "duration": None,
    "timeout": 1000000,
    "client_end_date": None,
    "listed_min_gpu_count": None,
    "listed_gpu_cost": None,
    "listed_storage_cost": None,
    "listed_volume_cost": None,
    "listed_inet_up_cost": None,
    "listed_inet_down_cost": None,
    "min_bid_price": None,
    "bid_gpu_cost": None,
    "credit_discount_max": None,
    "current_rentals_running": None,
    "current_rentals_running_on_demand": None,
    "current_rentals_reserved": None,
    "current_rentals_running_reserved": None,
    "current_rentals_resident": None,
    "current_rentals_on_demand": None,
    "clients": [],
    "reliability2": 0.9999925,
    "sla_reliability_claim": None,
    "sla_confidence": None,
    "num_reports": None,
    "num_recent_reports": None,
    "vm_error_level": 0,
    "vm_error_msg": None,
    "error_description": None,
    "machine_maintenance": None,
    "machine_notices": [],
    "machine_notice": None,
    "driver_version": None,
    "vms_enabled": False,
    "bid_image": None,
    "bid_image_args": None,
    "bid_image_args_str": None,
    "hosting_type": "cloud",
}

# Sample RTX 4090 machine
RTX_4090_MACHINE = {
    "id": 123456,
    "machine_id": 123456,
    "hostname": "gpu-rig-01",
    "geolocation": "US-CA",
    "public_ipaddr": "203.0.113.10",
    "num_gpus": 4,
    "gpu_name": "RTX 4090",
    "gpu_ram": 24576,
    "total_flops": 82580000000000,
    "gpu_max_cur_temp": 72,
    "gpu_lanes": 16,
    "gpu_mem_bw": 1008000,
    "bw_nvlink": 0,
    "pci_gen": 4,
    "pcie_bw": 31508,
    "cuda_max_good": 12.0,
    "gpu_occupancy": 85.5,
    "cpu_name": "AMD Ryzen 9 7950X",
    "cpu_ram": 131072,
    "cpu_cores": 32,
    "cpu_arch": "amd64",
    "mobo_name": "ASUS ROG Crosshair X670E",
    "disk_name": "Samsung 990 PRO 2TB",
    "disk_space": 2000000,
    "max_disk_space": 4000000,
    "alloc_disk_space": 500000,
    "avail_disk_space": 1500000,
    "disk_bw": 7000,
    "volume_total_size": 2000000,
    "volume_rented_size": 500000,
    "inet_up": 10000,
    "inet_down": 10000,
    "direct_port_count": 20,
    "earn_hour": 2.50,
    "earn_day": 60.00,
    "listed": True,
    "verification": "verified",
    "start_date": 1704067200,
    "end_date": None,
    "duration": 86400,
    "timeout": 300,
    "client_end_date": None,
    "listed_min_gpu_count": 1,
    "listed_gpu_cost": 1.50,
    "listed_storage_cost": 0.05,
    "listed_volume_cost": 0.02,
    "listed_inet_up_cost": 0.01,
    "listed_inet_down_cost": 0.01,
    "min_bid_price": 0.50,
    "bid_gpu_cost": 1.20,
    "credit_discount_max": 0.10,
    "current_rentals_running": 2,
    "current_rentals_running_on_demand": 1,
    "current_rentals_reserved": 1,
    "current_rentals_running_reserved": 1,
    "current_rentals_resident": 0,
    "current_rentals_on_demand": 1,
    "clients": [
        {"id": "client1", "status": "running"},
        {"id": "client2", "status": "reserved"},
    ],
    "reliability2": 0.995,
    "sla_reliability_claim": 0.99,
    "sla_confidence": 0.95,
    "num_reports": 100,
    "num_recent_reports": 10,
    "vm_error_level": 0,
    "vm_error_msg": "",
    "error_description": "",
    "machine_maintenance": False,
    "machine_notices": [],
    "machine_notice": None,
    "driver_version": "550.90.07",
    "cuda_max_good": 12.0,
    "kernel_version": "6.8.0",
    "ubuntu_version": "22.04",
    "vms_enabled": True,
    "bid_image": "nvidia/cuda:12.2-base",
    "bid_image_args": "",
    "bid_image_args_str": "",
    "hosting_type": "datacenter",
}

# Sample RTX 5090 machine
RTX_5090_MACHINE = {
    "id": 789012,
    "machine_id": 789012,
    "hostname": "gpu-rig-02",
    "geolocation": "EU-DE",
    "public_ipaddr": "192.0.2.50",
    "num_gpus": 8,
    "gpu_name": "RTX 5090",
    "gpu_ram": 32768,
    "total_flops": 150000000000000,
    "gpu_max_cur_temp": 68,
    "gpu_lanes": 16,
    "gpu_mem_bw": 1536000,
    "bw_nvlink": 112500,
    "pci_gen": 5,
    "pcie_bw": 63000,
    "cuda_max_good": 12.0,
    "gpu_occupancy": 92.0,
    "cpu_name": "Intel Xeon W-3400",
    "cpu_ram": 262144,
    "cpu_cores": 56,
    "cpu_arch": "x86_64",
    "mobo_name": "Supermicro X13",
    "disk_name": "Micron 9400 PRO 3.84TB",
    "disk_space": 3840000,
    "max_disk_space": 7680000,
    "alloc_disk_space": 1000000,
    "avail_disk_space": 2840000,
    "disk_bw": 14000,
    "volume_total_size": 3840000,
    "volume_rented_size": 1000000,
    "inet_up": 25000,
    "inet_down": 25000,
    "direct_port_count": 40,
    "earn_hour": 5.75,
    "earn_day": 138.00,
    "listed": True,
    "verification": "verified",
    "start_date": 1704067200,
    "end_date": None,
    "duration": 86400,
    "timeout": 300,
    "client_end_date": None,
    "listed_min_gpu_count": 2,
    "listed_gpu_cost": 3.00,
    "listed_storage_cost": 0.03,
    "listed_volume_cost": 0.01,
    "listed_inet_up_cost": 0.005,
    "listed_inet_down_cost": 0.005,
    "min_bid_price": 1.00,
    "bid_gpu_cost": 2.50,
    "credit_discount_max": 0.15,
    "current_rentals_running": 4,
    "current_rentals_running_on_demand": 2,
    "current_rentals_reserved": 2,
    "current_rentals_running_reserved": 2,
    "current_rentals_resident": 0,
    "current_rentals_on_demand": 2,
    "clients": [
        {"id": "client3", "status": "running"},
        {"id": "client4", "status": "running"},
        {"id": "client5", "status": "reserved"},
        {"id": "client6", "status": "reserved"},
    ],
    "reliability2": 0.998,
    "sla_reliability_claim": 0.999,
    "sla_confidence": 0.98,
    "num_reports": 250,
    "num_recent_reports": 25,
    "vm_error_level": 0,
    "vm_error_msg": "",
    "error_description": "",
    "machine_maintenance": False,
    "machine_notices": [],
    "machine_notice": None,
    "driver_version": "560.00",
    "cuda_max_good": 12.0,
    "kernel_version": "6.9.0",
    "ubuntu_version": "24.04",
    "vms_enabled": True,
    "bid_image": "nvidia/cuda:12.4-base",
    "bid_image_args": "--ipc=host",
    "bid_image_args_str": "--ipc=host",
    "hosting_type": "datacenter",
}

# All machines list
ALL_MACHINES = {
    "machines": [SPARSE_MACHINE, RTX_4090_MACHINE, RTX_5090_MACHINE]
}

# Earnings response
EARNINGS_RESPONSE = {
    "summary": {
        "total_gpu": "1234.56",
        "total_stor": "123.45",
        "total_bwu": "45.67",
        "total_bwd": "34.56",
    },
    "current": {
        "balance": "5000.00",
        "service_fee": "500.00",
        "total": "4500.00",
        "credit": "100.00",
    },
    "per_machine": [
        {
            "machine_id": 158488,
            "gpu_earn": "0",
            "sto_earn": "0",
            "bwu_earn": "0",
            "bwd_earn": "0",
        },
        {
            "machine_id": 123456,
            "gpu_earn": "1000.00",
            "sto_earn": "50.00",
            "bwu_earn": "10.00",
            "bwd_earn": "5.00",
        },
        {
            "machine_id": 789012,
            "gpu_earn": "2000.00",
            "sto_earn": "100.00",
            "bwu_earn": "20.00",
            "bwd_earn": "10.00",
        },
    ],
    "per_day": [
        {"day": 20240101, "gpu_earn": "100", "sto_earn": "10", "bwu_earn": "2", "bwd_earn": "1"},
        {"day": 20240102, "gpu_earn": "110", "sto_earn": "11", "bwu_earn": "2", "bwd_earn": "1"},
        {"day": 20240103, "gpu_earn": "95", "sto_earn": "9", "bwu_earn": "3", "bwd_earn": "1"},
    ],
}

# Invoices response (latest 3)
INVOICES_RESPONSE = {
    "success": True,
    "count": 3,
    "total": 150,
    "next_token": None,
    "results": [
        {
            "type": "payout",
            "source": "Vast.ai Payout",
            "description": "Weekly earnings payout",
            "amount": 327.76,
            "metadata": {"invoice_id": 4181058, "service": "stripe_connect"},
            "items": [],
            "start": 1704067200,
        },
        {
            "type": "charge",
            "source": "Platform Fee",
            "description": "Monthly platform fee",
            "amount": -29.99,
            "metadata": {"invoice_id": 4181059, "service": "internal"},
            "items": [],
            "start": 1704153600,
        },
        {
            "type": "refund",
            "source": "Billing Adjustment",
            "description": "Overcharge refund",
            "amount": 15.50,
            "metadata": {"invoice_id": 4181060, "service": "billing"},
            "items": [],
            "start": 1704240000,
        },
    ],
}

# User current response
USER_CURRENT_RESPONSE = {
    "id": 351454,
    "key_id": 41710485,
    "email": "ekontakt.zet@gmail.com",
    "balance": "32.74",
    "ssh_key": "ssh-rsa AAAA...",  # Should be redacted
    "sid": "session-123",  # Should be redacted
    "username": "zet",
}

# Machines response with different ID types
MACHINES_RESPONSE_INT_IDS = {
    "machines": [
        {"id": 111, "machine_id": 111, "gpu_name": "RTX 3080"},
        {"id": 222, "machine_id": 222, "gpu_name": "RTX 3090"},
    ]
}

MACHINES_RESPONSE_STRING_IDS = {
    "machines": [
        {"id": "333", "machine_id": "333", "gpu_name": "RTX 4080"},
        {"id": "444", "machine_id": "444", "gpu_name": "RTX 4090"},
    ]
}

# Duplicate machine IDs in earnings
EARNINGS_WITH_DUPLICATES = {
    "summary": {"total_gpu": "0", "total_stor": "0", "total_bwu": "0", "total_bwd": "0"},
    "current": {"balance": "0", "service_fee": "0", "total": "0", "credit": "0"},
    "per_machine": [
        {"machine_id": 100, "gpu_earn": "10", "sto_earn": "2"},
        {"machine_id": 100, "gpu_earn": "5", "bwu_earn": "1"},  # Duplicate machine_id
    ],
    "per_day": [],
}

# Empty earnings
EMPTY_EARNINGS = {
    "summary": {"total_gpu": "0", "total_stor": "0", "total_bwu": "0", "total_bwd": "0"},
    "current": {"balance": "0", "service_fee": "0", "total": "0", "credit": "0"},
    "per_machine": [],
    "per_day": [],
}

# Earnings with missing components
EARNINGS_MISSING_COMPONENTS = {
    "summary": {"total_gpu": "0", "total_stor": "0", "total_bwu": "0", "total_bwd": "0"},
    "current": {"balance": "0", "service_fee": "0", "total": "0", "credit": "0"},
    "per_machine": [
        {"machine_id": 200, "gpu_earn": "100"},
        {"machine_id": 201, "sto_earn": "50"},
    ],
    "per_day": [],
}

# Negative earnings adjustment
EARNINGS_NEGATIVE = {
    "summary": {"total_gpu": "-50", "total_stor": "0", "total_bwu": "0", "total_bwd": "0"},
    "current": {"balance": "0", "service_fee": "0", "total": "0", "credit": "0"},
    "per_machine": [
        {"machine_id": 300, "gpu_earn": "-50", "sto_earn": "0"},
    ],
    "per_day": [],
}

# Invoice response with success: false
INVOICES_SUCCESS_FALSE = {
    "success": False,
    "message": "Invalid select_filters",
    "results": [],
}

# API error responses
API_401_RESPONSE = {"error": "Unauthorized", "message": "Invalid token"}
API_429_RESPONSE = {"error": "Rate limited", "retry_after": 60}
API_500_RESPONSE = {"error": "Internal server error"}

# Malformed machine response
MALFORMED_MACHINES = {
    "machines": "not a list",
}

MACHINES_MISSING_ENVELOPE = {
    "results": [{"id": 1}],
}

MACHINES_EMPTY = {
    "machines": [],
}


def get_all_fixtures():
    """Return all fixtures as a dict for easy import."""
    return {
        "SPARSE_MACHINE": SPARSE_MACHINE,
        "RTX_4090_MACHINE": RTX_4090_MACHINE,
        "RTX_5090_MACHINE": RTX_5090_MACHINE,
        "ALL_MACHINES": ALL_MACHINES,
        "EARNINGS_RESPONSE": EARNINGS_RESPONSE,
        "INVOICES_RESPONSE": INVOICES_RESPONSE,
        "USER_CURRENT_RESPONSE": USER_CURRENT_RESPONSE,
        "MACHINES_RESPONSE_INT_IDS": MACHINES_RESPONSE_INT_IDS,
        "MACHINES_RESPONSE_STRING_IDS": MACHINES_RESPONSE_STRING_IDS,
        "EARNINGS_WITH_DUPLICATES": EARNINGS_WITH_DUPLICATES,
        "EMPTY_EARNINGS": EMPTY_EARNINGS,
        "EARNINGS_MISSING_COMPONENTS": EARNINGS_MISSING_COMPONENTS,
        "EARNINGS_NEGATIVE": EARNINGS_NEGATIVE,
        "INVOICES_SUCCESS_FALSE": INVOICES_SUCCESS_FALSE,
        "API_401_RESPONSE": API_401_RESPONSE,
        "API_429_RESPONSE": API_429_RESPONSE,
        "API_500_RESPONSE": API_500_RESPONSE,
        "MALFORMED_MACHINES": MALFORMED_MACHINES,
        "MACHINES_MISSING_ENVELOPE": MACHINES_MISSING_ENVELOPE,
        "MACHINES_EMPTY": MACHINES_EMPTY,
    }