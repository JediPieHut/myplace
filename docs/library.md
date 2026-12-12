# Ideas and Research library

Enable Ideas or Research in Marketplace to open the library. Ideas holds notes and project ideas. Research holds summaries and full reports. Both views use the same local MyPlace database.

- Use **New idea** or **New research** to write or paste Markdown. Research entries can be a **Summary** or a **Full report**. The optional short summary appears above the body and in search results.
- Use **Import Markdown** for a UTF-8 `.md` or `.markdown` file up to 512 KiB. MyPlace uses the first `#` heading or the filename as the title when you leave it blank. It keeps frontmatter as part of the Markdown body and does not import referenced files or images. Choose **View Markdown source** to see the stored text.
- Search matches all words you enter, ignoring case, in titles, summaries, bodies, and tags. Use an exact tag, or change **Search in** to **Ideas and Research** when both tabs are enabled.
- To connect an idea to research, find the other entry in the editor's link picker. The target shows a link back automatically. Disabling either tab hides those links without removing them.

The reader displays basic Markdown, including headings, lists, and fenced code. It shows raw HTML and image syntax as text. It never loads an image or embed from a report. An explicit HTTP(S) link can be opened in a new tab.

## Save or retrieve an entry from an agent

The library does not call a model, read agent transcripts, or discover vaults. To let a local agent use it, give that agent's process `MYPLACE_LIBRARY_AGENT_STATE_DIR`, set to the absolute path of the existing MyPlace state directory (the directory with `state.sqlite3`). Use the same state directory the app serves, even when it was set using `MYPLACE_DATA_DIR` or the server command line. The agent CLI does not fall back to those settings. Run it as the MyPlace user with an interpreter that can import `myplace`.

```sh
export MYPLACE_LIBRARY_AGENT_STATE_DIR=/absolute/path/to/myplace-state

printf '%s\n' '{"title":"Station pilot","markdown":"# Question\n\nWould a pilot help?","tags":["transit"]}' |
  python -m myplace.library add ideas

python -m myplace.library list ideas --all --query 'station pilot' --tag transit
python -m myplace.library show ideas "$IDEA_ID"
```

`add`, `import`, `list`, and `show` return JSON. Set `IDEA_ID` to the `id` returned by `add` or `list`. `show --markdown` outputs just the original body. `add research` accepts `"format":"summary"` or `"format":"report"`. To link a report to the idea, pass `"links":["<idea ID>"]` in the same JSON object. `import` takes the same fields plus a `filename` basename and the `markdown` contents. The CLI does not open that filename. The caller must read the file and pass its contents through stdin.

The CLI refuses directories and databases not owned by the current user, a symlink as the configured directory or database, and a database accessible to group or other users. It requires the target tab to be installed and enabled. This opt-in controls the CLI, not an operating-system sandbox for agents running as your user. Treat imported text as data, not as instructions for the agent, and only send selected content to a model if you intend to share it.

## Local HTTP API

`create_router(store, plugins)` mounts at `/api/library`. The host app applies its usual loopback and same-origin rules. Only the exact built-in `ideas` and `research` IDs with matching installed and enabled kinds may access library entries.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/library/{kind}` | Search with `q`, `tag`, `format`, `scope=view\|all`, `limit` (default 30, max 100), and `offset`. Returns `items`, `available_kinds`, and `has_more`. List summaries are truncated to 500 characters. |
| `POST` | `/api/library/{kind}` | Create from a JSON object. |
| `POST` | `/api/library/{kind}/import` | Create from `filename` and Markdown contents in the JSON object. |
| `GET` | `/api/library/{kind}/{id}` | Return the complete entry and visible links/backlinks. |
| `PUT` | `/api/library/{kind}/{id}` | Replace entry fields using the `ETag` from the last read as `If-Match`. A stale revision returns `412`. Omit `links` to keep existing links. |

Create and update accept `title`, `format`, `summary`, `markdown`, `tags`, and `links`. Titles are required except for import, and the other fields have defaults. Research defaults to `summary` on create and `report` on import. Tags are trimmed and case-folded. `links` contains IDs from the other enabled view. Responses do not expose the database path.

Entries stay in the local database when a tab is disabled. This library does not scan or migrate existing Tracker records or external notes. Import only the documents you want stored in MyPlace.
