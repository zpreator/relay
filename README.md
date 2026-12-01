# Relay

A personal "signal terminal": one feed that merges short-form video (CacheCow), news, sports,
friends-and-family updates and technical content, ranked and de-slopped by an LLM.

Status: **frontend only**, running on built-in mock data. The backend (ingest API, Postgres, collectors,
Windows ranking worker) comes next.

## Frontend
Plain HTML/CSS/JS modules in `web/`, no build step. Installable PWA (manifest + service worker).

```sh
python3 -m http.server 8080 -d web   # then open http://localhost:8080
```

- Tabs: MIX, SHORTS, PEOPLE, NEWS, SPORTS, TECH (`#hash` routing, keys 1–6).
- `web/js/config.js` → `mock: true` until the API exists; `?mock=0` / `?mock=1` overrides per visit.
- `?nosw` skips the service worker (handy while developing).
- API contract the backend must implement: [docs/api.md](docs/api.md).

## Deploy
Runs on the sandbox LXC (192.168.0.247) as a docker compose stack on port 3005, served at
https://relay.puzzleshome.com through the Cloudflare tunnel. A systemd timer (`relay-deploy.timer`)
fast-forwards `main` every 2 minutes and rebuilds, so **merging to main deploys**.

## Planned architecture
- **Server (sandbox LXC):** web + API + Postgres/pgvector, media serving, light collectors
  (RSS, Reddit, HN, Bluesky, CacheCow import).
- **Windows box (LAN):** logged-in collectors (Instagram, X, LinkedIn), GPU embeddings and local-LLM
  grading; pauses while a game is running.
