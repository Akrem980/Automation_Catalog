"""Result model for grid-pulse.

This module only describes *what a result looks like*. It knows nothing about
networking, menus or printing, so checks, the chain runner and the report can
all depend on it without depending on each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Iterable, Optional, Tuple


class Status(IntEnum):
    """Outcome of a check or a group, ordered by severity.

    Because this is an IntEnum, statuses can be compared and passed to max():
    SKIP < INFO < PASS < WARN < FAIL.

    SKIP and INFO never judge health, so they are left out when a group's
    status is worked out and when pass/warning/fail totals are counted.
    """

    SKIP = 0   # not run (an earlier group failed, or nothing to test)
    INFO = 1   # informational line with no verdict (for example the OS name)
    PASS = 2
    WARN = 3   # shown to the user as WARNING
    FAIL = 4


# Statuses that say nothing about health.
NON_JUDGING = frozenset({Status.SKIP, Status.INFO})


def worst_status(statuses: Iterable[Status]) -> Status:
    """The most severe judging status; SKIP when nothing was judged.

    Used for a group's status and for the overall status of a full run.
    """
    judged = [s for s in statuses if s not in NON_JUDGING]
    return max(judged) if judged else Status.SKIP


@dataclass(frozen=True)
class CheckResult:
    """What one check reports. Immutable once created."""

    name: str
    status: Status
    message: str = ""
    hint: str = ""
    # Optional measured number (loss %, latency in ms, ...). Checks that do
    # not measure anything leave it as None.
    value: Optional[float] = None


@dataclass(frozen=True)
class GroupResult:
    """What one group reports: its checks, and a status derived from them."""

    name: str
    checks: Tuple[CheckResult, ...] = ()

    def __post_init__(self) -> None:
        # Accept any list/iterable of results, but always store a tuple so the
        # group cannot be changed after it is built (frozen only protects the
        # attribute itself, not a list stored inside it).
        object.__setattr__(self, "checks", tuple(self.checks))

    @property
    def status(self) -> Status:
        """Worst result wins; skipped and informational checks are ignored.

        - Any FAIL makes the group FAIL, otherwise any WARN makes it WARN.
        - If nothing was judged (every check skipped or informational, or the
          group has no checks), the group is SKIP: nothing was tested, so it
          must never read as PASS.
        """
        return worst_status(c.status for c in self.checks)