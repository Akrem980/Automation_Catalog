"""External connectivity and public IPv4 detection checks.

The connectivity test uses direct TCP connections to public IP addresses so
that it does not depend on DNS or ICMP echo replies. Public IP detection is a
separate informational check using two independent HTTPS services.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from typing import List, Tuple

from models import CheckResult, Status

# Direct IP connectivity targets. A second provider is tried only when the
# first target cannot be reached.
CONNECTIVITY_TARGETS: Tuple[Tuple[str, int], ...] = (
    ("1.1.1.1", 443),
    ("9.9.9.9", 443),
)
CONNECTIVITY_TIMEOUT_SECONDS = 3.0

# Independent HTTPS providers returning the caller's public IPv4 as plain text.
PUBLIC_IP_SERVICES: Tuple[str, ...] = (
    "https://api.ipify.org",
    "https://checkip.amazonaws.com",
)
PUBLIC_IP_TIMEOUT_SECONDS = 4.0
PUBLIC_IP_MAX_BYTES = 128
USER_AGENT = "grid-pulse/1.0"


def _test_tcp_target(host: str, port: int, timeout: float = CONNECTIVITY_TIMEOUT_SECONDS) -> Tuple[bool, str]:
    """Attempt a TCP handshake to a literal IP address and port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"TCP connection to {host}:{port} succeeded"
    except (OSError, socket.timeout) as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        return False, f"{host}:{port} - {detail}"


def check_internet_reachability() -> CheckResult:
    """Check outbound connectivity without relying on hostname resolution."""
    failures: List[str] = []

    for host, port in CONNECTIVITY_TARGETS:
        reachable, detail = _test_tcp_target(host, port)
        if reachable:
            return CheckResult(
                "Internet reachability",
                Status.PASS,
                f"External TCP connectivity confirmed. {detail}.",
            )
        failures.append(detail)

    return CheckResult(
        "Internet reachability",
        Status.FAIL,
        "Could not establish an external TCP connection to either public IP target. "
        + "; ".join(failures),
        hint=(
            "Check the router, firewall, proxy, and outbound TCP port 443 rules. "
            "A network that requires an explicit proxy may block direct connections."
        ),
    )


def _parse_public_ipv4(response_text: str) -> str:
    """Validate a service response as a globally routable IPv4 address."""
    candidate = response_text.strip()
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError as exc:
        raise ValueError("Service did not return a valid IP address") from exc

    if not isinstance(address, ipaddress.IPv4Address) or not address.is_global:
        raise ValueError("Service did not return a globally routable IPv4 address")
    return str(address)


def _query_public_ip_service(url: str) -> str:
    """Fetch and validate the public IPv4 address from one HTTPS provider."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/plain"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=PUBLIC_IP_TIMEOUT_SECONDS) as response:
        body = response.read(PUBLIC_IP_MAX_BYTES + 1)

    if len(body) > PUBLIC_IP_MAX_BYTES:
        raise ValueError("Service response was unexpectedly large")
    try:
        text = body.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("Service returned a non-ASCII response") from exc
    return _parse_public_ipv4(text)


def check_public_ip_detection() -> CheckResult:
    """Detect the public IPv4 address; report failure as a non-blocking warning."""
    failures: List[str] = []

    for url in PUBLIC_IP_SERVICES:
        try:
            public_ip = _query_public_ip_service(url)
            return CheckResult(
                "Public IP detection",
                Status.INFO,
                f"Detected public IPv4 address: {public_ip} (source: {url}).",
            )
        except (
            OSError,
            socket.timeout,
            urllib.error.URLError,
            urllib.error.HTTPError,
            TimeoutError,
            ValueError,
        ) as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            failures.append(f"{url}: {detail}")

    return CheckResult(
        "Public IP detection",
        Status.WARN,
        "Could not determine the public IPv4 address from either service. "
        + "; ".join(failures),
        hint=(
            "Internet connectivity may still be available. Check HTTPS access, "
            "DNS resolution, proxy settings, or retry later."
        ),
    )
