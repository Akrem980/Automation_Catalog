
"""TCP port connectivity checks for grid-pulse."""

from __future__ import annotations

import socket
from typing import Callable

from models import CheckResult, Status


CONNECT_TIMEOUT = 3.0


def _validate_target(host: str, port: int) -> tuple[str, int]:
    """Validate and normalize a TCP connection target."""

    if not isinstance(host, str) or not host.strip():
        raise ValueError("A hostname or IP address is required.")

    host = host.strip().strip("[]")

    if any(character.isspace() for character in host):
        raise ValueError("The hostname or IP address cannot contain spaces.")

    if isinstance(port, bool) or not isinstance(port, int):
        raise ValueError("The TCP port must be an integer.")

    if not 1 <= port <= 65535:
        raise ValueError("The TCP port must be between 1 and 65535.")

    return host, port


def check_tcp_port(host: str, port: int) -> CheckResult:
    """Test whether a TCP connection can be established."""

    try:
        host, port = _validate_target(host, port)

    except ValueError as exc:
        return CheckResult(
            "TCP port connectivity",
            Status.FAIL,
            f"Invalid target: {exc}",
            hint="Enter a valid hostname or IP address and a port between 1 and 65535.",
        )

    try:
        with socket.create_connection(
            (host, port),
            timeout=CONNECT_TIMEOUT,
        ):
            return CheckResult(
                "TCP port connectivity",
                Status.PASS,
                f"TCP connection to {host}:{port} succeeded.",
            )

    except socket.gaierror as exc:
        return CheckResult(
            "TCP port connectivity",
            Status.FAIL,
            f"Hostname resolution failed for '{host}': {exc}",
            hint=(
                "Check the hostname and DNS configuration. "
                "If the DNS diagnostic failed earlier, resolve that problem first."
            ),
        )

    except ConnectionRefusedError:
        return CheckResult(
            "TCP port connectivity",
            Status.FAIL,
            f"Connection to {host}:{port} was refused.",
            hint=(
                "The destination rejected the TCP connection. "
                "Check whether the service is running and listening on this port."
            ),
        )

    except (socket.timeout, TimeoutError):
        return CheckResult(
            "TCP port connectivity",
            Status.FAIL,
            f"Connection to {host}:{port} timed out.",
            hint=(
                "The destination may be unreachable, filtering traffic, "
                "or silently dropping connection attempts."
            ),
        )

    except OSError as exc:
        return CheckResult(
            "TCP port connectivity",
            Status.FAIL,
            f"TCP connection to {host}:{port} failed: {exc}",
            hint=(
                "Check the destination address, routing, firewall rules, "
                "and network connectivity."
            ),
        )


def make_tcp_port_check(
    host: str,
    port: int,
) -> Callable[[], CheckResult]:
    """Create a zero-argument check compatible with the grid-pulse runner."""

    def run() -> CheckResult:
        return check_tcp_port(host, port)

    return run
