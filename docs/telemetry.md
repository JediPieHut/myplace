# Hermes activity and system monitoring

## System

`GET /api/system` samples CPU and RAM, mounted disk capacity, per-interface byte rates and totals, top processes by CPU and resident memory, and systemd services on Linux where available. The tab refreshes every five seconds while visible. Process CPU can exceed 100% across multiple cores. A dash means a value could not be measured, for example if a process appeared between samples. If a service manager isn't reachable, its panel says so.

Disk usage covers the filesystems reported by psutil's non-pseudo mount list, plus `/`. Known network filesystems in that list show no capacity rather than probing a remote mount. The process view uses PIDs and executable basenames, not arguments, environments, usernames or full paths. Network rows omit IP and MAC addresses. Disk rows omit device sources and mount options. Service rows omit descriptions, commands, logs and configuration, and mask systemd template instance names. Mount points, interface names, executable basenames and service names are still host metadata. A container reports what its namespace can see, not necessarily the host.

## Agents setup

Select **Connect Hermes** in setup or Marketplace. Until you opt in, MyPlace checks for installation markers but does not open your session history. Disconnect in Marketplace to stop local activity reads. The process list covers recognisable Hermes processes on the host, not just one profile.

With automatic discovery, the inventory can include other profiles under your Hermes home. It shows names of skills, configured tools and MCP servers, plus schedules and their state. The usage report follows the selected profile. Set `MYPLACE_HERMES_PROFILE` to limit the inventory to a named profile. An explicit home also limits discovery to that profile. On Windows, the default search starts at `%LOCALAPPDATA%\hermes`. On macOS and Linux it starts at `~/.hermes`.

Run MyPlace as the same user as Hermes. For a specific profile, start it with that profile’s `HERMES_HOME`. Use the following overrides for a nonstandard database location or additional balance sources. Keep credentials and snapshots outside the checkout.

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