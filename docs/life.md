# Life Progress and Recipes

Install and enable each tab from the Marketplace. Both start empty. MyPlace stores the current progress report and recipe library in its local SQLite database. Disabling or uninstalling a tab hides its data without deleting it. If you have data from the old generic tracker versions of these tabs, this release does not convert it.

## Life Progress

The report shows completions by life area and month, active days, the longest daily streak, and earned milestones. To put tasks in an area, use a Todoist label such as `life_creative` or `life_home`. Tasks without an area appear under **Unassigned**. Add the separate label `achievement` to count a completion as a marked achievement.

Choose one source. Importing or syncing replaces the previous report:

- **Local completion export:** Import a UTF-8 JSON file, up to 4 MiB or 10,000 rows. Export the `items` from Todoist’s completed-task API, or create a file like the example below. A Todoist project template CSV is not a completion export and does not provide the completion timestamps needed here.
- **Todoist API:** Set `MYPLACE_TODOIST_TOKEN` in the server process environment, restart MyPlace, and click **Sync last 30 days**. The tab does not call Todoist when you open it. Sync makes read-only HTTPS requests to the [Todoist completed-task API](https://developer.todoist.com/api/v1/tasks.md) and follows its pagination. A failed sync leaves the previous report in place.

```json
{
  "items": [
    {"id": "example-01", "completed_at": "2025-01-02T18:00:00Z", "labels": ["life_creative", "achievement"]},
    {"completed_at": "2025-01-03", "area": "Home"}
  ]
}
```

A bare array is also accepted. Use ISO 8601 dates or timestamps. MyPlace groups timestamps in UTC and treats date-only values as UTC. Matching task IDs and timestamps count once. The same recurring task completed at a different time counts separately. An explicit `area` takes precedence over a label. You can also mark a local completion with `"achievement": true`.

Only area names, counts, milestones and report metadata are saved. The token, task names, descriptions, URLs, IDs and raw completion rows are not stored or returned. Use generic area names if you plan to share a report.

## Recipes

- **Import from Paprika:** In Paprika, export in **Paprika Recipe Format** and select the resulting `.paprikarecipes` file in MyPlace. Reimporting an existing recipe skips it, so it will not overwrite a place you added locally. Embedded PNG or JPEG photos can appear in the gallery. Photo URLs are not loaded.
- **Add a personal recipe:** Enter a name, ingredients, directions and any notes, then add a photo or origin if you have one.
- **Find a recipe:** Search by name, ingredients, category, or origin. Every search word must match somewhere in the recipe. A map pin or its matching place button narrows the gallery to that location. Open a recipe and choose **Edit origin** to set a place and its latitude and longitude. Clear all three fields to remove the pin. MyPlace does not guess origins or contact a geocoding service.
- **Export recipes (JSON):** Download the whole library as structured text for another tool or agent. The export can include personal notes or locations. Check it before sharing.

The archive importer accepts ZIP archives with up to 2,000 entries and a 24 MiB upload limit. Each `.paprikarecipe` can contain gzipped or plain JSON, or a ZIP with one JSON file. The importer enforces a 3 MiB per-entry limit and a 64 MiB total expansion limit. Archive paths are checked and nothing is extracted to disk. A malformed recipe aborts the import without adding any recipes. Invalid or unsupported embedded photos are skipped. Photos must be PNG or JPEG, at most 2 MiB and 4,096 pixels per side. The library holds up to 2,000 recipes and 64 MiB of recipe documents and photo bytes. Split large exports into smaller selections before importing.

Map outlines use public-domain data from [Natural Earth](https://www.naturalearthdata.com/). Maps and stored images work offline.

## Local HTTP API

These routes require the corresponding built-in tab to be installed and enabled. Writes use MyPlace's same-origin rule. For CLI calls, send `Origin` matching the loopback base URL on every write.

| Method and path | Request or result |
| --- | --- |
| `GET /api/todoist` | `{api_configured, report}`. The report is `null` until you import or sync. |
| `POST /api/todoist/import` | Raw `application/json` completion export. Replaces the report. |
| `POST /api/todoist/sync` | No body. Replaces the report from Todoist if configured. |
| `GET /api/recipes` | `{total, recipes, origins}`. Optional `q`, `offset`, `limit` (default 24, maximum 60), and paired `lat` and `lon` to filter by a listed origin. |
| `POST /api/recipes` | `application/json` with `name` and optional `ingredients`, `directions`, `notes`, `servings`, `origin` and base64 `photo_data`. Ingredients and directions accept arrays or newline-separated text. |
| `POST /api/recipes/import` | Raw archive bytes with `Content-Type: application/octet-stream` or `application/zip`. Returns `{added, skipped}`. |
| `PUT /api/recipes/{id}/origin` | `{"origin":{"name":"Athens","lat":37.98,"lon":23.73}}` or `{"origin":null}`. |
| `GET /api/recipes/{id}/photo` | Local raster image, if present. |
| `GET /api/recipes/export` | JSON attachment with `{schema_version: 1, recipes: [...]}`. Optional `q` limits the export. |

Use the export's `ingredients` and `directions` arrays for recipe steps and the `origin` object for coordinates. `photo_path` is a relative local URL, or `null` for text-only recipes. Photo bytes are not embedded in the JSON export.
