# grid-pulse

Terminal network diagnostics for helpdesk and sysadmin work. grid-pulse checks a machine layer by layer, shows where the problem starts, and can save the results as a report. It includes an optional Active Directory module.

Built with the Python standard library only, for Windows and Linux.

## Quick start

Requires Python 3.10 or newer.

```bash
cd grid-pulse
python main.py      # use python3 on Linux
```

## What it checks

| Group | Checks | Runs after (full run) |
|---|---|---|
| Local | Active network interface, usable IPv4 address | – |
| Gateway | Default gateway detection and ping | Local |
| DNS | Server configuration, server reachability, name resolution | Gateway |
| Active Directory | Domain membership, domain resolution, DC discovery, DC hostname, time source | DNS |
| External | Public IP, internet reachability (TCP 443) | DNS |
| Measurements | Packet loss and latency, traceroute if packets are lost | External |
| Port check | TCP connection to a host and port you choose | External |

## Usage

The menu offers:

- **Run full diagnostics:** runs the groups in dependency order. You can leave the port target or AD domain empty to skip that group.
- **A single group:** runs only that group, without the groups it depends on.
- **Save diagnostic report:** writes the latest run to a text file in `reports/`.

Within a group, the first failed check skips the rest. In a full run, a failed group also skips the groups that depend on it.

## Results

| Status | Meaning |
|---|---|
| `PASS` | The condition is confirmed |
| `INFO` | Information only |
| `WARN` | Worth reviewing, not a confirmed failure |
| `FAIL` | The check failed or could not run |
| `SKIP` | The check was not run |

### Measurement thresholds

50 pings are sent to `1.1.1.1`, with `8.8.8.8` as a fallback if there are no replies.

| Measure | PASS | WARN | FAIL |
|---|---|---|---|
| Packet loss | 0% | above 0%, below 5% | 5% or more |
| Average latency | up to 100 ms | above 100 ms, up to 500 ms | above 500 ms |

## Active Directory

On first use, grid-pulse asks for the domain name (for example `akrem.local`) and saves it:

- Windows: `%APPDATA%\grid-pulse\settings.json`
- Linux: `~/.config/grid-pulse/settings.json` (or under `$XDG_CONFIG_HOME`)

To change the domain, edit or delete that file. The AD checks are read-only.

## System tools used

- **Windows:** PowerShell, `ping`, `tracert`, `w32tm`
- **Linux:** `ip`, `ping`, and optionally `traceroute`, `realm`, `chronyc`

## Build a Windows executable

```powershell
py -m pip install pyinstaller
py build.py
```

The result is `dist\grid-pulse.exe`, which runs without Python installed. Its reports are saved in a `reports` folder beside it.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Project layout

```text
grid-pulse/
├── checks/
│   ├── __init__.py       # group definitions
│   ├── ad.py             # AD domain and DC checks
│   ├── ad_client.py      # AD membership and time source
│   ├── dns.py
│   ├── external.py
│   ├── gateway.py
│   ├── local.py
│   ├── measurements.py
│   └── ports.py
├── tests/
│   ├── test_ad.py
│   ├── test_ad_client.py
│   └── test_runner.py
├── .gitignore
├── build.py              # PyInstaller build
├── config.py             # saved AD domain
├── main.py               # entry point
├── menu.py               # menu and run modes
├── models.py             # result types
├── README.md
├── report.py             # text reports
├── runner.py             # dependencies and fail-fast
└── ui.py                 # terminal interface
```

## Limitations

- Ping may be blocked by firewalls, which affects the gateway and measurement results.
- The progress bar is an animation, not a measure of real progress.
- There are no command-line arguments; everything runs from the menu.
