# url-monitor

A cross-platform CLI that polls a URL and notifies you when it goes down,
again if it stays down for a configurable period, and once more when it
recovers (with the total downtime).

Each notification carries the timestamp of the **first** failed poll, so you
always know exactly when the outage began.

Notifications go to:

- the local desktop (macOS Notification Center, Windows Action Center, Linux
  D-Bus), via [`desktop-notifier`](https://github.com/samschott/desktop-notifier);
- a phone, via [ntfy.sh](https://ntfy.sh) (free public server or self-hosted).

---

## Install

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/).

### From a local clone

```sh
git clone https://github.com/anknnnd-ai-companion/monitor.git
cd monitor
uv tool install .
```

### Directly from GitHub (no clone needed)

```sh
# from the default branch
uv tool install "git+https://github.com/anknnnd-ai-companion/monitor"

# from a specific branch
uv tool install "git+https://github.com/anknnnd-ai-companion/monitor@main"

# from a specific commit or tag
uv tool install "git+https://github.com/anknnnd-ai-companion/monitor@v1.0.0"
```

This works identically on macOS, Windows, and Linux — run it on each machine.
`url-monitor` is added to your `PATH` automatically.

### Verify

```sh
url-monitor --version
url-monitor --help
```

### Upgrade

```sh
uv tool upgrade url-monitor

# or re-install from a newer commit
uv tool install --reinstall "git+https://github.com/anknnnd-ai-companion/monitor@main"
```

### Uninstall

```sh
uv tool uninstall url-monitor
```

This removes the binary and its isolated virtual environment completely.
No other files are left behind (see [Files created](#files-created)).

---

## Usage

```sh
url-monitor https://example.com
url-monitor https://api.example.com -i 15s -d 2m
url-monitor https://example.com -n desktop,phone -T my-secret-topic-x7q2
url-monitor https://example.com -n phone -T my-topic                     # phone only
url-monitor https://example.com -U 10m -n none                           # heartbeat every 10m, no notifications
url-monitor http://localhost:1/ -i 2s -d 10s -F 1 -n none               # smoke test
```

Run `url-monitor --help` for the full option list.

### Key options

| Flag | Default | Purpose |
|---|---|---|
| `--interval`, `-i` | `30s` | Poll interval. Accepts `30s`, `5m`, `1h`, `2d`, or bare seconds. |
| `--timeout`, `-t` | `10s` | Per-request timeout. |
| `--down-after`, `-d` | `5m` | Continuous-downtime threshold for the "still down" notification. |
| `--repeat-escalation`, `-D` | `0` | If non-zero, re-send the "still down" notification every N (e.g. `10m`). |
| `--repeat-up`, `-U` | `0` | If non-zero, re-send a "URL UP" heartbeat notification every N while the service stays up (e.g. `10m`). |
| `--method`, `-X` | `GET` | HTTP method (`HEAD` is more polite for liveness checks). |
| `--accept-status`, `-s` | `200-399` | Codes/ranges treated as UP, e.g. `200,204,301-302`. |
| `--failures-to-down`, `-F` | `2` | Consecutive failures before declaring DOWN (debounces flaky links). |
| `--successes-to-up`, `-S` | `1` | Consecutive successes before declaring UP. |
| `--user-agent`, `-a` | `url-monitor/<version>` | User-Agent header. |
| `--header`, `-H` | — | Repeatable. Extra request header: `Key: Value`. |
| `--json-field`, `-j` | — | Extract a JSON field from the response body. SPEC: `path.to.key` or `label=path.to.key`. Repeatable. |
| `--insecure`, `-I` | off | Skip TLS certificate verification. |
| `--notify`, `-n` | `desktop` | Comma-separated channels: `desktop`, `phone`, `desktop,phone`, or `none`. |
| `--ntfy-topic`, `-T` | — | Required when `phone` is in `--notify`. |
| `--ntfy-server`, `-N` | `https://ntfy.sh` | Override for self-hosted ntfy. |
| `--ntfy-priority`, `-P` | `default` | Default priority for non-critical (recovery) phone notifications. |
| `--ntfy-token`, `-A` | — | Bearer token for self-hosted ntfy with auth. |
| `--quiet`, `-q` | off | Suppress console output; notifications still fire. |
| `--log-file`, `-l` | — | Append log events to a file (rotates at 5 MB, 3 backups). |
| `--version`, `-v` | — | Print version and exit. |

---

## Shell autocomplete

url-monitor can install tab completion for bash, zsh, fish, and PowerShell.

```sh
# install completion for your current shell
url-monitor --install-completion

# print the completion script without installing (for manual setup)
url-monitor --show-completion
```

After installing, restart your shell (or `source ~/.bashrc` / `source ~/.zshrc`).
Tab completion covers duration options (`--interval`, `--down-after`, etc.),
`--method`, `--notify` channels, and `--ntfy-priority`.

---

## Phone notifications via ntfy.sh

1. Install the ntfy app (Android: Play Store / F-Droid; iOS: App Store).
2. Pick a long random topic name — on the public `ntfy.sh` server the topic
   name **is** the only thing protecting your messages. Use something like
   `monitor-7f3d9c12a4b8e91f`.
3. Subscribe to that topic in the app.
4. Run with `--notify phone --ntfy-topic monitor-7f3d9c12a4b8e91f` (or add
   `desktop,` to get both channels).

For sensitive environments, self-host ntfy and use `--ntfy-server` plus
`--ntfy-token`.

Down and "still down" notifications are sent at `high` priority. Recovery
notifications use the `--ntfy-priority` level (default: `default`).

---

## What happens on each state change

- **UP → DOWN** (after `--failures-to-down` consecutive failures):
  ```
  URL DOWN: example.com
  Down since 2026-04-30 14:23:11 PDT
  Reason: HTTP 503
  URL: https://example.com/health
  ```
- **DOWN → STILL DOWN** (after `--down-after` of continuous downtime):
  ```
  URL STILL DOWN: example.com
  Down since 2026-04-30 14:23:11 PDT (5m 12s elapsed)
  Last error: Connection refused
  URL: https://example.com/health
  ```
- **DOWN → RECOVERED**:
  ```
  URL RECOVERED: example.com
  Was down since 2026-04-30 14:23:11 PDT
  Total downtime: 7m 41s
  Recovered at: 2026-04-30 14:30:52 PDT
  ```
- **Heartbeat UP** (when `--repeat-up` is set, fires every N seconds while the service stays up):
  ```
  URL UP: example.com
  URL: https://example.com/health
  ```

Ctrl+C stops the loop and prints a session summary (polls, outages, total
downtime, longest outage, uptime %).

---

## JSON field extraction

Use `--json-field` to pull values out of JSON response bodies and include them
in console output and notifications.

### Syntax

```sh
# label defaults to the last path segment ("status")
url-monitor https://example.com/health --json-field status

# explicit label "ver", path build.version
url-monitor https://example.com/health --json-field "ver=build.version"

# repeatable — include as many fields as needed
url-monitor https://example.com/health \
  --json-field status \
  --json-field "ver=build.version"
```

### Console output

Extracted fields are appended inline after the state:

```
[2026-04-30 14:23:11 PDT] UP   status=200 latency=42ms state=UP | status=healthy ver=1.2.3
```

### Notification bodies

Extracted fields appear as labelled lines after the main message:

- **DOWN**
  ```
  URL DOWN: example.com
  Down since 2026-04-30 14:23:11 PDT
  Reason: HTTP 503
  URL: https://example.com/health
  status: degraded
  ver: 1.2.2
  ```

- **STILL DOWN**
  ```
  URL STILL DOWN: example.com
  Down since 2026-04-30 14:23:11 PDT (5m 12s elapsed)
  Last error: HTTP 503
  URL: https://example.com/health
  status: degraded
  ver: 1.2.2
  ```

- **RECOVERED**
  ```
  URL RECOVERED: example.com
  Was down since 2026-04-30 14:23:11 PDT
  Total downtime: 7m 41s
  Recovered at: 2026-04-30 14:30:52 PDT
  status: healthy
  ver: 1.2.3
  ```

### Behaviour contract

- Extraction runs on every poll that receives a response, including non-2xx responses.
- Network failures (no response body) produce no extracted block.
- Each notification shows only the values from the poll that triggered it — no carry-over from previous polls.
- Non-JSON bodies, missing keys, and unreachable paths are silently skipped.
- Only object/dict traversal is supported. Array indexing (e.g. `items.0.name`) is silently dropped.
- Response bodies larger than 1 MB skip extraction entirely.
- Values are truncated at 200 characters with a trailing `…`.
- `--method HEAD` produces no response body; `--json-field` has no effect and logs a warning.

---

## Files created

url-monitor creates **no files** during normal operation unless you use
`--log-file`.

| Path | When created | What it contains |
|---|---|---|
| `PATH` you pass to `--log-file` | Only when flag is used | Rotating text log of all events (INFO+). Rotates at 5 MB, keeps 3 backups (`.1`, `.2`, `.3`). |
| `~/.local/share/uv/tools/url-monitor/` | At install time | The isolated virtual environment created by `uv tool install`. Removed by `uv tool uninstall`. |
| `~/.local/bin/url-monitor` | At install time | The `url-monitor` binary (symlink into the venv). Removed by `uv tool uninstall`. |

No config files, no state/database files, no cache files.

If you want persistent logs, a good default path:

```sh
# Linux / macOS
url-monitor https://example.com --log-file ~/.local/share/url-monitor/monitor.log

# Windows (PowerShell)
url-monitor https://example.com --log-file "$env:APPDATA\url-monitor\monitor.log"
```

---

## Keeping url-monitor running (monitoring the monitor)

url-monitor is a foreground process. To keep it alive across reboots and
auto-restart it if it crashes, use your OS's process supervisor.

### Linux — systemd

Create `~/.config/systemd/user/url-monitor.service`:

```ini
[Unit]
Description=url-monitor: watch https://example.com
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=url-monitor https://example.com \
    --interval 30s \
    --down-after 5m \
    --notify phone \
    --ntfy-topic YOUR_TOPIC \
    --log-file %h/.local/share/url-monitor/monitor.log
Restart=on-failure
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
```

Enable and start:

```sh
systemctl --user daemon-reload
systemctl --user enable --now url-monitor.service
systemctl --user status url-monitor.service
journalctl --user -u url-monitor.service -f    # live logs
```

> **System-wide (all users, survives without login):** place the file in
> `/etc/systemd/system/url-monitor.service`, change `ExecStart` to the full
> path (`/home/user/.local/bin/url-monitor ...`), and use
> `sudo systemctl enable --now url-monitor.service`.

### macOS — launchd

Create `~/Library/LaunchAgents/sh.ntfy.url-monitor.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>sh.ntfy.url-monitor</string>

  <key>ProgramArguments</key>
  <array>
    <string>/Users/YOU/.local/bin/url-monitor</string>
    <string>https://example.com</string>
    <string>--interval</string><string>30s</string>
    <string>--down-after</string><string>5m</string>
    <string>--notify</string><string>phone</string>
    <string>--ntfy-topic</string><string>YOUR_TOPIC</string>
    <string>--log-file</string>
    <string>/Users/YOU/Library/Logs/url-monitor/monitor.log</string>
  </array>

  <key>KeepAlive</key>
  <true/>

  <key>RunAtLoad</key>
  <true/>

  <key>StandardOutPath</key>
  <string>/Users/YOU/Library/Logs/url-monitor/stdout.log</string>

  <key>StandardErrorPath</key>
  <string>/Users/YOU/Library/Logs/url-monitor/stderr.log</string>
</dict>
</plist>
```

Load it:

```sh
mkdir -p ~/Library/Logs/url-monitor
launchctl load ~/Library/LaunchAgents/sh.ntfy.url-monitor.plist
launchctl list | grep url-monitor    # should show a PID
```

Unload: `launchctl unload ~/Library/LaunchAgents/sh.ntfy.url-monitor.plist`

> Replace `/Users/YOU` with your actual home directory (`echo $HOME`).
> Replace `url-monitor` binary path with the output of `which url-monitor`.

### Windows — Task Scheduler

Open PowerShell as Administrator:

```powershell
$action  = New-ScheduledTaskAction `
    -Execute "url-monitor" `
    -Argument "https://example.com --interval 30s --notify phone --ntfy-topic YOUR_TOPIC --log-file $env:APPDATA\url-monitor\monitor.log"

$trigger = New-ScheduledTaskTrigger -AtLogon

$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName "url-monitor" `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -RunLevel Highest

Start-ScheduledTask -TaskName "url-monitor"
```

View logs: `Get-Content "$env:APPDATA\url-monitor\monitor.log" -Wait`

Remove: `Unregister-ScheduledTask -TaskName "url-monitor" -Confirm:$false`

> For system-wide (runs without login), change the trigger to
> `-AtStartup` and run the registration as Administrator.

### Simple fallback (any OS): nohup / screen / tmux

If you just want it to survive a terminal close:

```sh
# Linux / macOS
nohup url-monitor https://example.com --log-file ~/url-monitor.log &
disown

# or inside a tmux/screen session — detach with Ctrl+B D / Ctrl+A D
tmux new-session -d -s mon 'url-monitor https://example.com --log-file ~/url-monitor.log'
```

---

## Per-OS notes

- **macOS**: the first run prompts for notification permission — allow it. The
  notification is attributed to the Python interpreter (cosmetic — unavoidable
  for unsigned CLI tools).
- **Windows**: toasts land in Action Center. **Focus Assist / Do Not Disturb
  will silently swallow them** — disable Focus Assist if you rely on alerts.
- **Linux**: needs a running `org.freedesktop.Notifications` daemon (every
  desktop environment ships one; headless servers don't). When absent, desktop
  notifications are skipped with a warning and polling continues — use
  `--notify phone` on headless boxes.

---

## Development

```sh
git clone https://github.com/anknnnd-ai-companion/monitor.git
cd monitor
uv venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
uv pip install -e .
url-monitor --help
```

Quick downtime smoke test (no notifications):

```sh
url-monitor http://localhost:1/ -i 2s -d 10s --failures-to-down 1 --notify none
```
