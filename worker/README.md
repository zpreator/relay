# relay-worker

The Windows side of Relay: collectors that need a logged-in browser (Instagram, X, LinkedIn).
It only makes outgoing calls to the server over the LAN; nothing listens on Windows.
The LLM layer (embeddings + grading) is on hold for now.

## Setup (on the Windows PC)

```powershell
C:\relay\venv\Scripts\python.exe -m pip install -r C:\relay\app\worker\requirements.txt
$env:PLAYWRIGHT_BROWSERS_PATH = 'C:\relay\browsers'   # shared by all Windows users; the worker sets this itself
C:\relay\venv\Scripts\python.exe -m playwright install chromium
Copy-Item C:\relay\app\worker\config.toml.example C:\relay\config.toml
```

## Commands

Run from `C:\relay\app\worker`:

```powershell
C:\relay\venv\Scripts\python.exe -m relay_worker doctor
```

| Command | What it does | Status |
| --- | --- | --- |
| `doctor` | Checks Python, packages, Chromium, config, GPU, folders, token file and server. Changes nothing, prints no secrets. | built |
| `login` | Opens the worker's own Chromium profile (visible) on the Instagram, X, LinkedIn, Reddit and Strava sign-in pages; waits until you close it. Run as `relay`. | built |
| `once export-cookies` | Writes the profile's cookies for those sites to `C:\relay\secrets\cookies.txt` (Netscape format, for gallery-dl) and prints a count and signed-in yes/no per site, never values. Run as `relay`. | built |
| `once <collector> --dry-run` | `instagram`, `x` (Following), `x-foryou`, `linkedin`: read the feed headless, write posts to `C:\relay\logs\dryrun\` and the captured JSON to `logs\snapshots\`; sends nothing. Run as `relay`. | built |
| `once <collector>` | The same collection, then uploads media, sends the posts to the server and a heartbeat. Run as `relay`. | built |
| `once guard` | Takes two game-guard readings and prints the decision (games running, GPU %, RUNNING or PAUSED). | built |
| `run` | The long-running worker: heartbeat every 60 s, game guard every 30 s, collectors on their schedule. Task Scheduler starts it at boot. Logs to `C:\relay\logs\worker.log`. | built |

Config is read from `--config`, then `$RELAY_CONFIG`, then `C:\relay\config.toml`.
After `pip install -e C:\relay\app\worker`, `relay-worker <command>` works from any folder.

## Signing in (as the relay user)

Chromium encrypts saved cookies with the Windows user's own key, so the profile in `C:\relay\profile`
must only ever be opened as `relay`; `login` and `export-cookies` refuse to run as anyone else.
From your own account:

```powershell
runas /user:relay "cmd /k C:\relay\venv\Scripts\relay-worker.exe login && C:\relay\venv\Scripts\relay-worker.exe once export-cookies"
```

Enter the relay password, sign in to the three sites in the window that opens, dismiss any pop-ups
(Instagram's "Turn on Notifications": Not Now), close it, and the second window shows the cookie
counts. Redo this whenever a collector reports `LOGIN NEEDED` or `BLOCKED BY POP-UP`.

## Collectors

Read-only: open the feed, select the tab (X only), scroll with random pauses. No likes, follows,
posts, or other clicks. Each run stops at once on a sign-in wall or CAPTCHA (`LOGIN NEEDED`), an
HTTP 429 (`RATE LIMITED`), or a pop-up Escape can't close (`BLOCKED BY POP-UP`). Messaging
responses (DMs, inboxes, contact pickers) are never parsed or saved.

With `[collect] follow_only = true` (the default), suggested posts are dropped before any media is
downloaded, Reddit skips `r/popular`, and X For You is off.

Photos are taken about 1,080 pixels wide, because full-size originals are slow to load in the app.

| Collector | Where posts come from | Cap |
| --- | --- | --- |
| `instagram` | Home feed: JSON embedded in the page, then `/api/graphql` pages | 60 |
| `x` / `x-foryou` | `HomeLatestTimeline` / `HomeTimeline` GraphQL (both the format before and after X's new web app of 2026-12-31); quoted and reposted tweets stay inside their post | 150 / 100 |
| `linkedin` | Page markup (feed cards and their screen-reader labels): LinkedIn's web app sends no feed JSON. Ids, links and times come from the post id encoded in each card; text behind "…more" may be cut short | 80 |
| `reddit` | Reddit's own JSON listings, fetched through the signed-in browser (no scrolling, no API key): home feed and each subreddit from the settings page, plus `r/popular` as discovery (Reddit refuses topic search to a browser session). Skips stickied, NSFW, promoted and avoided-topic posts. At most 40 listing requests per run, 2 s apart, then the comment threads of up to 40 posts (new ones first, then ones that grew by half); every 2 hours | 25 per listing |
| `strava` | Friends' activities from the dashboard's following feed (the same JSON the page loads when you scroll, read from the top, up to 4 pages), with the route map, place, distance, moving time, elevation, kudos and photos. Only outdoor activities with photos and a name of their own become posts; plus your own activities from the last 30 days (training page JSON) sent as `self`, which count toward goals but don't show as posts. Never gives kudos, comments or follows; every 3 hours | 4 feed pages, 3 training pages |

## Following lists

`once following <x | instagram | linkedin | strava> [--dry-run]` reads the accounts you follow and sends them to
`/api/worker/following`. It runs only when asked, one site per run, up to 3,000 accounts, and prints the number read
next to the count the site shows. It never clicks inside a list, where the buttons unfollow people. A dry run sends
nothing and writes the list to `logs\dryrun\`; names never go to `worker.log`.

## The worker loop and the scheduled task

`run` keeps one collector running at a time. Schedules are `[schedule.runs_per_day]` in
`C:\relay\config.toml` (instagram 4, x 8, x-foryou 0, linkedin 2, reddit 12, strava 8; 0 turns one off), each run jittered by
±20 minutes, with 2–5 minutes between runs. Run history and the next due time live in
`C:\relay\state\collectors.json`.

- **LOGIN NEEDED** or a pop-up: that collector stops until you run `login` again as relay, which
  makes it due straight away.
- **Rate limited:** waits at least 6 hours. **Server unreachable:** retries in 30 minutes.
- **Profile in use** (you have `login` open): retries in 10 minutes.

**Game guard.** A game counts as running when a process named in `[guard] games` runs, or when the GPU
stays above `gpu_busy_percent` (70%; the median of five samples) on two checks 30 s apart. Ordinary
desktop use on this PC reaches about 45%. The worker then reports **paused, GAME DETECTED** in the
heartbeat, and resumes 10 minutes after the last sign of a game. Collectors keep running; they barely
use the GPU. With the LLM layer on, pausing also stops ranking and unloads the Ollama models.

**Scheduled task.** In an admin PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File C:\relay\app\worker\install-task.ps1
```

It asks for relay's password (Task Scheduler stores it so the worker runs with nobody signed in), and
registers **Relay Worker**:

- runs as relay, one minute after boot;
- is re-checked every 5 minutes, so a crashed worker comes back;
- runs at below-normal priority with no time limit.

It records what it changed in `C:\relay\logs\changes.md`. To pause the worker, use
`Disable-ScheduledTask 'Relay Worker'`; to remove it, run `install-task.ps1 -Remove`.
