"""Packet-loss, latency, and conditional traceroute measurements.

The checks use the operating system's ping utility because it is available on
standard Windows and Linux installations. Output is parsed only for numeric
measurements, avoiding dependence on translated summary labels.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from typing import List, Optional, Tuple

from models import CheckResult, Status

PRIMARY_TARGET = "1.1.1.1"
FALLBACK_TARGET = "8.8.8.8"
PING_COUNT = 50
PING_TIMEOUT_MS = 1000
COMMAND_TIMEOUT_SECONDS = 65
TRACEROUTE_MAX_HOPS = 12
TRACEROUTE_TIMEOUT_SECONDS = 20

# Windows and Linux localize the words around these numbers, but the numeric
# percentage and reply-time tokens remain parseable.
_LOSS_PERCENT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_REPLY_TIME_RE = re.compile(
    r"(?:time|temps)\s*[=<]\s*(\d+(?:[.,]\d+)?)\s*ms\b", re.IGNORECASE
)


def _run_command(command: List[str], timeout: int) -> subprocess.CompletedProcess:
    """Run a diagnostic command without relying on the system's locale."""
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _ping_command(target: str) -> List[str]:
    """Build a numeric-output ping command for the current operating system."""
    system = platform.system().lower()
    ping = shutil.which("ping")
    if not ping:
        raise FileNotFoundError("The ping utility is not available")

    if system == "windows":
        return [ping, "-n", str(PING_COUNT), "-w", str(PING_TIMEOUT_MS), target]
    if system == "linux":
        return [ping, "-n", "-c", str(PING_COUNT), "-W", "1", target]
    raise OSError(f"Unsupported operating system: {platform.system()}")


def _parse_ping_output(output: str) -> Tuple[float, List[float]]:
    """Return packet-loss percentage and observed reply times in milliseconds."""
    loss_matches = _LOSS_PERCENT_RE.findall(output)
    if not loss_matches:
        raise ValueError("Ping output did not contain a packet-loss percentage")

    # The ping summary contains one percentage. Taking the last percentage is
    # defensive in case a platform adds another percentage earlier in output.
    loss_percent = float(loss_matches[-1].replace(",", "."))
    if not 0.0 <= loss_percent <= 100.0:
        raise ValueError("Ping returned an invalid packet-loss percentage")

    reply_times = [
        float(value.replace(",", "."))
        for value in _REPLY_TIME_RE.findall(output)
    ]
    return loss_percent, reply_times


def _probe(target: str) -> Tuple[float, List[float], str]:
    """Ping one target and parse its packet loss and reply times."""
    command = _ping_command(target)
    completed = _run_command(command, COMMAND_TIMEOUT_SECONDS)
    output = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    if not output.strip():
        raise RuntimeError("Ping returned no output")

    try:
        loss_percent, reply_times = _parse_ping_output(output)
    except ValueError as exc:
        detail = output.strip().replace("\r", " ").replace("\n", " | ")
        if not detail:
            detail = "Ping did not provide a measurable summary."
        raise RuntimeError(f"Could not interpret ping output: {detail[:350]}") from exc
    return loss_percent, reply_times, output


def _run_traceroute(target: str) -> str:
    """Run a short numeric traceroute and return a compact diagnostic summary."""
    system = platform.system().lower()
    if system == "windows":
        executable = shutil.which("tracert")
        if not executable:
            return "Traceroute utility (tracert) is not available; no route details collected."
        command = [executable, "-d", "-h", str(TRACEROUTE_MAX_HOPS), "-w", "700", target]
    elif system == "linux":
        executable = shutil.which("traceroute")
        if not executable:
            return "Traceroute utility is not installed; no route details collected."
        command = [executable, "-n", "-m", str(TRACEROUTE_MAX_HOPS), "-w", "1", target]
    else:
        return f"Traceroute is not supported on {platform.system()}."

    try:
        completed = _run_command(command, TRACEROUTE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return "Traceroute exceeded its time limit; partial route information was unavailable."
    except OSError as exc:
        return f"Traceroute could not run: {exc}"

    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    # Keep the report readable; the first line is normally the command header.
    useful_lines = lines[: min(len(lines), 9)]
    if not useful_lines:
        detail = completed.stderr.strip() or "Traceroute returned no route information."
        return detail[:500]
    return " | ".join(useful_lines)[:900]


def check_packet_loss_and_latency() -> List[CheckResult]:
    """Measure packet loss and average latency, with fallback and conditional trace."""
    attempts: List[Tuple[str, float, List[float]]] = []
    errors: List[str] = []

    for target in (PRIMARY_TARGET, FALLBACK_TARGET):
        try:
            loss_percent, reply_times, _ = _probe(target)
            attempts.append((target, loss_percent, reply_times))
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
            errors.append(f"{target}: {str(exc).strip() or exc.__class__.__name__}")
            # A failed command is not proof of packet loss. Stop rather than
            # pretending that the fallback was triggered by zero replies.
            break

        # The fallback is specifically for a target that receives no replies.
        if loss_percent < 100.0:
            break

    if not attempts:
        detail = "; ".join(errors) or "No probe result was available."
        return [
            CheckResult(
                "Packet loss",
                Status.FAIL,
                f"Could not perform the ICMP measurement. {detail}",
                hint="Check that ping is installed and permitted, then retry.",
            ),
            CheckResult("Average latency", Status.SKIP, "Skipped: no valid ping measurement."),
        ]

    target, loss_percent, reply_times = attempts[-1]

    # Both targets receiving no replies is inconclusive: ICMP may be filtered.
    # If the fallback itself could not be executed, one silent target is not
    # enough evidence to call the connection lost either.
    if loss_percent >= 100.0 and (
        (len(attempts) == 2 and attempts[0][1] >= 100.0)
        or (len(attempts) == 1 and bool(errors))
    ):
        return [
            CheckResult(
                "Packet loss",
                Status.WARN,
                f"No ICMP replies were received from {PRIMARY_TARGET} or {FALLBACK_TARGET}; "
                "the result is inconclusive because ICMP may be blocked.",
                hint="Do not interpret this alone as proof that internet connectivity is unavailable.",
                value=100.0,
            ),
            CheckResult(
                "Average latency",
                Status.SKIP,
                "Latency could not be measured because neither target replied.",
            ),
        ]

    if loss_percent >= 5.0:
        loss_status = Status.FAIL
    elif loss_percent > 0.0:
        loss_status = Status.WARN
    else:
        loss_status = Status.PASS

    loss_result = CheckResult(
        "Packet loss",
        loss_status,
        f"{loss_percent:g}% packet loss measured against {target} ({PING_COUNT} probes).",
        hint=(
            "Packet loss of 5% or more can significantly affect network applications. "
            "Check Wi-Fi signal, cabling, congestion, and the local network path."
            if loss_status is not Status.PASS
            else "No packet loss was observed during this measurement."
        ),
        value=loss_percent,
    )

    if reply_times:
        average_ms = sum(reply_times) / len(reply_times)
        if average_ms > 500.0:
            latency_status = Status.FAIL
        elif average_ms > 100.0:
            latency_status = Status.WARN
        else:
            latency_status = Status.PASS
        latency_result = CheckResult(
            "Average latency",
            latency_status,
            f"Average response time: {average_ms:.2f} ms ({len(reply_times)} replies, target {target}).",
            hint=(
                "High latency can affect interactive applications. Compare with a wired connection "
                "and check congestion or routing."
                if latency_status is not Status.PASS
                else "Average latency is within the configured threshold."
            ),
            value=average_ms,
        )
    else:
        latency_result = CheckResult(
            "Average latency",
            Status.SKIP,
            "Latency could not be calculated because no reply times were present in the ping output.",
        )

    results = [loss_result, latency_result]
    if loss_percent > 0.0:
        trace = _run_traceroute(target)
        results.append(
            CheckResult(
                "Traceroute evidence",
                Status.INFO,
                f"Traceroute to {target}: {trace}",
            )
        )
    return results
