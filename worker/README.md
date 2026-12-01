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
| `login` | Opens the worker's own Chromium profile (visible) on the Instagram, X and LinkedIn sign-in pages; waits until you close it. Run as `relay`. | built |
| `once export-cookies` | Writes the profile's cookies for those sites to `C:\relay\secrets\cookies.txt` (Netscape format, for gallery-dl) and prints a count and signed-in yes/no per site, never values. Run as `relay`. | built |
| `once <other job>` | `guard`, `instagram --dry-run`, ... | steps 4, 6 |
| `run` | The long-running worker loop started by Task Scheduler. | step 7 |

Config is read from `--config`, then `$RELAY_CONFIG`, then `C:\relay\config.toml`.
After `pip install -e C:\relay\app\worker`, `relay-worker <command>` works from any folder.

## Signing in (as the relay user)

Chromium encrypts saved cookies with the Windows user's own key, so the profile in `C:\relay\profile`
must only ever be opened as `relay`; `login` and `export-cookies` refuse to run as anyone else.
From your own account:

```powershell
runas /user:relay "cmd /k C:\relay\venv\Scripts\relay-worker.exe login && C:\relay\venv\Scripts\relay-worker.exe once export-cookies"
```

Enter the relay password, sign in to the three sites in the window that opens, close it, and the
second window shows the cookie counts. Redo this whenever a collector reports `LOGIN NEEDED`.
