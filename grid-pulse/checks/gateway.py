"""Default-gateway checks for grid-pulse (Windows and Linux)."""

from __future__ import annotations

import ipaddress
import json
import platform
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from models import CheckResult, Status


COMMAND_TIMEOUT = 5
PING_TIMEOUT_SECONDS = 2


def _run_command(command: List[str], timeout: int = COMMAND_TIMEOUT) -> subprocess.CompletedProcess:
    """Run a system command without relying on localized command output."""
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _as_list(data: Any) -> List[Dict[str, Any]]:
    """Normalize JSON command output to a list of dictionaries."""
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _windows_default_routes() -> List[Dict[str, Any]]:
    """Read IPv4 default routes and their metrics using PowerShell JSON."""
    script = r"""
$items = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object {
    $route = $_
    $iface = Get-NetIPInterface -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -First 1
    [pscustomobject]@{
        gateway = [string]$route.NextHop
        interface = [string]$route.InterfaceAlias
        interfaceIndex = [int]$route.InterfaceIndex
        routeMetric = [int]$route.RouteMetric
        interfaceMetric = if ($null -ne $iface) { [int]$iface.InterfaceMetric } else { 0 }
    }
})
ConvertTo-Json -InputObject @($items) -Compress -Depth 3
"""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise FileNotFoundError("PowerShell is not available")

    completed = _run_command(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script]
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "PowerShell could not read the routing table"
        raise RuntimeError(detail)
    return _as_list(json.loads(completed.stdout.strip() or "[]"))


def _linux_default_routes() -> List[Dict[str, Any]]:
    """Read IPv4 default routes from iproute2's machine-readable JSON."""
    ip_command = shutil.which("ip")
    if not ip_command:
        raise FileNotFoundError("The 'ip' command is not available")

    completed = _run_command([ip_command, "-j", "-4", "route", "show", "default"])
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "Could not read the IPv4 routing table"
        raise RuntimeError(detail)

    routes = _as_list(json.loads(completed.stdout.strip() or "[]"))
    normalized: List[Dict[str, Any]] = []
    for route in routes:
        normalized.append(
            {
                "gateway": route.get("gateway", ""),
                "interface": route.get("dev", ""),
                "routeMetric": route.get("metric", 0),
                "interfaceMetric": 0,
            }
        )
    return normalized


def _get_default_routes() -> List[Dict[str, Any]]:
    """Choose the operating-system-specific route reader."""
    system = platform.system().lower()
    if system == "windows":
        return _windows_default_routes()
    if system == "linux":
        return _linux_default_routes()
    raise OSError(f"Unsupported operating system: {platform.system()}")


def _valid_gateway(value: Any) -> bool:
    """Accept usable IPv4 unicast next hops, including private addresses."""
    try:
        address = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return False

    return (
        isinstance(address, ipaddress.IPv4Address)
        and not address.is_unspecified
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
    )


def _select_gateway(routes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Select the lowest-metric default route with a usable IPv4 next hop."""
    candidates = [route for route in routes if _valid_gateway(route.get("gateway"))]
    if not candidates:
        return None

    def metric(route: Dict[str, Any]) -> int:
        try:
            return int(route.get("routeMetric", 0)) + int(route.get("interfaceMetric", 0))
        except (TypeError, ValueError):
            return 0

    return min(candidates, key=metric)


def _detect_default_gateway() -> Dict[str, str]:
    """Return the selected gateway address and interface description."""
    route = _select_gateway(_get_default_routes())
    if route is None:
        raise LookupError("No usable IPv4 default gateway was found")

    return {
        "address": str(route.get("gateway", "")).strip(),
        "interface": str(route.get("interface", "")).strip(),
    }


def check_default_gateway() -> CheckResult:
    """Detect and validate the computer's IPv4 default gateway."""
    try:
        gateway = _detect_default_gateway()
    except LookupError:
        return CheckResult(
            "Default gateway detection",
            Status.FAIL,
            "No usable IPv4 default gateway is configured.",
            hint="Check the network adapter's gateway configuration or DHCP settings.",
        )
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return CheckResult(
            "Default gateway detection",
            Status.FAIL,
            f"Could not detect the default gateway: {exc}",
            hint="Check that the operating-system networking tools are available and the routing table can be read.",
        )

    interface_text = f" via {gateway['interface']}" if gateway["interface"] else ""
    return CheckResult(
        "Default gateway detection",
        Status.PASS,
        f"Default gateway: {gateway['address']}{interface_text}.",
    )


def check_gateway_reachability() -> CheckResult:
    """Ping the default gateway; no ICMP reply is a warning, not a failure."""
    try:
        gateway = _detect_default_gateway()
    except (LookupError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return CheckResult(
            "Default gateway reachability",
            Status.SKIP,
            "Skipped because the default gateway could not be detected.",
            hint=str(exc),
        )

    ping = shutil.which("ping")
    if not ping:
        return CheckResult(
            "Default gateway reachability",
            Status.WARN,
            f"Gateway {gateway['address']} was detected, but the ping utility is unavailable.",
            hint="ICMP reachability could not be tested; this does not prove the gateway is offline.",
        )

    if platform.system().lower() == "windows":
        command = [ping, "-n", "1", "-w", str(PING_TIMEOUT_SECONDS * 1000), gateway["address"]]
    elif platform.system().lower() == "linux":
        command = [ping, "-n", "-c", "1", "-W", str(PING_TIMEOUT_SECONDS), gateway["address"]]
    else:
        return CheckResult(
            "Default gateway reachability",
            Status.WARN,
            "Gateway was detected, but ping options are not configured for this operating system.",
        )

    try:
        completed = _run_command(command, timeout=PING_TIMEOUT_SECONDS + 2)
    except subprocess.TimeoutExpired:
        return CheckResult(
            "Default gateway reachability",
            Status.WARN,
            f"No ping result was received from gateway {gateway['address']} before the timeout.",
            hint="The gateway may be filtering ICMP, or it may be unreachable. Continue with the next diagnostic stage.",
        )
    except OSError as exc:
        return CheckResult(
            "Default gateway reachability",
            Status.WARN,
            f"Could not run the ping test: {exc}",
            hint="ICMP reachability could not be tested; this does not prove the gateway is offline.",
        )

    if completed.returncode == 0:
        return CheckResult(
            "Default gateway reachability",
            Status.PASS,
            f"Gateway {gateway['address']} responded to ping.",
        )

    return CheckResult(
        "Default gateway reachability",
        Status.WARN,
        f"Gateway {gateway['address']} did not respond to ping.",
        hint="Some routers and firewalls block ICMP. This result alone does not prove that gateway traffic is unavailable.",
    )
