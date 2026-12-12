# System and Agents telemetry

## Integrate with MyPlace

- Include the router in `create_app`: `from .telemetry import create_router as telemetry_router`, then `app.include_router(telemetry_router(store, plugins))`. Remove the original `/api/system` handler so it does not shadow the new route. The new response retains the original CPU, memory, state-volume disk, load, uptime and platform fields.
- Load `/static/telemetry.css` and `/static/telemetry.js` from the shell. After the shell's installed/enabled check, route the built-in `system` and `agents` tabs to `window.MyPlaceTelemetry.mount(root, tab, context)` before the generic tracker/tool branches. Pass the shell's route `AbortSignal` and header `actions` element. The signal cancels requests and polling on navigation. `mount` also returns a cleanup function.
- Register `agents` as a first-party kind and ship `id: agents, kind: agents`. Keep it out of the community import allowlist. If upgrading an old `agents` tracker installation, migrate or reinstall its manifest through the app and preserve the enabled flag if migrating. Keep any existing tracker data separate from telemetry. The telemetry API rejects tracker snapshots, even if they have the `agents` ID.
- Keep the existing loopback binding and Host/Origin checks. Both endpoints require the matching installed and enabled snapshot. Known tabs that are not enabled return `409`; unknown or wrong-kind tabs return `404`. The catalogue cannot grant access. Do not mount these routes on a public server.

## System

`GET /api/system` samples CPU and RAM, mounted disk capacity, per-interface byte rates and totals, top processes by CPU and resident memory, and loaded systemd services in system and user scope. The tab refreshes every five seconds while visible. Process CPU can exceed 100% across multiple cores. A dash means a value could not be measured, for example if a process appeared between samples. If a service manager isn't reachable, its panel says so.

Disk usage covers the filesystems reported by psutil's non-pseudo mount list, plus `/`. Known network filesystems in that list show no capacity rather than probing a remote mount. The process view uses PIDs and executable basenames, not arguments, environments, usernames or full paths. Network rows omit IP and MAC addresses. Disk rows omit device sources and mount options. Service rows omit descriptions, commands, logs and configuration, and mask systemd template instance names. Mount points, interface names, executable basenames and service names are still host metadata. A container reports what its namespace can see, not necessarily the host.

## Agents setup

Nothing is discovered automatically. Set only the variables for sources you want to expose in the MyPlace server's private environment. Use absolute paths to trusted local files outside this repository. Leave variables unset to turn a source off.

| Variable | Source |
| --- | --- |
| `MYPLACE_HERMES_STATE_DB` | One Hermes profile's `state.db`. Enables local usage. |
| `MYPLACE_HERMES_PROJECTS_DB` | Optional `projects.db` for the same profile. Enables project slugs and folder-to-project grouping. Used only when a state DB is configured. |
| `MYPLACE_CODEX_HEADERS_FILE` | Local JSON snapshot of Codex allowance response headers. |
| `MYPLACE_ANTHROPIC_HEADERS_FILE` | Local JSON snapshot of Claude allowance response headers. |
| `MYPLACE_OPENROUTER_CREDITS` | Set to `1` to permit OpenRouter credit lookup. |
| `MYPLACE_OPENROUTER_MANAGEMENT_KEY` | Server-side secret for the lookup. OpenRouter requires a management key. Do not put it in tracked config, browser storage or a snapshot file. |

`GET /api/agents?days=30` accepts 1–90 days. The report counts usage for sessions **started** in that period, including sessions that are still open. It includes the latest 1,000 sessions at most and says when it hits that cap. It prefers Hermes' per-model records and attributes any excess in a session total to the session's recorded model. The same session can appear under more than one model. Actual costs and estimates are separate, never added or priced by MyPlace. Actual cost can be partial or missing. Hermes does not always record a reconciled charge, and subscription usage does not imply a cash cost.

The SQLite connection uses `mode=ro` and `query_only`, and reads committed data from WAL when available. It does not initialize, migrate or checkpoint the database. Session identifiers are masked. Project grouping uses explicit project ID first, then the longest matching configured project folder, then a masked Git root where available. Unmatched sessions are unassigned. Responses omit transcripts, prompts, titles, account identifiers, absolute project paths and billing endpoints. Project slugs, model IDs, session start times and usage totals are visible to anyone allowed to access the local dashboard.

### Allowance and credit widgets

Supply a snapshot from your own trusted collector. MyPlace does not call Claude or Codex, open their authentication stores, or generate a request to obtain headers. Keep only the allowance fields in the snapshot. Example with fictional values:

```json
{
  "observed_at": 1700000000,
  "headers": {
    "x-codex-primary-used-percent": "35",
    "x-codex-primary-window-minutes": "300",
    "x-codex-primary-reset-at": "1700003600"
  }
}
```

- Codex: `x-codex-{primary,secondary}-{used-percent,window-minutes,reset-at}`. Percentage is 0–100.
- Claude: `anthropic-ratelimit-unified-{5h,7d}-{utilization,reset}`. Utilization is a 0–1 fraction.
- `observed_at` and reset fields are Unix seconds. Header names are case-insensitive. A snapshot is marked stale after 30 minutes or after the reported reset. A missing window is not shown as 0%. Replace the file atomically when updating it.
- With both OpenRouter settings present, opening or refreshing Agents makes a server-side `GET https://openrouter.ai/api/v1/credits` request. Only total, used and remaining USD leave the server response parser. The lookup does not follow redirects or send any Hermes data. Without explicit configuration, Agents makes no provider requests. Other provider balances are not inferred from tokens or allowance headers.

Run the offline fixture suite with `python -m unittest discover -s tests -p test_telemetry.py`.
