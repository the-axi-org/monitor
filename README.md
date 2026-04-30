# url-monitor

A small cross-platform CLI that polls a URL and notifies you when it goes down,
again if it stays down for a configurable period, and once more when it
recovers (with the total downtime).

Each notification carries the timestamp of the **first** failed poll, so you
always know exactly when the outage began.

Notifications can be delivered to:

- the local desktop (macOS Notification Center, Windows Action Center, Linux
  D-Bus notifications), via [`desktop-notifier`](https://github.com/samschott/desktop-notifier);
- a phone, via [ntfy.sh](https://ntfy.sh) (free public server or self-hosted).

## Install

Requires Python 3.10+.

```sh
uv tool install .
```

Or, from a published wheel (once available):

```sh
uv tool install url-monitor
```

This puts `url-monitor` on your `PATH`.

## Usage

```sh
url-monitor https://example.com
url-monitor https://api.example.com -i 15s -d 2m
url-monitor https://example.com --notify desktop,phone --ntfy-topic my-secret-topic-x7q2
url-monitor https://example.com --notify phone --ntfy-topic my-topic        # phone only (headless server)
url-monitor http://localhost:1/ -i 2s -d 10s --failures-to-down 1 --notify none   # smoke test
```

Run `url-monitor --help` for the full option list.

### Key options

| Flag | Default | Purpose |
|---|---|---|
| `--interval`, `-i` | `30s` | Poll interval. Accepts `30s`, `5m`, `1h`, `2d`, or bare seconds. |
| `--timeout`, `-t` | `10s` | Per-request timeout. |
| `--down-after`, `-d` | `5m` | Continuous-downtime threshold for the "still down" notification. |
| `--repeat-escalation` | `0` | If non-zero, re-send the still-down notification every N. |
| `--method`, `-X` | `GET` | HTTP method (`HEAD` is more polite for liveness). |
| `--accept-status` | `200-399` | Codes/ranges treated as UP, e.g. `200,204,301-302`. |
| `--failures-to-down` | `2` | Consecutive failures before declaring DOWN (debounces flaky links). |
| `--successes-to-up` | `1` | Consecutive successes before declaring UP. |
| `--header`, `-H` | — | Repeatable, `Key: Value`. |
| `--insecure`, `-k` | off | Skip TLS verification. |
| `--notify` | `desktop` | Comma-separated channels: `desktop`, `phone`, both, or `none`. |
| `--ntfy-topic` | — | Required when `phone` is in `--notify`. |
| `--ntfy-server` | `https://ntfy.sh` | Override for self-hosted ntfy. |
| `--ntfy-priority` | `default` | Default priority for non-critical phone notifications. |
| `--ntfy-token` | — | Bearer token for self-hosted ntfy with auth. |
| `--quiet`, `-q` | off | Suppress console output (notifications still fire). |

## Phone notifications via ntfy.sh

1. Install the ntfy app on your phone (Android: Play / F-Droid; iOS: App Store).
2. Pick a long random topic name — on the public `ntfy.sh` server the topic
   name **is** the only thing protecting your messages, so use something like
   `monitor-7f3d9c12a4`.
3. Subscribe to that topic in the app.
4. Run with `--notify phone --ntfy-topic monitor-7f3d9c12a4` (or
   `--notify desktop,phone` for both).

For sensitive deployments, self-host ntfy and use `--ntfy-server` plus
`--ntfy-token`.

Down and "still down" notifications are sent at `high` priority. Recovery
notifications use the priority from `--ntfy-priority` (default).

## Per-OS notes

- **macOS**: the first run prompts for notification permission; allow it. The
  notification is attributed to the Python interpreter (cosmetic — there's no
  way around this for unsigned CLI tools).
- **Windows**: toasts land in Action Center. **Focus Assist / Do Not Disturb
  will silently swallow them** — disable Focus Assist if you want the alerts.
- **Linux**: needs a running notification daemon implementing
  `org.freedesktop.Notifications` (every desktop environment ships one;
  headless servers don't). Without one, desktop notifications are skipped with
  a warning and polling continues — pair with `--notify phone` on headless
  boxes.

## What it does on each transition

- **UP → DOWN** (after `--failures-to-down` consecutive failures):
  *URL DOWN: example.com — Down since 2026-04-30 14:23:11 PDT — Reason: HTTP 503*
- **DOWN → DOWN_ESCALATED** (after `--down-after` of continuous downtime):
  *URL STILL DOWN: example.com — Down since 2026-04-30 14:23:11 PDT (5m12s elapsed) — Last error: …*
- **DOWN/DOWN_ESCALATED → UP** (after `--successes-to-up` successes):
  *URL RECOVERED: example.com — Was down since 2026-04-30 14:23:11 PDT — Total downtime: 7m41s — Recovered at: …*

Ctrl+C stops the loop and prints a summary (polls, outages, total downtime,
longest outage, uptime %).

## Development

```sh
git clone <this repo>
cd monitor
uv venv
uv pip install -e .
url-monitor --help
```
