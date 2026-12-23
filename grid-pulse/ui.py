"""Terminal presentation helpers adapted from AIVISION-DEVOPS-LAB v3.

The palette, ANSI handling, display-width calculations, banner gradient,
boxes, menu, status rows, and progress rendering intentionally retain the
Spring Boot Lab presentation conventions.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import time
import unicodedata
from typing import Any, Iterable, Optional, Sequence

RESET = "\033[0m"
BOLD = "\033[1m"
ACCENT = "\033[38;2;255;92;141m"
BORDER = "\033[38;2;133;163;178m"
CYAN = BORDER
LIGHT_CYAN = "\033[38;2;154;232;216m"
BRIGHT_CYAN = "\033[38;2;133;163;178m"
WHITE = "\033[38;2;233;216;200m"
DIM = "\033[38;2;107;131;144m"
INFO = "\033[38;2;133;163;178m"
SKIP = "\033[38;2;107;131;144m"
GREEN = "\033[38;2;154;232;216m"
YELLOW = "\033[38;2;233;216;200m"
RED = "\033[38;2;255;92;141m"
STRAWBERRY = "\033[38;2;255;92;141m"
EGGPLANT = "\033[38;2;115;37;83m"
BACKGROUND = "\033[48;2;20;32;48m"

ANSI_RE = re.compile(r"\033\[[0-9;]*m")
ZERO_WIDTH_CHARS = {"\u200d", "\ufe0e", "\ufe0f"}

GRID_BANNER = ["""
 ██████╗ ██████╗ ██╗██████╗       ██████╗ ██╗   ██╗██╗     ███████╗███████╗
██╔════╝ ██╔══██╗██║██╔══██╗      ██╔══██╗██║   ██║██║     ██╔════╝██╔════╝
██║  ███╗██████╔╝██║██║  ██║█████╗██████╔╝██║   ██║██║     ███████╗█████╗  
██║   ██║██╔══██╗██║██║  ██║╚════╝██╔═══╝ ██║   ██║██║     ╚════██║██╔══╝  
╚██████╔╝██║  ██║██║██████╔╝      ██║     ╚██████╔╝███████╗███████║███████╗
 ╚═════╝ ╚═╝  ╚═╝╚═╝╚═════╝       ╚═╝      ╚═════╝ ╚══════╝╚══════╝╚══════╝
"""]


def enable_windows_ansi() -> None:
    if os.name == "nt":
        os.system("")
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, OSError, ValueError):
            pass


def char_width(ch: str) -> int:
    if ch in ZERO_WIDTH_CHARS:
        return 0
    code = ord(ch)
    if (
        0x1F300 <= code <= 0x1FAFF
        or 0x2600 <= code <= 0x27BF
        or 0x2300 <= code <= 0x23FF
    ):
        return 2
    if unicodedata.east_asian_width(ch) in ("F", "W"):
        return 2
    return 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in ANSI_RE.sub("", text))


def pad_line(left: str, right: str, inner_width: int) -> str:
    gap = inner_width - display_width(left) - display_width(right)
    if gap < 1:
        gap = 1
    return f"{left}{' ' * gap}{right}"


def gradient_banner(lines: list[str]) -> None:
    if not lines:
        return
    palette = [
        (255, 92, 141),
        (115, 37, 83),
        (133, 163, 178),
    ]
    max_width = max(len(line) for line in lines)
    segments = len(palette) - 1
    for line in lines:
        colored_line = []
        for x, char in enumerate(line):
            if char.isspace():
                colored_line.append(char)
                continue
            t = x / max(max_width - 1, 1)
            scaled = t * segments
            idx = min(int(scaled), segments - 1)
            local_t = scaled - idx
            r1, g1, b1 = palette[idx]
            r2, g2, b2 = palette[idx + 1]
            r = int(r1 + (r2 - r1) * local_t)
            g = int(g1 + (g2 - g1) * local_t)
            b = int(b1 + (b2 - b1) * local_t)
            colored_line.append(
                f"\033[38;2;{r};{g};{b}m{char}"
            )
        print("".join(colored_line) + RESET)


def show_banner() -> None:
    enable_windows_ansi()
    gradient_banner(GRID_BANNER)


def show_description() -> None:
    desc = (
        f"{DIM}[+] A cross-platform network diagnostics tool for helpdesk and\n"
        "    sysadmin troubleshooting. It checks local configuration, gateway\n"
        "    access, DNS, internet connectivity, latency, packet loss, and TCP\n"
        "    service availability with clear statuses and actionable guidance."
        f"{RESET}\n"
    )
    print(desc)


def status_label(status: Any) -> str:
    """Return the compact status tag used by menu entries and reports."""
    name = getattr(status, "name", str(status)).upper()
    aliases = {
        "WARNING": "WARN",
        "SUCCESS": "PASS",
        "ERROR": "FAIL",
    }
    return aliases.get(name, name)


def _status_color(status: Any) -> str:
    label = status_label(status)
    return {
        "PASS": GREEN,
        "INFO": INFO,
        "WARN": YELLOW,
        "FAIL": RED,
        "SKIP": SKIP,
        "PENDING": YELLOW,
        "READY": GREEN,
        "COMPLETED": GREEN,
        "FAILED": RED,
    }.get(label, WHITE)


def _tag(status: Any) -> str:
    label = status_label(status)
    return f"{CYAN}[{RESET} {BOLD}{_status_color(label)}{label}{RESET} {CYAN}]{RESET}  "


def _gradient_fill(
    filled_length: int,
    total_length: int,
    fill: str,
) -> str:
    if filled_length <= 0:
        return ""
    palette = [
        (133, 163, 178),
        (154, 232, 216),
        (233, 216, 200),
    ]
    denom = max(total_length - 1, 1)
    parts = []
    for idx in range(filled_length):
        t = idx / denom
        scaled = t * (len(palette) - 1)
        segment = min(int(scaled), len(palette) - 2)
        local_t = scaled - segment
        start_rgb = palette[segment]
        end_rgb = palette[segment + 1]
        rgb = tuple(
            round(
                start_rgb[channel]
                + (
                    end_rgb[channel]
                    - start_rgb[channel]
                ) * local_t
            )
            for channel in range(3)
        )
        parts.append(
            f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m{fill}"
        )
    return "".join(parts) + RESET


def show_progress_bar(
    total: int = 50,
    prefix: str = "",
    length: int = 30,
    fill: str = "█",
    show_percentage: bool = True,
) -> None:
    print()
    for i in range(total + 1):
        pct = 100.0 * (i / float(total))
        filled = int(length * i // total)
        colored = _gradient_fill(filled, length, fill)
        empty = f"{DIM}{'-' * (length - filled)}{RESET}"
        pct_color = GREEN if i == total else LIGHT_CYAN
        line = (
            f"\r  {WHITE}{prefix}{RESET} "
            f"{CYAN}|{RESET}{colored}{empty}{CYAN}|{RESET}"
        )
        if show_percentage:
            line += f" {BOLD}{pct_color}{pct:.1f}%{RESET}"
        sys.stdout.write(line)
        sys.stdout.flush()
        time.sleep(0.012)
    print("\n")


def _clip(
    text: str,
    limit: int,
    keep_end: bool = False,
) -> str:
    if len(text) <= limit:
        return text
    if keep_end:
        return "..." + text[-(limit - 3):]
    return text[:limit - 3] + "..."


def _clip_plain(text: str, limit: int) -> str:
    """Clip plain text by terminal display width, not character count."""
    plain = ANSI_RE.sub("", str(text))
    if display_width(plain) <= limit:
        return plain
    if limit <= 3:
        return plain[:limit]
    result = ""
    used = 0
    for char in plain:
        width = char_width(char)
        if used + width > limit - 3:
            break
        result += char
        used += width
    return result + "..."


def _wrap_plain(text: str, width: int) -> list[str]:
    """Wrap text by terminal display width without truncation."""
    if width <= 0:
        return [str(text)]
    words = str(text).split()
    if not words:
        return [""]

    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            if display_width(word) <= width:
                current = word
                continue

            part = ""
            for char in word:
                char_width_value = char_width(char)
                if display_width(part) + char_width_value > width:
                    if part:
                        lines.append(part)
                    part = char
                else:
                    part += char
            if part:
                current = part
            continue

        candidate = current + " " + word
        if display_width(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            if display_width(word) <= width:
                current = word
                continue

            part = ""
            for char in word:
                char_width_value = char_width(char)
                if display_width(part) + char_width_value > width:
                    if part:
                        lines.append(part)
                    part = char
                else:
                    part += char
            current = part

    if current:
        lines.append(current)
    return lines


def _box(
    title: str,
    rows: list[str],
    width: int = 86,
) -> list[str]:
    inner = width - 2
    title_limit = max(8, inner - 8)
    title = _clip_plain(title, title_limit)
    dashes = width - (1 + 3 + len(title) + 1 + 1)
    dashes = max(0, dashes)
    top = (
        f"{CYAN}┌── {RESET}"
        f"{BOLD}{ACCENT}{title}{RESET} "
        f"{CYAN}{'─' * dashes}┐{RESET}"
    )
    lines = [top]
    for row in rows:
        lines.append(
            f"{CYAN}│{RESET}"
            f"{pad_line(row, '', inner)}"
            f"{CYAN}│{RESET}"
        )
    lines.append(f"{CYAN}└{'─' * inner}┘{RESET}")
    return lines


def _status_row(
    status: str,
    name: str,
    details: str = "",
    inner: int = 84,
) -> str:
    color = _status_color(status)
    prefix_len = 2 + len(status) + 2 + 1
    if name:
        prefix_len += len(name) + 2
    room = inner - prefix_len - 1
    is_path = (
        details[1:3] == ":\\"
        or (" " not in details and "\\" in details)
    )
    details = _clip(details, max(12, room), keep_end=is_path)
    row = f"  {color}[{status}]{RESET} "
    if name:
        row += f"{WHITE}{name}{RESET}: "
    return row + f"{DIM}{details}{RESET}"


def _check_rows(
    status: str,
    name: str,
    details: str = "",
    content_width: int = 82,
) -> list[str]:
    """Format one check across one or more wrapped result-box lines."""
    color = _status_color(status)
    plain_prefix = f"  [{status}] "
    if name:
        plain_prefix += f"{name}: "
    prefix = f"  {color}[{status}]{RESET} "
    if name:
        prefix += f"{WHITE}{name}{RESET}: "

    if not details:
        return [prefix]

    prefix_width = display_width(plain_prefix)
    first_width = max(1, content_width - prefix_width)
    wrapped = _wrap_plain(details, first_width)

    if not wrapped:
        return [prefix]

    rows = [
        prefix + f"{DIM}{wrapped[0]}{RESET}"
    ]
    continuation_indent = " " * prefix_width
    for line in wrapped[1:]:
        rows.append(
            f"{continuation_indent}{DIM}{line}{RESET}"
        )
    return rows


def _hint_rows(hint: str, content_width: int = 82) -> list[str]:
    """Wrap an actionable hint beneath its check."""
    plain_prefix = "       Hint: "
    prefix_width = len(plain_prefix)
    wrapped = _wrap_plain(hint, max(1, content_width - prefix_width))
    return [
        f"{plain_prefix}{DIM}{line}{RESET}"
        if index == 0
        else f"{' ' * prefix_width}{DIM}{line}{RESET}"
        for index, line in enumerate(wrapped)
    ]


def _title_border(
    title: str,
    width: int,
    border_color: str = BORDER,
    title_color: str = ACCENT,
) -> str:
    """Render a full-width title border without truncating the title."""
    plain_prefix = "┌─── "
    plain_suffix = "───┐"
    title_width = display_width(title)
    dashes = max(
        1,
        width
        - display_width(plain_prefix)
        - title_width
        - 1
        - display_width(plain_suffix),
    )
    return (
        f"{border_color}{plain_prefix}{RESET}"
        f"{BOLD}{title_color}{title}{RESET} "
        f"{border_color}{'─' * dashes}{plain_suffix}{RESET}"
    )


def _bordered_rows(
    title: str,
    rows: Sequence[str],
    width: int,
    border_color: str = CYAN,
) -> list[str]:
    """Render wrapped ANSI-aware rows inside a fixed-width box."""
    content_width = width - 4
    if title == "OVERALL RESULT":
        title_color = border_color
    else:
        title_color = ACCENT
    lines = [_title_border(title, width, border_color, title_color)]
    for row in rows:
        plain = ANSI_RE.sub("", str(row))
        if display_width(plain) > content_width:
            wrapped_rows = _wrap_plain(plain, content_width)
        else:
            wrapped_rows = [row]
        for wrapped_row in wrapped_rows:
            wrapped_plain = ANSI_RE.sub("", str(wrapped_row))
            lines.append(
                f"{border_color}│{RESET} "
                f"{wrapped_row}"
                f"{' ' * max(0, content_width - display_width(wrapped_plain))}"
                f" {border_color}│{RESET}"
            )
    lines.append(
        f"{border_color}└"
        f"{'─' * (width - 2)}"
        f"┘{RESET}"
    )
    return lines


def _print_result(
    ok: bool,
    success_msg: str,
    fail_msg: str,
) -> None:
    print()
    print(
        f"{GREEN if ok else RED}>> "
        f"{success_msg if ok else fail_msg}{RESET}"
    )
    print()


class Console:
    """Consistent terminal output used by the diagnostic menu."""

    def __init__(self, width: Optional[int] = None) -> None:
        del width
        enable_windows_ansi()
        self.width = 86
        self.inner_width = self.width - 2
        self._progress_groups: dict[str, list[str]] = {}
        self._progress_order: list[str] = []
        self._progress_rendered_groups: set[str] = set()
        self._progress_current_group: Optional[str] = None
        self._progress_supports_cursor_updates = (
            bool(getattr(sys.stdout, "isatty", lambda: False)())
        )

    def banner(self) -> None:
        show_banner()

    def description(self) -> None:
        show_description()

    def say(self, message: str = "") -> None:
        print(message)

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def select_prompt(self, maximum: int) -> str:
        return input(
            f" {YELLOW}👉{RESET} {WHITE}"
            f"Select an option [1-{maximum}]:{RESET} "
        ).strip()

    def pause(self) -> None:
        try:
            input(f"\n{DIM}Press Enter to continue...{RESET}")
        except (EOFError, KeyboardInterrupt):
            pass

    def confirm(self, message: str) -> bool:
        prompt = (
            f"\n{YELLOW}{message} [y/N]: {RESET}"
        )
        try:
            answer = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            self.say()
            return False
        return answer in {"y", "yes"}

    def invalid_option(self, maximum: int) -> None:
        print(
            f"\n{RED}>> Invalid Option: "
            f"Please choose a number between 1 and {maximum}.{RESET}"
        )
        self.pause()

    def show_progress_bar(
        self,
        total: int = 50,
        prefix: str = "",
        length: int = 30,
        fill: str = "█",
        show_percentage: bool = True,
    ) -> None:
        show_progress_bar(
            total,
            prefix,
            length,
            fill,
            show_percentage,
        )

    def prepare_progress(self, groups: Sequence[Any]) -> None:
        """Capture group/check order for one heading per diagnostic group."""
        self._progress_groups = {}
        self._progress_order = []
        self._progress_rendered_groups = set()
        self._progress_current_group = None

        for group in groups:
            group_name = str(getattr(group, "name", group))
            checks = getattr(group, "checks", ())
            check_names = [
                str(getattr(check, "name", check))
                for check in checks
            ]
            self._progress_groups[group_name] = check_names
            if group_name not in self._progress_order:
                self._progress_order.append(group_name)

    def _animate_check_line(
        self,
        group_name: str,
        check_name: str,
    ) -> None:
        """Animate one check line beneath an already-rendered group heading."""
        for i in range(51):
            pct = 100.0 * (i / 50)
            filled = int(30 * i // 50)
            colored = _gradient_fill(filled, 30, "█")
            empty = f"{DIM}{'-' * (30 - filled)}{RESET}"
            pct_color = GREEN if i == 50 else LIGHT_CYAN
            sys.stdout.write(
                f"\r  {WHITE}{check_name}{RESET}  "
                f"{CYAN}|{RESET}{colored}{empty}{CYAN}|{RESET} "
                f"{BOLD}{pct_color}{pct:.1f}%{RESET}"
            )
            sys.stdout.flush()
            time.sleep(0.012)
        sys.stdout.write("\n")
        sys.stdout.flush()

    def progress(self, *args: Any, **kwargs: Any) -> None:
        """Adapt Spring Boot progress-bar styling to runner callbacks."""
        values = list(args)
        group_name = kwargs.get("group") or kwargs.get("group_name")
        check_name = kwargs.get("check") or kwargs.get("name")
        strings = [value for value in values if isinstance(value, str)]

        if group_name is None and strings:
            group_name = strings[0]
        if check_name is None and len(strings) >= 2:
            check_name = strings[1]

        group_name = str(group_name or "Diagnostic")
        check_name = str(check_name or "Running check")

        if group_name not in self._progress_rendered_groups:
            if self._progress_current_group is not None:
                sys.stdout.write("\n")
            print(f"{BOLD}{ACCENT}>>>{RESET} {BOLD}{ACCENT}{group_name}{RESET}")
            self._progress_rendered_groups.add(group_name)
        elif group_name != self._progress_current_group:
            sys.stdout.write("\n")
            print(f"{BOLD}{ACCENT}>>>{RESET} {BOLD}{ACCENT}{group_name}{RESET}")
        elif self._progress_current_group == group_name:
            sys.stdout.write("\n")

        self._progress_current_group = group_name
        self._animate_check_line(group_name, check_name)

    def show_menu(
        self,
        items: Sequence[tuple[str, Optional[str]]],
    ) -> None:
        icons = {
            "Run full diagnostics": "📋",
            "Local": "🖥️",
            "Gateway": "🌐",
            "DNS": "🔎",
            "External": "🌍",
            "Measurements": "📈",
            "Port check": "🔌",
            "Save diagnostic report": "💾",
            "Exit": "❌",
        }
        width = 86
        inner = width - 2
        title = " GRID-PULSE DIAGNOSTICS "
        left_dashes = (inner - len(title)) // 2
        right_dashes = inner - len(title) - left_dashes

        print()
        print(
            f"{CYAN}┌{'─' * left_dashes}{RESET}"
            f"{BOLD}{ACCENT}{title}{RESET}"
            f"{CYAN}{'─' * right_dashes}┐{RESET}"
        )

        for index, (label, status) in enumerate(items, 1):
            icon = icons.get(label, "🧩")
            left = (
                f"  {CYAN}[{index}]{RESET}  "
                f"{icon}  {WHITE}{label}{RESET}"
            )
            if status:
                badge_text = status_label(status)
                right = (
                    f"{CYAN}[{RESET} "
                    f"{BOLD}{_status_color(badge_text)}"
                    f"{badge_text}{RESET} "
                    f"{CYAN}]{RESET}  "
                )
            else:
                right = ""
            print(
                f"{CYAN}│{RESET}"
                f"{pad_line(left, right, inner)}"
                f"{CYAN}│{RESET}"
            )

        brief_label = " SYSTEM BRIEF "
        print(
            f"{CYAN}├─{RESET}{ACCENT}{brief_label}{RESET}"
            f"{CYAN}{'─' * (inner - 1 - len(brief_label))}┤{RESET}"
        )

        os_name = platform.system() or "Unknown"
        brief = (
            f"  {DIM}OS:{RESET} {WHITE}{os_name}{RESET}  "
            f"{CYAN}|{RESET}  "
            f"{DIM}Tool:{RESET} {ACCENT}GRID-PULSE{RESET}  "
            f"{CYAN}|{RESET}  "
            f"{DIM}Mode:{RESET} {WHITE}Terminal{RESET}"
        )
        print(
            f"{CYAN}│{RESET}"
            f"{pad_line(brief, '', inner)}"
            f"{CYAN}│{RESET}"
        )

        brief2 = (
            f"  {DIM}Checks:{RESET} {WHITE}Standard library{RESET}  "
            f"{CYAN}|{RESET}  "
            f"{DIM}Design:{RESET} {ACCENT}AIVISION{RESET}"
        )
        print(
            f"{CYAN}│{RESET}"
            f"{pad_line(brief2, '', inner)}"
            f"{CYAN}│{RESET}"
        )
        print(f"{CYAN}└{'─' * inner}┘{RESET}\n")

    def path_notice(
        self,
        kind: str,
        label: str,
        path: Sequence[Any],
    ) -> None:
        del kind
        names = [
            getattr(group, "name", str(group))
            for group in path
        ]
        if not names:
            names = ["No diagnostic groups selected"]
        rows = [
            _status_row("INFO", "Mode", label),
            _status_row(
                "INFO",
                "Execution order",
                " -> ".join(names),
            ),
        ]
        print()
        for line in _box("DIAGNOSTIC PATH", rows):
            print(line)

    def results(self, groups: Sequence[Any]) -> None:
        """Display one bordered box per diagnostic group and an overall box."""
        print()
        width = max(72, min(shutil.get_terminal_size((88, 24)).columns, 110))
        inner_width = width - 4
        content_width = inner_width - 2
        total_counts = {
            "PASS": 0,
            "FAIL": 0,
            "WARN": 0,
            "INFO": 0,
            "SKIP": 0,
        }

        print()
        for line in _bordered_rows(
            "GRID-PULSE DIAGNOSTICS REPORT",
            [],
            width,
            CYAN,
        ):
            print(line)

        for group in groups:
            group_name = getattr(group, "name", "Diagnostic group")
            rows = []
            checks = getattr(group, "checks", ()) or ()
            for check in checks:
                status = status_label(
                    getattr(check, "status", "INFO")
                )
                total_counts[status] = (
                    total_counts.get(status, 0) + 1
                )
                name = str(getattr(check, "name", "Check"))
                message = str(getattr(check, "message", ""))
                value = getattr(check, "value", None)
                detail = message
                if value is not None:
                    detail = (
                        f"{detail} | value: {value}"
                        if detail
                        else f"value: {value}"
                    )
                rows.extend(
                    _check_rows(status, name, detail, content_width)
                )
                hint = getattr(check, "hint", "")
                if hint:
                    rows.extend(
                        _hint_rows(hint, content_width)
                    )

            if not rows:
                rows.extend(
                    _check_rows("SKIP", "No checks", "", content_width)
                )

            print()
            for line in _bordered_rows(
                str(group_name).upper(),
                rows,
                width,
                CYAN,
            ):
                print(line)

        judged = [
            getattr(group, "status", "INFO")
            for group in groups
        ]
        names = [status_label(value) for value in judged]
        if "FAIL" in names:
            overall_name = "FAIL"
            overall_word = "ISSUES DETECTED"
        elif "WARN" in names:
            overall_name = "WARN"
            overall_word = "DEGRADED / REVIEW"
        elif "PASS" in names:
            overall_name = "PASS"
            overall_word = "READY"
        else:
            overall_name = "INFO"
            overall_word = "NO JUDGING RESULTS"

        counts = (
            f"{total_counts['PASS']} passed, "
            f"{total_counts['FAIL']} failed, "
            f"{total_counts['WARN']} warnings"
        )
        summary = (
            f"  [{overall_name}] OVERALL: {overall_word} ({counts})"
        )
        if total_counts["INFO"] or total_counts["SKIP"]:
            summary += (
                f" | {total_counts['INFO']} informational, "
                f"{total_counts['SKIP']} skipped"
            )

        summary_rows = []
        summary_wrapped = _wrap_plain(summary, content_width)
        for index, line in enumerate(summary_wrapped):
            if index == 0:
                summary_rows.append(
                    f"  {_status_color(overall_name)}"
                    f"[{overall_name}]{RESET} "
                    f"{WHITE}OVERALL: {overall_word}{RESET} "
                    f"{DIM}({counts}){RESET}"
                )
            else:
                summary_rows.append(
                    f"{DIM}{line}{RESET}"
                )

        print()
        for line in _bordered_rows(
            "OVERALL RESULT",
            summary_rows,
            width,
            _status_color(overall_name),
        ):
            print(line)
