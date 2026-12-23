
"""Active Directory client-state checks for Windows and Linux.

These checks are read-only. They do not authenticate, change time settings,
or alter domain membership.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
from typing import Optional

from config import ConfigError, load_domain
from models import CheckResult, Status

COMMAND_TIMEOUT_SECONDS = 5.0


def _run_command(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a local status command with a strict timeout."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=COMMAND_TIMEOUT_SECONDS,
        check=False,
    )


def _configured_domain(domain: Optional[str]) -> Optional[str]:
    return domain or load_domain()


def _dc_addresses(hostname: str) -> set[str]:
    """Resolve a discovered DC name to addresses."""
    return {
        item[4][0]
        for item in socket.getaddrinfo(
            hostname, None, type=socket.SOCK_STREAM
        )
    }


def _windows_time_source() -> tuple[Optional[str], str]:
    result = _run_command(["w32tm", "/query", "/source"])
    output = (result.stdout or result.stderr).strip()

    if result.returncode != 0 or not output:
        return None, output or "Windows Time service did not return a source."

    return output, output


def _linux_time_source() -> tuple[Optional[str], str]:
    """Read the selected chrony source."""
    chronyc = shutil.which("chronyc")

    if not chronyc:
        return None, (
            "chronyc is not installed; the active time source "
            "cannot be verified."
        )

    result = _run_command([chronyc, "-n", "sources"])
    output = (result.stdout or result.stderr).strip()

    if result.returncode != 0:
        return None, output or "chronyc could not report time sources."

    for line in output.splitlines():
        fields = line.split()

        if fields and fields[0].startswith("^*") and len(fields) >= 2:
            return fields[1], line.strip()

    return None, output or "chrony has no selected synchronization source."


def check_ad_time_synchronization(
    dc_hostname: Optional[str] = None,
) -> CheckResult:
    """Check whether the selected time source is the discovered DC."""
    hostname = dc_hostname

    if not hostname:
        try:
            from checks.ad import (
                _selected_dc_hostname,
                _discovered_dc_hostname,
            )
            hostname = _selected_dc_hostname or _discovered_dc_hostname
        except ImportError:
            hostname = None

    if not hostname:
        return CheckResult(
            "Time synchronization",
            Status.SKIP,
            "Skipped: no domain controller was discovered.",
            hint="Complete domain-controller discovery first.",
        )

    try:
        if os.name == "nt":
            source, detail = _windows_time_source()
        else:
            source, detail = _linux_time_source()

        if not source:
            return CheckResult(
                "Time synchronization",
                Status.WARN,
                f"Could not verify synchronization with {hostname}: {detail}",
                hint=(
                    "Check the Windows Time service or chrony configuration "
                    "and verify its selected source."
                ),
            )

        normalized_source = source.strip().strip("[]").rstrip(".").lower()
        normalized_dc = hostname.rstrip(".").lower()

        matches = (
            normalized_source == normalized_dc
            or normalized_source.startswith(normalized_dc + ".")
        )

        if not matches:
            try:
                matches = normalized_source in {
                    address.lower() for address in _dc_addresses(hostname)
                }
            except OSError:
                matches = False

        if matches:
            return CheckResult(
                "Time synchronization",
                Status.PASS,
                (
                    "Client time source is the discovered "
                    f"domain controller ({source})."
                ),
            )

        return CheckResult(
            "Time synchronization",
            Status.WARN,
            (
                f"Client time source is '{source}', not the "
                f"discovered domain controller {hostname}."
            ),
            hint=(
                "Verify that the client uses the AD domain "
                "time hierarchy."
            ),
        )

    except (OSError, subprocess.TimeoutExpired, ConfigError) as exc:
        return CheckResult(
            "Time synchronization",
            Status.WARN,
            f"Could not verify the client's time source: {exc}",
            hint="Check the local time service and its status command.",
        )


def _windows_domain_membership() -> tuple[bool, str]:
    command = (
        "$cs = Get-CimInstance Win32_ComputerSystem; "
        "'{0}|{1}' -f $cs.PartOfDomain,$cs.Domain"
    )

    result = _run_command([
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        command,
    ])

    output = (result.stdout or result.stderr).strip()

    if result.returncode != 0:
        raise OSError(
            output or "PowerShell could not read computer domain membership."
        )

    parts = output.split("|", 1)

    if len(parts) != 2:
        raise OSError("Unexpected Windows domain-membership response.")

    return parts[0].strip().lower() == "true", parts[1].strip()


def _linux_domain_membership() -> tuple[bool, Optional[str], str]:
    realm = shutil.which("realm")

    if not realm:
        return False, None, (
            "realmd (realm) is not installed; domain membership "
            "cannot be verified."
        )

    result = _run_command([realm, "list"])
    output = (result.stdout or result.stderr).strip()

    if result.returncode != 0:
        raise OSError(output or "realm list failed.")

    if not output:
        return False, None, "No configured realm was reported by realm list."

    domains = []

    for line in output.splitlines():
        match = re.match(
            r"\s*domain-name:\s*(\S+)\s*$",
            line,
            re.IGNORECASE,
        )

        if match:
            domains.append(match.group(1).rstrip("."))

    if not domains:
        return False, None, (
            "realmd returned configuration, but no domain-name "
            "field was found."
        )

    return True, domains[0], output


def check_ad_domain_membership(
    domain: Optional[str] = None,
) -> CheckResult:
    """Report whether this client is joined to the configured AD domain."""
    try:
        expected = _configured_domain(domain)

        if not expected:
            return CheckResult(
                "Domain membership",
                Status.INFO,
                (
                    "No AD domain is configured; client membership "
                    "was not compared."
                ),
                hint="Configure the intended AD DNS domain.",
            )

        if os.name == "nt":
            joined, detected = _windows_domain_membership()
        else:
            joined, detected, detail = _linux_domain_membership()

            if not joined:
                return CheckResult(
                    "Domain membership",
                    Status.INFO,
                    (
                        "Client domain membership could not be "
                        f"confirmed: {detail}"
                    ),
                    hint=(
                        "Inspect the Linux realmd configuration "
                        "if this client should be domain-joined."
                    ),
                )

        if not joined:
            return CheckResult(
                "Domain membership",
                Status.INFO,
                (
                    "This client is not joined to an Active "
                    f"Directory domain (expected: {expected})."
                ),
            )

        if (detected or "").rstrip(".").lower() == expected.rstrip(".").lower():
            return CheckResult(
                "Domain membership",
                Status.INFO,
                f"Client is joined to the configured AD domain {expected}.",
            )

        return CheckResult(
            "Domain membership",
            Status.INFO,
            (
                f"Client is joined to '{detected}', which does not "
                f"match configured domain '{expected}'."
            ),
            hint="Verify the saved AD domain or the client's domain-join configuration.",
        )

    except (ConfigError, OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult(
            "Domain membership",
            Status.INFO,
            f"Could not determine client domain membership: {exc}",
            hint="Inspect the local domain-membership configuration.",
        )
