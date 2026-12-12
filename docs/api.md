# MyPlace core contract

Default URL: `http://127.0.0.1:8000` (also `http://localhost:8000`). Shell at `/`, assets under `/static/`. Use relative URLs in the UI.

| Method and route | Success response |
| --- | --- |
| `GET /api/tabs` | `{"tabs": [...]}`; entries contain manifest fields plus `installed` and `enabled`. `available_version` is present if a different catalog version is available for an installed tab. |
| `POST /api/import` | `201` and an available, uninstalled tab object. Send a raw tracker manifest (`application/json`, up to 64 KiB); existing IDs return `409`. |
| `GET /api/tabs/{id}/manifest` | Download a tracker manifest as JSON (manifest fields only). |
| `POST /api/tabs/{id}/{install,enable,disable,uninstall}` | Updated tab object directly. Install and enable are separate. Uninstall keeps saved data so a reinstall is recoverable. |
| `GET /api/data/{id}` | `200`, the saved JSON object (`{}` before the first save), and a strong `ETag` header. |
| `PUT /api/data/{id}` | `200`, the replacement JSON object, and its new strong `ETag` header. Requires `If-Match` and `Content-Type: application/json`. Body limit: 1 MiB. |
| `GET /api/system` | `{"cpu":{"percent":number,"count":number},"memory":{"total":bytes,"used":bytes,"available":bytes,"percent":number},"disk":{"total":bytes,"used":bytes,"free":bytes,"percent":number},"load":[one,five,fifteen] or null,"uptime_seconds":number,"platform":string}`. |

Writes require an exact same-origin `Origin` header; browsers supply it on same-origin POST and PUT. Requests with unknown IDs return `404`; data for disabled or uninstalled tabs and enabling an uninstalled tab return `409`. Invalid JSON or non-object payloads return `422`, unsupported content types `415`, and oversized payloads `413`. Error bodies use `{"detail":"…"}`. Fresh installations start with no active tabs. `GET /api/setup` returns `completed` and, after an explicit choice, `hermes_opt_in`. `PUT /api/setup` with `{"completed":true}` records completion without changing consent. Include `"hermes_opt_in":true` to connect or `"hermes_opt_in":false` to disconnect.

`GET /api/hermes/status` checks for local installation markers. `GET /api/hermes/overview` returns process, profile, skill, tool, schedule and usage metadata only after consent and activation of the Agents tab. Uninstalling Agents clears consent. See [Hermes activity](telemetry.md) for what the dashboard reads.

## Saving tab data

Read the tab's data before editing, even if it has never been saved. Send the `ETag` from that read as `If-Match`, including the quotes. A successful `PUT` replaces the whole object and returns a new tag, even if the body is unchanged. Use that new tag for the next save. A write to another tab does not change this tab's tag.

For a valid write to an enabled tab, no `If-Match` header returns `428`. Anything other than a single current strong tag returns `412`, including stale tags, weak tags, `*`, and tag lists. Neither error changes the data. On `412`, fetch the latest data, reconcile your changes, then retry with its tag. The server checks the tag and saves the replacement in one transaction.

## Registry

The server discovers `plugins/<id>/manifest.json` from disk. `MYPLACE_PLUGIN_DIR` replaces that catalog if set. IDs are lowercase ASCII letters, digits and hyphens, with a matching directory name. Manifests use `id`, `name`, `description`, a semantic `version`, `kind`, and `api: 1`. Kinds are `system`, `budget`, `games` and `tracker`. Trackers require `statuses` (strings) and `fields` (objects with `key`, `label` and `type`). Types are `text`, `number`, `url`, `date` and `textarea`. Use `title` as the first key and `text` as its type. No plugin code, templates, media or network fetches are loaded by the backend. Invalid manifests are skipped and logged without echoing their contents.

An installation saves the validated manifest and version to SQLite. Editing or removing the catalog file cannot silently replace an installed version. To adopt a newer catalog version, uninstall then install and enable it; saved tab data remains. Uninstall does not remove a manifest from the catalog.

Community imports are kept in the user state database, separately from the disk catalog; they never overwrite another registry entry and uninstalling a tab does not delete its imported listing. Importing never installs or enables it, and the server never downloads from a URL.

`GET /api/system` requires an installed, enabled System tab. It returns `409` if System is available but uninstalled, or installed but disabled, and `404` if no System tab exists. The server collects metrics only after this check. MyPlace samples the machine running the server through psutil. Available counters and process permissions vary by operating system. In Docker, procfs figures may reflect the Linux host and not container quotas; disk usage is for the state volume. There is no Docker socket or host-filesystem mount.

## Recover an older tab definition

Schema 4 keeps retired definitions outside the catalogue. Open a copy of the state database in SQLite read-only mode. Replace `retired` with the original tab ID. For an imported definition, use `imports` instead of `installed`. The result can contain personal links. Keep it private.

```sql
SELECT manifest FROM retired_manifests WHERE source = 'installed' AND id = 'retired';
```

## Running and testing

```sh
python3 -m venv .venv
.venv/bin/python -m pip install '.[test]'
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/myplace
```

Run the Docker variant with `docker compose up --build` on Docker Engine 28 or newer; it publishes port 8000 on host loopback only. Keep the service on loopback. The Host and Origin checks protect browser requests; they are not user authentication and do not make MyPlace safe to expose over a LAN or reverse proxy.

Native state is `${XDG_DATA_HOME:-$HOME/.local/share}/myplace/state.sqlite3`. Set `MYPLACE_DATA_DIR` to use another directory. Compose stores state in its `myplace-data` named volume. Uninstalling a plugin does not erase its data; removing the state database or named volume does. Stop the instance before copying the database for a backup.