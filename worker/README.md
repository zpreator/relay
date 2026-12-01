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
| `login` | Opens the worker's own Chromium profile to sign in to the social sites. | step 5 |
| `once <job>` | Runs one job once (`guard`, `export-cookies`, `instagram --dry-run`, ...). | steps 4–6 |
| `run` | The long-running worker loop started by Task Scheduler. | step 7 |

Config is read from `--config`, then `$RELAY_CONFIG`, then `C:\relay\config.toml`.
