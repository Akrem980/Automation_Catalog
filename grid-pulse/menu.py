"""Menu for grid-pulse: choose diagnostics and save the latest report."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from checks import (
    AD_GROUP_NAME,
    PORT_GROUP_NAME,
    build_port_group,
)
from config import ConfigError, load_domain, save_domain
from models import GroupResult, Status, worst_status
from report import save_report
from runner import GroupSpec, run_chain, run_group_isolated
from ui import Console, status_label


PENDING = "PENDING"
READY = "READY"


@dataclass(frozen=True)
class MenuItem:
    label: str
    kind: str
    target: Optional[str] = None


class Session:
    """Remember the latest diagnostic results and group statuses."""

    def __init__(self) -> None:
        self._groups: Dict[str, GroupResult] = {}
        self._full: Optional[Status] = None
        self._latest_results: Optional[Tuple[GroupResult, ...]] = None

    def record(
        self,
        results: Sequence[GroupResult],
        full_run: bool,
    ) -> None:
        recorded = tuple(results)

        for result in recorded:
            self._groups[result.name] = result

        self._latest_results = recorded

        if full_run:
            self._full = worst_status(
                result.status for result in recorded
            )

    @property
    def latest_results(self) -> Optional[Tuple[GroupResult, ...]]:
        """Return the latest completed run, or None if nothing has run."""
        return self._latest_results

    def tag(self, item: MenuItem) -> Optional[str]:
        """Return the status tag for a menu item."""
        if item.kind == "exit":
            return None

        if item.kind == "full":
            return (
                PENDING
                if self._full is None
                else status_label(self._full)
            )

        if item.kind == "report":
            return READY if self._latest_results is not None else PENDING

        result = self._groups.get(item.target or "")
        return PENDING if result is None else status_label(result.status)


def build_menu(groups: Sequence[GroupSpec]) -> List[MenuItem]:
    """Build menu entries from the available diagnostic groups."""
    items = [MenuItem("Run full diagnostics", "full")]

    items += [
        MenuItem(group.name, "group", group.name)
        for group in groups
    ]

    items.append(MenuItem("Save diagnostic report", "report"))
    items.append(MenuItem("Exit", "exit"))

    return items


def _ensure_ad_domain(console: Console) -> bool:
    """Ensure an AD domain is saved before running AD diagnostics."""
    try:
        configured = load_domain()

        if configured:
            console.say(f"Configured AD domain: {configured}")
            return True

        console.say()
        console.say("ACTIVE DIRECTORY CONFIGURATION")
        console.say("Enter the AD DNS domain to diagnose.")
        console.say("Example: akrem.local")

        domain = console.ask("AD domain: ").strip()

        if not domain:
            console.say("Active Directory diagnostics skipped.")
            return False

        settings_path = save_domain(domain)
        normalized = load_domain()

        console.say(f"[PASS] AD domain saved: {normalized}")
        console.say(f"Settings location: {settings_path}")
        return True

    except (ConfigError, OSError, ValueError) as exc:
        console.say(f"[FAIL] Could not configure the AD domain: {exc}")
        return False

    except (EOFError, KeyboardInterrupt):
        console.say()
        console.say("Active Directory configuration cancelled.")
        return False


def _ask_port_target(
    console: Console,
) -> Optional[Tuple[str, int]]:
    """Collect a hostname/IP and TCP port. Return None to skip/cancel."""
    console.say()
    console.say("TCP PORT CHECK")
    console.say("Enter the destination to test.")
    console.say("Leave the hostname empty to skip this check.")

    try:
        host = console.ask("Hostname or IP address: ").strip()

        if not host:
            console.say("Port Check skipped: no target provided.")
            return None

        raw_port = console.ask("TCP port [1-65535]: ").strip()

        if not raw_port.isdigit():
            console.say("Invalid port. Enter a numeric TCP port.")
            return None

        port = int(raw_port)

        if not 1 <= port <= 65535:
            console.say("Invalid port. Valid range: 1-65535.")
            return None

        return host, port

    except (EOFError, KeyboardInterrupt):
        console.say()
        console.say("Port Check cancelled.")
        return None


def _replace_port_group(
    groups: Sequence[GroupSpec],
    host: str,
    port: int,
) -> List[GroupSpec]:
    """Replace the Port Check placeholder with a configured group."""
    configured = []

    for group in groups:
        if group.name == PORT_GROUP_NAME:
            configured.append(build_port_group(host, port))
        else:
            configured.append(group)

    return configured


def _without_group(
    groups: Sequence[GroupSpec],
    group_name: str,
) -> List[GroupSpec]:
    """Return diagnostic groups without the named group."""
    return [
        group
        for group in groups
        if group.name != group_name
    ]


def _select_group(
    groups: Sequence[GroupSpec],
    group_name: str,
) -> List[GroupSpec]:
    """Return exactly the selected group, without its dependencies."""
    return [
        group
        for group in groups
        if group.name == group_name
    ]


def _save_latest_report(
    console: Console,
    session: Session,
) -> None:
    """Confirm and save the latest completed diagnostic run."""
    results = session.latest_results

    if results is None:
        console.say("No diagnostic results are available yet.")
        console.say("Run full diagnostics or an individual group first.")
        return

    console.say()
    console.say("SAVE DIAGNOSTIC REPORT")
    console.say("A UTF-8 text report will be created in the reports folder.")
    console.say("The report contains the latest completed diagnostic run.")

    try:
        confirmation = console.ask(
            "Save this report? [y/N]: "
        ).strip().lower()

    except (EOFError, KeyboardInterrupt):
        console.say()
        console.say("Report saving cancelled.")
        return

    if confirmation not in {"y", "yes"}:
        console.say("Report not saved.")
        return

    try:
        report_path = save_report(results)

    except (OSError, TypeError, ValueError) as exc:
        console.say(f"[FAIL] Could not save diagnostic report: {exc}")
        return

    console.say(f"[PASS] Diagnostic report saved: {report_path}")


def run_menu(
    groups: Sequence[GroupSpec],
    console: Console,
    session: Optional[Session] = None,
) -> None:
    """Show the menu until the technician exits."""
    session = session or Session()
    items = build_menu(groups)

    while True:
        console.show_menu([
            (item.label, session.tag(item))
            for item in items
        ])

        try:
            raw = console.select_prompt(len(items))

        except (EOFError, KeyboardInterrupt):
            console.say()
            return

        if not raw.isdigit() or not 1 <= int(raw) <= len(items):
            console.invalid_option(len(items))
            continue

        item = items[int(raw) - 1]

        if item.kind == "exit":
            return

        if item.kind == "report":
            _save_latest_report(console, session)
            console.pause()
            continue

        _run_item(item, groups, console, session)
        console.pause()


def _run_item(
    item: MenuItem,
    groups: Sequence[GroupSpec],
    console: Console,
    session: Session,
) -> None:
    """Prepare and execute the selected diagnostic mode."""
    run_groups = list(groups)

    if item.kind == "full":
        target = _ask_port_target(console)

        if target is None:
            console.say("Continuing full diagnostics without Port Check.")
            run_groups = _without_group(run_groups, PORT_GROUP_NAME)

        else:
            host, port = target
            run_groups = _replace_port_group(
                run_groups,
                host,
                port,
            )

        if not _ensure_ad_domain(console):
            run_groups = _without_group(
                run_groups,
                AD_GROUP_NAME,
            )

        path = run_groups

    elif item.target == PORT_GROUP_NAME:
        target = _ask_port_target(console)

        if target is None:
            return

        host, port = target
        run_groups = _replace_port_group(
            run_groups,
            host,
            port,
        )

        path = _select_group(run_groups, item.target)

    elif item.target == AD_GROUP_NAME:
        if not _ensure_ad_domain(console):
            return

        path = _select_group(run_groups, item.target)

    else:
        path = _select_group(
            run_groups,
            item.target or "",
        )

    if not path:
        console.say(f"Unknown diagnostic group: {item.target}")
        return

    console.path_notice(item.kind, item.label, path)
    console.prepare_progress(path)

    if item.kind == "full":
        results = run_chain(
            path,
            on_progress=console.progress,
        )
    else:
        results = run_group_isolated(
            path[0],
            on_progress=console.progress,
        )

    session.record(
        results,
        full_run=item.kind == "full",
    )

    console.results(results)