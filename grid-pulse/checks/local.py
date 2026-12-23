"""Local network checks for grid-pulse.

Platform-specific collection is isolated in small helpers. These checks use
only the Python standard library and return CheckResult objects; they never
print or import the UI.
"""

from __future__ import annotations

import ipaddress
import json
import platform
import shutil
import subprocess
from typing import Any

from models import CheckResult, Status


def _run_command(command: list[str], timeout: int = 10) -> str:
    """Run a command without relying on its localized human-readable output."""
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout


def _as_list(data: Any) -> list[dict]:
    """Normalize JSON output where a single object may replace an array."""
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return data
    raise ValueError("Unexpected JSON structure returned by the OS")


def _windows_interfaces() -> list[dict]:
    """Return active Windows adapters and their IPv4 addresses via PowerShell."""
    script = r"""
$items = @(
    Get-NetAdapter -ErrorAction Stop |
    Where-Object {
        $_.Status -eq 'Up' -and
        $_.InterfaceDescription -notmatch 'Loopback'
    } |
    ForEach-Object {
        $adapter = $_
        $addresses = @(
            Get-NetIPAddress -InterfaceIndex $adapter.ifIndex `
                -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            ForEach-Object {
                [PSCustomObject]@{
                    address = $_.IPAddress
                    prefix = $_.PrefixLength
                }
            }
        )
        [PSCustomObject]@{
            name = $adapter.Name
            addresses = $addresses
        }
    }
)
ConvertTo-Json -InputObject $items -Depth 5 -Compress
"""
    output = _run_command([
        "powershell.exe",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        script,
    ])
    if not output.strip():
        return []
    return _as_list(json.loads(output))


def _linux_interfaces() -> list[dict]:
    """Return active Linux interfaces and IPv4 addresses using iproute2 JSON."""
    if not shutil.which("ip"):
        raise RuntimeError("The 'ip' command (iproute2) is not installed.")

    links = _as_list(json.loads(_run_command(["ip", "-j", "link", "show", "up"])))
    addresses = _as_list(
        json.loads(_run_command(["ip", "-j", "-4", "address", "show"]))
    )

    active_indices = {
        item.get("ifindex")
        for item in links
        if item.get("ifname") != "lo"
        and "UP" in item.get("flags", [])
        and item.get("ifindex") is not None
    }

    by_index = {
        item.get("ifindex"): item
        for item in addresses
        if item.get("ifindex") in active_indices
    }

    collected = []
    for index in active_indices:
        interface = by_index.get(index, {})
        ipv4_addresses = []
        for address in interface.get("addr_info", []):
            if address.get("family") == "inet":
                ipv4_addresses.append({
                    "address": address.get("local"),
                    "prefix": address.get("prefixlen"),
                    "scope": address.get("scope"),
                })

        collected.append({
            "name": interface.get("ifname", f"interface-{index}"),
            "addresses": ipv4_addresses,
        })

    # Preserve active interfaces even when they have no IPv4 address.
    known_names = {item["name"] for item in collected}
    for link in links:
        name = link.get("ifname")
        if (
            name
            and name != "lo"
            and "UP" in link.get("flags", [])
            and name not in known_names
        ):
            collected.append({"name": name, "addresses": []})

    return collected


def _get_interfaces() -> list[dict]:
    """Select the OS-specific collector."""
    system = platform.system()
    if system == "Windows":
        return _windows_interfaces()
    if system == "Linux":
        return _linux_interfaces()
    raise RuntimeError(f"Unsupported operating system: {system or 'unknown'}")


def _is_usable_ipv4(address: str, prefix: int) -> bool:
    """Return whether an IPv4 address is usable as a host address."""
    try:
        ip = ipaddress.IPv4Address(address)
        prefix_length = int(prefix)
        if not 0 <= prefix_length <= 32:
            return False
        network = ipaddress.IPv4Network(
            f"{ip}/{prefix_length}",
            strict=False,
        )
    except (ValueError, TypeError):
        return False

    if ip.is_unspecified or ip.is_loopback or ip.is_link_local:
        return False

    # For ordinary subnets, network and broadcast addresses are not host
    # addresses. /31 and /32 are valid point-to-point/host configurations.
    if prefix_length <= 30 and (
        ip == network.network_address or ip == network.broadcast_address
    ):
        return False

    return True


def check_interface_status() -> CheckResult:
    """Check whether at least one non-loopback network interface is active."""
    try:
        interfaces = _get_interfaces()
        if not interfaces:
            return CheckResult(
                name="Network interface status",
                status=Status.FAIL,
                message=(
                    "No active network interface detected. Verify your cable, "
                    "Wi-Fi connection or network adapter."
                ),
                hint="Check the physical connection and network adapter status.",
            )

        names = ", ".join(str(item.get("name", "Unknown")) for item in interfaces)
        return CheckResult(
            name="Network interface status",
            status=Status.PASS,
            message=f"Active network interface(s): {names}",
            value=float(len(interfaces)),
        )
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        return CheckResult(
            name="Network interface status",
            status=Status.FAIL,
            message=f"Could not determine network interface status: {exc}",
            hint="Verify that the required system networking tools are available.",
        )


def check_ip_assignment() -> CheckResult:
    """Check for at least one usable IPv4 address on an active interface."""
    try:
        interfaces = _get_interfaces()
        apipa_found = False
        unusable_found = False

        for interface in interfaces:
            for item in interface.get("addresses", []):
                address = item.get("address")
                prefix = item.get("prefix")
                if not address:
                    continue

                try:
                    parsed = ipaddress.IPv4Address(address)
                except ValueError:
                    unusable_found = True
                    continue

                if parsed.is_link_local:
                    apipa_found = True
                    continue

                if not _is_usable_ipv4(address, prefix):
                    unusable_found = True
                    continue

                return CheckResult(
                    name="IP address assignment",
                    status=Status.PASS,
                    message=(
                        f"{address}/{prefix} assigned to "
                        f"{interface.get('name', 'Unknown')}"
                    ),
                    value=1.0,
                )

        if apipa_found:
            return CheckResult(
                name="IP address assignment",
                status=Status.FAIL,
                message=(
                    "Self-assigned APIPA address detected. DHCP may have failed "
                    "or no usable static address is configured."
                ),
                hint=(
                    "Verify DHCP availability or configure a valid static "
                    "IPv4 address."
                ),
            )

        message = "No usable IPv4 address found on active interfaces."
        if unusable_found:
            message += " Only invalid or unusable addresses were detected."

        return CheckResult(
            name="IP address assignment",
            status=Status.FAIL,
            message=message,
            hint="Check the IPv4 configuration of an active network interface.",
        )
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        return CheckResult(
            name="IP address assignment",
            status=Status.FAIL,
            message=f"Could not determine IP address assignment: {exc}",
            hint="Verify that the required system networking tools are available.",
        )
