"""DNS configuration, server reachability, and name-resolution checks.

Supports Windows and Linux using only Python's standard library. DNS server
reachability is tested with a small UDP DNS query, not ICMP ping.
"""

from __future__ import annotations

import ipaddress
import json
import platform
import secrets
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from models import CheckResult, Status

COMMAND_TIMEOUT = 5
DNS_TIMEOUT_SECONDS = 2.0
DNS_TEST_NAME = "example.com"
DNS_TEST_PORT = 53


def _run_command(command: List[str], timeout: int = COMMAND_TIMEOUT) -> subprocess.CompletedProcess:
    """Run a system command without parsing localized human-readable output."""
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
    """Normalize PowerShell JSON output to a list of dictionaries."""
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _valid_dns_ipv4(value: Any) -> bool:
    """Accept IPv4 DNS endpoints, including local resolver stubs."""
    try:
        address = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return False
    return isinstance(address, ipaddress.IPv4Address) and not (
        address.is_unspecified or address.is_link_local or address.is_multicast or address.is_reserved
    )


def _windows_dns_servers() -> List[str]:
    """Read IPv4 DNS server addresses from Windows DNS client settings."""
    script = r"""
$items = @(Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction Stop |
    Where-Object { $_.ServerAddresses -and $_.ServerAddresses.Count -gt 0 } |
    ForEach-Object {
        [pscustomobject]@{
            interface = [string]$_.InterfaceAlias
            servers = @($_.ServerAddresses)
        }
    })
ConvertTo-Json -InputObject @($items) -Compress -Depth 4
"""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise FileNotFoundError("PowerShell is not available")
    completed = _run_command(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script]
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "Could not read Windows DNS settings")

    servers: List[str] = []
    for item in _as_list(json.loads(completed.stdout.strip() or "[]")):
        values = item.get("servers", [])
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            servers.extend(str(value).strip() for value in values)
    return servers


def _linux_dns_servers() -> List[str]:
    """Read nameserver entries from the system resolver configuration."""
    resolv_conf = Path("/etc/resolv.conf")
    if not resolv_conf.is_file():
        raise FileNotFoundError("/etc/resolv.conf is not available")

    servers: List[str] = []
    for raw_line in resolv_conf.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = raw_line.split("#", 1)[0].split(";", 1)[0].split()
        if len(fields) >= 2 and fields[0].lower() == "nameserver":
            servers.append(fields[1].strip())
    return servers


def _get_dns_servers() -> List[str]:
    """Return unique configured IPv4 DNS servers in configuration order."""
    system = platform.system().lower()
    if system == "windows":
        raw_servers = _windows_dns_servers()
    elif system == "linux":
        raw_servers = _linux_dns_servers()
    else:
        raise OSError(f"Unsupported operating system: {platform.system()}")

    unique: List[str] = []
    for server in raw_servers:
        if _valid_dns_ipv4(server) and server not in unique:
            unique.append(server)
    return unique


def _build_dns_query(name: str, transaction_id: int) -> bytes:
    """Build a standard recursive A-record DNS query."""
    labels = name.rstrip(".").split(".")
    if not labels or any(not label or len(label.encode("idna")) > 63 for label in labels):
        raise ValueError("Invalid DNS query name")

    question = bytearray()
    for label in labels:
        encoded = label.encode("idna")
        question.append(len(encoded))
        question.extend(encoded)
    question.append(0)
    question.extend(b"\x00\x01\x00\x01")  # QTYPE=A, QCLASS=IN

    # ID, recursion desired, one question, no answer/authority/additional records.
    header = transaction_id.to_bytes(2, "big") + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    return header + bytes(question)


def _dns_server_responds(server: str, name: str = DNS_TEST_NAME) -> Tuple[bool, str]:
    """Return whether a DNS server sends a valid response to our UDP query.

    A DNS error response (for example NXDOMAIN or SERVFAIL) still proves that
    the server was reached. Name resolution is checked separately.
    """
    transaction_id = secrets.randbelow(65536)
    query = _build_dns_query(name, transaction_id)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(DNS_TIMEOUT_SECONDS)
        sock.sendto(query, (server, DNS_TEST_PORT))
        response, _ = sock.recvfrom(4096)

    if len(response) < 12:
        return False, "DNS response was too short"
    response_id = int.from_bytes(response[0:2], "big")
    flags = int.from_bytes(response[2:4], "big")
    if response_id != transaction_id or not (flags & 0x8000):
        return False, "Received a packet that was not a matching DNS response"

    rcode = flags & 0x000F
    if rcode == 0:
        return True, "DNS response received"
    return True, f"DNS server responded with protocol status {rcode}"


def check_dns_configuration() -> CheckResult:
    """Check that at least one IPv4 DNS server is configured."""
    try:
        servers = _get_dns_servers()
        if not servers:
            return CheckResult(
                "DNS server configuration",
                Status.FAIL,
                "No usable IPv4 DNS server is configured.",
                hint="Check the adapter's DNS settings or DHCP-provided DNS configuration.",
            )
        return CheckResult(
            "DNS server configuration",
            Status.PASS,
            "Configured DNS server(s): " + ", ".join(servers),
            value=float(len(servers)),
        )
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        return CheckResult(
            "DNS server configuration",
            Status.FAIL,
            f"Could not read DNS configuration: {exc}",
            hint="Verify that the operating system's DNS configuration is accessible.",
        )


def check_dns_server_reachability() -> CheckResult:
    """Query configured DNS servers and require at least one valid response."""
    try:
        servers = _get_dns_servers()
        if not servers:
            return CheckResult(
                "DNS server reachability",
                Status.FAIL,
                "Cannot test DNS reachability because no DNS server is configured.",
            )

        failures: List[str] = []
        for server in servers:
            try:
                responded, detail = _dns_server_responds(server)
                if responded:
                    return CheckResult(
                        "DNS server reachability",
                        Status.PASS,
                        f"DNS server {server} responded. {detail}.",
                    )
                failures.append(f"{server}: {detail}")
            except (OSError, socket.timeout) as exc:
                failures.append(f"{server}: {exc or 'no response'}")

        return CheckResult(
            "DNS server reachability",
            Status.FAIL,
            "No configured DNS server responded to a DNS query. " + "; ".join(failures),
            hint="Check DNS server availability and UDP/TCP port 53 filtering.",
        )
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        return CheckResult(
            "DNS server reachability",
            Status.FAIL,
            f"Could not test DNS server reachability: {exc}",
        )


def check_dns_resolution() -> CheckResult:
    """Resolve a known hostname through the machine's configured resolver."""
    try:
        addresses = sorted(
            {
                item[4][0]
                for item in socket.getaddrinfo(DNS_TEST_NAME, None, socket.AF_INET, socket.SOCK_STREAM)
            }
        )
        if not addresses:
            return CheckResult(
                "DNS resolution",
                Status.FAIL,
                f"The hostname {DNS_TEST_NAME} returned no IPv4 addresses.",
                hint="Check DNS records and the configured resolver.",
            )
        return CheckResult(
            "DNS resolution",
            Status.PASS,
            f"{DNS_TEST_NAME} resolved to: {', '.join(addresses)}",
            value=float(len(addresses)),
        )
    except socket.gaierror as exc:
        return CheckResult(
            "DNS resolution",
            Status.FAIL,
            f"Could not resolve {DNS_TEST_NAME}: {exc}",
            hint="Check DNS server configuration and whether the hostname can be resolved.",
        )
    except OSError as exc:
        return CheckResult(
            "DNS resolution",
            Status.FAIL,
            f"DNS resolution test could not run: {exc}",
            hint="Check the local resolver service and network configuration.",
        )
