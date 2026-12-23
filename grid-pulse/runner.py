"""Chain runner for grid-pulse.

Supports two execution modes:
- Full chain: respects group dependencies and skips dependent groups on failure.
- Isolated group: runs exactly one selected group without upstream groups.

The runner never prints anything. Progress is reported through an optional
callback so the UI remains independent of diagnostic execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from models import CheckResult, GroupResult, Status

CheckOutput = Union[CheckResult, Iterable[CheckResult]]
CheckFn = Callable[[], CheckOutput]
Progress = Callable[[str, str], None]


@dataclass(frozen=True)
class CheckSpec:
    """A named check the runner can execute."""

    name: str
    run: CheckFn


@dataclass(frozen=True)
class GroupSpec:
    """A group of checks and its optional upstream dependency."""

    name: str
    checks: Tuple[CheckSpec, ...]
    requires: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "checks", tuple(self.checks))


def path_to(target: str, groups: Sequence[GroupSpec]) -> List[GroupSpec]:
    """Return the dependency path required to reach a target group."""
    by_name = {group.name: group for group in groups}

    if target not in by_name:
        raise ValueError(f"Unknown group: {target}")

    path: List[GroupSpec] = []
    seen = set()
    name: Optional[str] = target

    while name is not None:
        if name in seen:
            raise ValueError(f"Groups require each other in a loop at: {name}")

        if name not in by_name:
            raise ValueError(f"A group requires an unknown group: {name}")

        seen.add(name)
        group = by_name[name]
        path.append(group)
        name = group.requires

    path.reverse()
    return path


def run_group_isolated(
    group: GroupSpec,
    on_progress: Optional[Progress] = None,
) -> List[GroupResult]:
    """Run exactly one group without executing its upstream groups.

    The group's own checks retain their existing fail-fast behavior.
    The `requires` field is intentionally ignored here: it controls
    orchestration in a full chain, not individual group selection.
    """
    return [_run_group(group, on_progress)]


def run_chain(
    groups: Sequence[GroupSpec],
    on_progress: Optional[Progress] = None,
) -> List[GroupResult]:
    """Run groups in order while respecting their dependencies.

    - A FAIL inside a group skips its remaining checks.
    - A failed group skips every group that requires it.
    - WARN never stops execution.
    - Skipped groups remain in the results.
    """
    _validate(groups)

    results: List[GroupResult] = []
    blocked_by: Dict[str, str] = {}

    for group in groups:
        root = blocked_by.get(group.requires) if group.requires else None

        if root is not None:
            blocked_by[group.name] = root
            results.append(_skipped_group(group, root))
            continue

        result = _run_group(group, on_progress)
        results.append(result)

        if result.status is Status.FAIL:
            blocked_by[group.name] = group.name

    return results


# --- internals ---------------------------------------------------------------


def _validate(groups: Sequence[GroupSpec]) -> None:
    """Validate dependency ordering and reject duplicate group names."""
    earlier = set()

    for group in groups:
        if group.name in earlier:
            raise ValueError(f"Duplicate group name: {group.name}")

        if group.requires is not None and group.requires not in earlier:
            raise ValueError(
                f"Group '{group.name}' requires '{group.requires}', "
                "which must appear earlier in the same run"
            )

        earlier.add(group.name)


def _run_group(
    group: GroupSpec,
    on_progress: Optional[Progress],
) -> GroupResult:
    """Execute checks in one group, stopping after the first failed check."""
    results: List[CheckResult] = []
    failed_check: Optional[str] = None

    for spec in group.checks:
        if failed_check is not None:
            results.append(
                CheckResult(
                    spec.name,
                    Status.SKIP,
                    f"Skipped: {failed_check} failed",
                )
            )
            continue

        produced = _run_check(group.name, spec, on_progress)
        results.extend(produced)

        if any(result.status is Status.FAIL for result in produced):
            failed_check = spec.name

    return GroupResult(group.name, results)


def _run_check(
    group_name: str,
    spec: CheckSpec,
    on_progress: Optional[Progress],
) -> List[CheckResult]:
    """Execute one check and normalize its output."""
    if on_progress is not None:
        on_progress(group_name, spec.name)

    try:
        return _normalize(spec.run())
    except Exception as exc:
        return [
            CheckResult(
                spec.name,
                Status.FAIL,
                f"Check could not run: {exc}",
                hint=(
                    "This may be a problem in grid-pulse itself, "
                    "not on your network."
                ),
            )
        ]


def _normalize(output: object) -> List[CheckResult]:
    """Accept one CheckResult or a non-empty iterable of CheckResults."""
    if isinstance(output, CheckResult):
        return [output]

    if output is None:
        raise TypeError("the check returned nothing")

    results = list(output)

    if not results or not all(
        isinstance(result, CheckResult) for result in results
    ):
        raise TypeError(
            "a check must return a CheckResult "
            "or a non-empty list of them"
        )

    return results


def _skipped_group(
    group: GroupSpec,
    root: str,
) -> GroupResult:
    """Create a result for a group blocked by an upstream failure."""
    return GroupResult(
        group.name,
        [
            CheckResult(
                check.name,
                Status.SKIP,
                f"Skipped: {root} failed",
            )
            for check in group.checks
        ],
    )