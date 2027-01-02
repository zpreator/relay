# Relay API contract (frontend ⇄ backend)

All endpoints are same-origin under `/api`, behind Cloudflare Access (cookie auth, no in-app login).
Times are ISO 8601 UTC. Media is served by the backend under `/media/...` (range requests for video).

## GET /api/feed?tab=&cursor=&limit=&source=&heads=
`tab`: `mixed | shorts | personal | news | sports | tech`. Returns ranked items, best first.

```json
{ "items": [Item], "next_cursor": "opaque-string-or-null" }
```
`next_cursor: null` means caught up (UI shows END OF TRANSMISSION).
`source` returns only that source's posts (send it again with its cursor). `heads=N` adds
`"sources": [{source, count, items: [first N], next_cursor}]` so the app can switch sources instantly.

`GET /api/thumb/<name>?w=640|1080` is a small WebP copy of a collected photo; `media[].thumb` holds its address.

### Item
| field | type | notes |
|---|---|---|
| `id` | string | stable, unique |
| `kind` | `post \| short \| event \| cluster \| brief \| score` | picks the card layout |
| `source` | `x \| instagram \| reddit \| linkedin \| bluesky \| hn \| arxiv \| rss \| tiktok \| youtube \| espn \| wire` | |
| `tabs` | string[] | which tabs it belongs to |
| `posted_at` | ISO time | |
| `author` | `{name, handle?, avatar?}` | `handle` enables MUTE |
| `title` | string? | articles, reddit, HN, papers |
| `text` | string? | plain text; no HTML |
| `url` | string? | original post (http/https) |
| `media` | `[{type: "image"\|"video", url, thumb?, poster?, alt?, w?, h?, role?}]` | `role: "map"` is a Strava route map |
| `metrics` | `{likes?, comments?, reposts?, score?}` | Strava adds `sport, distance_m, moving_s, elev_m, location, highlight`; only `highlight: true` is shown |
| `discovery` | bool | not from a followed account |
| `llm` | `{quality?: 1-5, summary?, why?, tags?: string[]}` | from the ranking worker |
| `event` | `{label}` | kind=event, e.g. `ENGAGEMENT`, `NEW ROLE` |
| `cluster` | `{breaking?: bool, sources: [{name, headline, url}]}` | kind=cluster |
| `brief` | `{sections: [{heading, bullets: string[]}], footer?}` | kind=brief |
| `score` | `{league, status: "live"\|"final"\|"scheduled", period?, home: {name, score, record?}, away: {...}}` | kind=score |

Long `text` (>420 chars) with an `llm.summary` shows the summary first and collapses the text.

## GET /api/status
```json
{
  "next_sweep": "time",
  "priority": "2 PERSONAL EVENTS",
  "collectors": [{"id", "name", "node": "SRV|WIN", "last_run", "items_24h", "state": "ok|stale|down"}],
  "worker": {"node", "state": "running|paused|down", "note?", "queue"}
}
```

## POST /api/feedback
`{ "item_id": "...", "action": "up|unup|down|undo|more|mute|unmute|open", "author?": "@handle" }` → `{ "ok": true }`

## POST /api/seen
`{ "item_ids": ["..."] }` → 204. Sent in batches every ~5 s; an item counts as seen after 1.2 s on screen.
