"""Text report generation for grid-pulse diagnostic runs.

The report module is deliberately independent from the menu and console UI.
It accepts the GroupResult objects returned by runner.run_chain(), writes a
human-readable UTF-8 report, and returns the path to the saved file.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
from typing import Iterable, Sequence

from models import GroupResult, Status, worst_status


PROJECT_ROOT = Path(__file__).resolve().parent


def application_directory() -> Path:
    """Return a writable report location for source and frozen executions."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PROJECT_ROOT


DEFAULT_REPORT_DIR = application_directory() / "reports"


_STATUS_LABELS = {
    Status.PASS: "PASS",
    Status.INFO: "INFO",
    Status.WARN: "WARNING",
    Status.FAIL: "FAIL",
    Status.SKIP: "SKIP",
}


def _status_label(status: Status) -> str:
    """Return the report-facing label for a result status."""
    return _STATUS_LABELS.get(status, str(status))


def _count_statuses(groups: Sequence[GroupResult]) -> dict[Status, int]:
    counts = {status: 0 for status in Status}
    for group in groups:
        for check in group.checks:
            counts[check.status] += 1
    return counts


def _overall_status(groups: Sequence[GroupResult]) -> Status:
    """Calculate the overall verdict while ignoring INFO and SKIP results."""
    return worst_status(group.status for group in groups)


def _format_report(groups: Sequence[GroupResult], generated_at: datetime) -> str:
    counts = _count_statuses(groups)
    overall = _overall_status(groups)

    lines = [
        "=" * 72,
        "GRID-PULSE | NETWORK DIAGNOSTIC REPORT",
        "=" * 72,
        f"Generated: {generated_at.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}",
        f"Overall status: {_status_label(overall)}",
        "",
        "SUMMARY",
        "-" * 72,
        f"PASS: {counts[Status.PASS]}    WARNING: {counts[Status.WARN]}    "
        f"FAIL: {counts[Status.FAIL]}",
        f"INFO: {counts[Status.INFO]}    SKIP: {counts[Status.SKIP]}",
        "",
        "DIAGNOSTIC DETAILS",
        "-" * 72,
    ]

    if not groups:
        lines.append("No diagnostic groups were executed.")

    for group_index, group in enumerate(groups, start=1):
        lines.extend(
            [
                "",
                f"[{group_index}] {group.name} — {_status_label(group.status)}",
                "-" * 72,
            ]
        )

        if not group.checks:
            lines.append("  No checks were recorded for this group.")
            continue

        for check in group.checks:
            lines.append(f"  [{_status_label(check.status)}] {check.name}")
            if check.message:
                lines.append(f"      Detail: {check.message}")
            if check.value is not None:
                lines.append(f"      Value: {check.value}")
            if check.hint:
                lines.append(f"      Suggested action: {check.hint}")

    lines.extend(
        [
            "",
            "=" * 72,
            "End of report",
            "=" * 72,
            "",
        ]
    )
    return "\n".join(lines)


def save_report(
    results: Iterable[GroupResult],
    output_dir: str | Path | None = None,
) -> Path:
    """Save diagnostic results as a timestamped UTF-8 text report.

    Args:
        results: GroupResult objects returned by ``runner.run_chain``.
        output_dir: Optional destination directory. Defaults to ``reports``
            beside this module (the project root in the normal layout).

    Returns:
        The path of the report that was written.

    Raises:
        TypeError: If an item is not a GroupResult.
        OSError: If the report directory or file cannot be created.
    """
    groups = tuple(results)
    if not all(isinstance(group, GroupResult) for group in groups):
        raise TypeError("results must contain only GroupResult objects")

    destination = Path(output_dir) if output_dir is not None else DEFAULT_REPORT_DIR
    destination.mkdir(parents=True, exist_ok=True)

    generated_at = datetime.now().astimezone()
    timestamp = generated_at.strftime("%Y%m%d-%H%M%S")
    report_path = destination / f"grid-pulse-report-{timestamp}.txt"

    # Avoid overwriting a report if two runs finish within the same second.
    suffix = 1
    while report_path.exists():
        report_path = destination / f"grid-pulse-report-{timestamp}-{suffix:02d}.txt"
        suffix += 1

    report_text = _format_report(groups, generated_at)
    report_path.write_text(report_text, encoding="utf-8", newline="\n")
    return report_path
