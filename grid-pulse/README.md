# grid-pulse

grid-pulse is a cross-platform, terminal-based network diagnostic tool for
helpdesk and systems-administration troubleshooting. It checks local network
configuration, gateway access, DNS, outbound connectivity, latency, packet
loss, TCP port reachability, and optional Active Directory state.

The application runs diagnostics through a menu, displays progress and
bordered result panels in the terminal, and can save the latest run as a UTF-8
text report.

## Overview

grid-pulse separates diagnostic execution from terminal presentation:

- `main.py` starts the application and wires the registry, menu, and console.
- `checks/` contains platform-specific network and Active Directory checks.
- `runner.py` executes checks and manages dependency and fail-fast behavior.
- `menu.py` provides full and isolated execution modes.
- `ui.py` implements the terminal interface and result display.
- `models.py` defines immutable result and status objects.
- `report.py` creates diagnostic reports.
- `config.py` stores the saved Active Directory domain.

The project uses only the Python standard library. It does not require a
third-party runtime package.

## Key Features

- Interactive terminal menu with numbered options.
- Full diagnostic run with dependency-aware execution.
- Individual diagnostic-group execution.
- Internal fail-fast behavior within a diagnostic group.
- Automatic skipping of dependent groups after an upstream failure.
- Active Directory domain, DNS, DC discovery, hostname resolution, membership,
  and time-source checks.
- Technician-selected TCP Port Check target.
- UTF-8 text report generation.
- Session-local status tags for menu entries.
- Windows and Linux platform-specific implementations where supported.

## Diagnostic Categories

The complete built-in diagnostic registry is:

| Category | Checks |
|---|---|
| Local | Active network interface status; usable IPv4 address assignment |
| Gateway | Default gateway detection; default gateway ping reachability |
| DNS | DNS server configuration; DNS server UDP/53 reachability; resolution of `example.com` |
| Active Directory | Domain membership; AD domain resolution; domain-controller discovery; DC hostname resolution; client time synchronization |
| External | Public IPv4 detection; direct outbound TCP/443 reachability |
| Measurements | Packet loss; average latency; conditional traceroute evidence |
| Port check | User-selected hostname or IP and TCP port connectivity |

### Local checks

- **Network interface status**
  - Windows: reads active, non-loopback network adapters through PowerShell.
  - Linux: reads active interfaces and IPv4 data through `ip -j`.
- **IP address assignment**
  - Finds a usable IPv4 host address.
  - Reports APIPA/link-local addresses as failures for assignment purposes.
  - Reports other unusable or invalid addresses separately.

### Gateway checks

- Detects the lowest-metric usable IPv4 default route.
- Uses PowerShell route queries on Windows and `iproute2` JSON route output on
  Linux.
- Pings the detected gateway.
- Gateway ping failures are warnings because routers and firewalls may block
  ICMP.

### DNS checks

- Reads configured IPv4 DNS servers:
  - Windows through `Get-DnsClientServerAddress`.
  - Linux through `/etc/resolv.conf`.
- Sends a small UDP DNS query to port 53 and validates the transaction ID,
  response flag, and protocol response.
- Resolves `example.com` through the machine's configured resolver.

### External checks

- **Public IP detection** queries:
  - `https://api.ipify.org`
  - `https://checkip.amazonaws.com`
- The public-IP result is informational on success and warning on failure.
- **Internet reachability** attempts direct TCP connections to:
  - `1.1.1.1:443`
  - `9.9.9.9:443`
- It succeeds on the first reachable target.

### Measurement checks

- Runs 50 ICMP probes against `1.1.1.1`.
- If the primary target has 100% loss, it may try `8.8.8.8`.
- Packet loss thresholds:
  - `0%`: PASS
  - Greater than `0%` and below `5%`: WARN
  - `5%` or greater: FAIL
- Latency is calculated from observed replies:
  - 100 ms or less: PASS
  - Greater than 100 ms and up to 500 ms: WARN
  - Greater than 500 ms: FAIL
- Traceroute evidence is included informationally when packet loss is greater
  than zero and a traceroute utility is available.
- `ping` and `tracert`/`traceroute` availability varies by platform and system
  configuration.

### Port Check

The menu prompts for a destination hostname or IP address and a TCP port in the
range `1-65535`. The resulting group makes one TCP connection with a
three-second timeout.

Leaving the hostname empty skips the Port Check. Invalid ports are rejected
before execution.

### Active Directory checks

Active Directory diagnostics are read-only: they do not authenticate, join or
leave a domain, or change domain configuration.

The registered AD workflow runs in this order:

1. Domain membership
2. AD domain resolution
3. Domain-controller discovery
4. Domain-controller hostname resolution
5. Time synchronization

It uses DNS over UDP and system tools to:

- Compare the configured domain with Windows computer-domain state or Linux
  `realm` state.
- Resolve the configured AD domain.
- Query
  `_ldap._tcp.dc._msdcs.<configured-domain>` for LDAP SRV records.
- Select the lowest-priority DC and use weighted selection among equal-priority
  candidates.
- Resolve the selected DC hostname.
- Compare the Windows Time or Linux chrony selected source with the discovered
  DC.

On Windows, membership uses `Win32_ComputerSystem` through PowerShell and time
status uses `w32tm /query /source`.

On Linux, membership uses `realm list` and time status uses `chronyc -n sources`
when available.

The module also contains `check_ad_dc_services()`, which can test LDAP,
Kerberos, SMB, RPC, LDAPS, Global Catalog, and Global Catalog over SSL ports.
That helper is tested but is not currently registered as a check in
`CORE_GROUPS` or the menu.

## Diagnostic Engine

Each group is represented by a `GroupSpec` containing an ordered tuple of
`CheckSpec` objects. A check accepts no arguments and returns either one
`CheckResult` or a non-empty iterable of `CheckResult` objects.

The runner normalizes check output and converts exceptions or invalid output
into a failed `CheckResult`. `_normalize()` rejects `None`, empty iterables,
and iterables containing values other than `CheckResult`.

### Fail-fast behavior

Inside a group, the runner stops at the first `FAIL` and creates `SKIP`
results for later checks in that group. `WARN` and `INFO` do not stop execution.

A failed group also blocks groups that depend on it during a full run.

### Full diagnostics

The full diagnostics menu entry prompts for:

1. A Port Check target.
2. An optional saved or newly entered AD domain.

If no Port Check target is provided, Port Check is omitted from the run.
If no AD domain is configured or entered, Active Directory is omitted from the
run.

The core dependency chain is:

```text
Local
  -> Gateway
       -> DNS
            -> Active Directory
            -> External
                 -> Measurements
                 -> Port check
```

The runner validates the group order and rejects:

- Duplicate group names.
- Dependencies that refer to groups not present earlier in the run.
- Circular dependencies.

If an upstream group fails, dependent groups receive `SKIP` results and are not
executed.

### Individual group execution

Selecting a diagnostic category executes exactly that group:

- It ignores that group's `requires` dependency.
- It does not run upstream groups.
- It retains fail-fast behavior within the selected group.
- Port Check prompts for a target before execution.
- Active Directory prompts for or loads the configured domain before execution.

## Progress and Reporting

Before each check starts, `runner.py` invokes the optional progress callback.
The terminal implementation renders an animated 30-character progress bar
under the current group heading. This progress UI is presentation-only and is
not an event-driven completion calculation.

The UI displays bordered diagnostic groups and an overall result summary.
Menu entries show `PENDING`, `READY`, or status tags based on the latest run.

Saving a report writes a timestamped UTF-8 text file to:

```text
<grid-pulse-project-directory>/reports/grid-pulse-report-<timestamp>.txt
```

When running from `grid-pulse.exe`, reports are created in a `reports`
directory beside the executable.

The report includes overall status, result counts, group statuses, check
messages, measured values, and hints.

## Result Status Codes

| Status | Meaning |
|---|---|
| `PASS` | The check confirms the tested condition |
| `INFO` | The check provides information but makes no health judgment |
| `WARN` | The result needs review; no confirmed failure is assumed |
| `FAIL` | The check found a failed condition or could not run successfully |
| `SKIP` | The check was not executed, usually because of fail-fast or dependency blocking |

Statuses are ordered as:

```text
SKIP < INFO < PASS < WARN < FAIL
```

Only judging statuses (`PASS`, `WARN`, and `FAIL`) determine a group's worst
status. `SKIP` and `INFO` are ignored. A group with only skipped or
informational results is `SKIP`. The full-run overall status similarly uses
only judging group statuses.

The terminal overall summary is:

- `READY` for PASS
- `DEGRADED / REVIEW` for WARN
- `ISSUES DETECTED` for FAIL
- `NO JUDGING RESULTS` when only `INFO` or `SKIP` results are present

## Technology Stack

- Python 3.10 or newer is required by the source syntax, including
  `X | Y` union types and current built-in generic annotations.
- Standard library modules include `socket`, `subprocess`, `urllib`, `json`,
  `pathlib`, `dataclasses`, `enum`, and `unittest`.
- No third-party Python dependencies are declared or imported.
- PyInstaller is a build-time-only dependency. It is declared in
  `requirements.txt`; it is not imported by normal diagnostic execution.
- ANSI terminal formatting and Unicode menu icons are used in the interface.

## Project Structure

```text
grid-pulse/
├── main.py                 # Application entry point
├── build.py                # Windows PyInstaller build script
├── requirements.txt        # Build-time PyInstaller dependency
├── .gitignore              # Excludes generated build and report artifacts
├── menu.py                 # Interactive menu and execution preparation
├── runner.py               # Chain, isolated execution, and fail-fast engine
├── ui.py                   # Terminal rendering and progress display
├── models.py               # CheckResult and GroupResult status models
├── report.py               # UTF-8 text report generation
├── config.py               # AD domain persistence
├── checks/
│   ├── __init__.py         # Diagnostic registry and group definitions
│   ├── local.py            # Interfaces and IPv4 assignment
│   ├── gateway.py          # Routing and gateway reachability
│   ├── dns.py              # DNS settings, UDP reachability, resolution
│   ├── external.py         # Public IP and outbound TCP connectivity
│   ├── measurements.py     # Ping, latency, loss, and traceroute
│   ├── ports.py            # Technician-selected TCP target
│   ├── ad.py               # AD DNS, discovery, and DC service helpers
│   └── ad_client.py        # AD membership and time-source checks
└── tests/
    ├── test_runner.py      # Isolation and dependency execution
    ├── test_ad.py          # AD DNS and DC service behavior
    └── test_ad_client.py   # AD client membership and time checks
```

Generated packaging directories are:

```text
build/  # Temporary PyInstaller work files
dist/   # Contains grid-pulse.exe after a successful build
```

Generated `__pycache__/` and `reports/` directories are runtime artifacts,
not source dependencies.

## Prerequisites

### Common requirements

- Python 3.10 or newer.
- A terminal with ANSI escape-sequence support for the intended presentation.
- Network access for external checks and public-IP providers.

### Windows

- PowerShell or PowerShell 7 for the Windows local, gateway, DNS, and
  membership checks.
- `ping.exe` for gateway and measurement checks.
- `tracert.exe` is optional for traceroute evidence.
- `w32tm.exe` for Windows AD time-source verification.

### Linux

- `ip` from `iproute2` for local interface and gateway checks.
- `ping` for gateway and measurement checks.
- `traceroute` is optional for traceroute evidence.
- `/etc/resolv.conf` must be readable for configured-DNS checks.
- `realm` is optional for domain-membership verification.
- `chronyc` is optional for AD time-source verification.

On unsupported operating systems, supported OS branches return warnings or
failures according to each check.

### Active Directory environments

AD checks are optional. When using them, provide a valid fully qualified
domain name, such as:

```text
example.com
```

The machine should use DNS resolvers that can resolve the Active Directory
domain and `_ldap._tcp.dc._msdcs` SRV records. The saved domain is stored outside
the project directory in the platform-specific application configuration folder:

- Windows: `%APPDATA%\grid-pulse\settings.json`
- Linux: `${XDG_CONFIG_HOME:-~/.config}/grid-pulse/settings.json`

## Installation

Run grid-pulse directly from the project directory. The runtime uses only
Python's standard library.

```bash
cd /path/to/grid-pulse
python main.py
```

On Windows, the equivalent command is:

```powershell
cd C:\path\to\grid-pulse
python main.py
```

### Optional virtual environment

Virtual environments are supported, but no third-party runtime dependencies
need to be installed.

Windows:

```powershell
py -3.10 -m venv .venv
.venv\Scripts\activate
python main.py
```

Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 main.py
```

## Building the Windows Executable

PyInstaller is used only as a build-time tool. It bundles the Python runtime
and grid-pulse's required Python modules into a single console executable.
It does not bundle external Windows utilities such as PowerShell, `ping`,
`tracert`, or `w32tm`.

Install build dependencies in a Windows virtual environment:

```powershell
py -3.14 -m venv .venv
.venv\Scripts\activate
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
```

Build the executable:

```powershell
py build.py
```

The build script creates:

```text
dist\grid-pulse.exe
build\  Temporary PyInstaller work directory
```

The executable is console-mode only. It does not use a windowed application
entry point.

Alternatively, use PyInstaller directly:

```powershell
py -m PyInstaller --name grid-pulse --console --onefile --noconfirm --clean main.py
```

The maintainable `build.py` interface is preferred because it applies the
project's `dist/`, `build/`, and executable naming consistently.

### Running the standalone executable

From Command Prompt or PowerShell:

```powershell
cd dist
.\grid-pulse.exe
```

Python does not need to be installed on the machine running the executable.
External commands and network resources must still be available.

AD settings continue to use the platform's user configuration directory,
not a settings file bundled inside the executable.

## Usage

Start the application:

```bash
python main.py
```

Choose a numbered menu item:

```text
1. Run full diagnostics
2. Local
3. Gateway
4. DNS
5. Active Directory
6. External
7. Measurements
8. Port check
9. Save diagnostic report
10. Exit
```

Actual menu numbering is generated dynamically and may vary only if the
registry changes.

### Full run example

1. Select **Run full diagnostics**.
2. Enter a Port Check hostname or IP and port, or leave the hostname empty.
3. Enter or confirm the AD domain, or leave it empty to omit AD checks.
4. Review the execution-path box and diagnostic results.
5. Return to the menu and select **Save diagnostic report**.

### Isolated run example

1. Select an individual category.
2. For **Port check**, enter the destination.
3. For **Active Directory**, enter or load the configured domain.
4. Only the selected group executes.

## Terminal Interface

The interface includes:

- A gradient ASCII banner.
- A bordered 86-character menu layout.
- Status badges for completed and pending menu entries.
- Icons for menu actions and diagnostic categories.
- A diagnostic execution-path box.
- ANSI-colored, animated per-check progress bars.
- Bordered group results and hints.
- A final overall-status summary.

Use a terminal with Unicode and ANSI support for the intended appearance.

## Configuration

### Active Directory domain

The menu handles domain configuration:

- If `settings.json` contains a valid domain, it is reused.
- If no domain exists, the menu asks for one.
- The domain is normalized to lowercase and trailing-root dots are removed.
- Valid values contain at least two DNS labels and only letters, digits, and
  internal hyphens.

An existing settings file with invalid JSON or an invalid domain is reported
as a configuration error rather than silently replaced.

To remove or change the saved domain, edit or delete the platform-specific
`settings.json` file and rerun the application.

When running from a source checkout, reports are written to `reports/` beside
the project files. When running `dist\grid-pulse.exe`, reports are written to
`reports/` beside the executable.

## Testing

The project uses Python's built-in `unittest` framework.

Run the complete suite from the `grid-pulse` directory:

```bash
python -m unittest discover -s tests -v
```

Run a single test module:

```bash
python -m unittest tests.test_runner -v
python -m unittest tests.test_ad -v
python -m unittest tests.test_ad_client -v
```

Compile every Python source file:

```bash
python -m compileall -q .
```

Test coverage includes:

- Individual-group isolation.
- Internal fail-fast behavior.
- Dependency ordering.
- Skipping dependent groups after failure.
- Active Directory DNS parsing and protocol validation.
- DNS timeout and malformed-response handling.
- DC service reachability and required/optional status behavior.
- DC hostname resolution and SRV selection.
- Windows and Linux AD client-state branches.

## Limitations and Known Issues

- The progress bar is an animated presentation callback and is not currently
  based on measured check completion events.
- External public-IP checks require HTTPS connectivity and can be blocked by
  firewalls or proxies.
- Public-IP lookup is not required to make the internet-reachability check
  pass.
- Internet reachability uses direct TCP/443 to public IP addresses and does not
  verify DNS or HTTP application behavior.
- DNS reachability uses UDP/53. A successful protocol response proves reachability
  even if the queried name returns an error status.
- Packet-loss and latency tests require ICMP and may produce inconclusive
  results when ICMP is filtered.
- The 50-probe measurement can take substantially longer than a simple
  reachability check.
- `check_ad_dc_services()` exists and is tested, but it is not included in the
  current AD menu workflow.
- macOS and other operating systems do not have dedicated OS branches for all
  local and gateway collectors.
- Report saving records the latest completed run held in the menu session;
  it is not a persistent historical database.
- Reports are only created when the user chooses the save option.
- No command-line flags or non-interactive batch mode are implemented.
- PyInstaller bundles the Python runtime and imported Python modules, but it
  does not bundle external system utilities or guarantee that target network,
  DNS, firewall, or proxy environments permit every check.

## Future Development

The following are ideas only and are not implemented in the current project:

- Accurate event-driven progress based on check lifecycle.
- Additional OS support, especially macOS.
- Adding the DC service probe to the registered Active Directory workflow.
- Configurable measurement targets and thresholds.
- Command-line arguments and non-interactive automation.
- JSON or HTML report formats.
- Persistent report or run history.
- A formal test for every diagnostic module.

## License

No `LICENSE`, `COPYING`, or license metadata was found in the project.
Use and redistribution terms are therefore not specified by a repository
license.