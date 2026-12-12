# Build and share a MyPlace tool

A tool is a dashboard tab fed by your own Hermes or another local program. MyPlace renders a title, metrics, rows and alerts. It stores the latest snapshot on this machine. A package contains the layout and setup notes, not snapshots or executable files. The tool tab does not run the producer or schedule it. Ask Hermes to set up recurring updates separately.

## Install the Hermes skill

Use a trusted checkout or release of MyPlace. Read [`skills/myplace-tools/SKILL.md`](../skills/myplace-tools/SKILL.md) before installing it. If you installed MyPlace from a wheel, run `python -c 'from myplace.app import asset_root; print(asset_root())'` to find its bundled `skills` and `examples` directories. From the checkout or that asset directory, copy the skill into the profile you use. For the default profile, or a shell with `HERMES_HOME` already pointing at the intended profile:

```sh
skill_home="${HERMES_HOME:-$HOME/.hermes}/skills/myplace-tools"
mkdir -p "$skill_home"
cp -i skills/myplace-tools/SKILL.md "$skill_home/SKILL.md"
hermes skills list
```

On Windows, use PowerShell in the checkout. This creates a new skill directory and stops if the skill already exists.

```powershell
$profileHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }
$target = Join-Path $profileHome 'skills\myplace-tools'
New-Item -ItemType Directory -Path $target -ErrorAction Stop | ForEach-Object {
    Copy-Item skills\myplace-tools\SKILL.md -Destination $_.FullName
}
hermes skills list
```

If you launch Hermes with an explicit named profile, use that profile's home in the copy step and run `hermes -p PROFILE skills list` to verify it. Start a new Hermes session and use `/myplace-tools` or ask Hermes to use the MyPlace tools skill. The [Hermes skill guide](https://hermes-agent.nousresearch.com/docs/guides/work-with-skills) explains how local skills are discovered.

Ask Hermes to start with the [Camera prices example](../examples/camera-prices/README.md) using only its fictional inputs and a disposable state directory. For your own tool, agree on the source, which fields should appear and what counts as an alert. Hermes must run the CLI on the MyPlace host, with access to the same state directory as the dashboard, from the MyPlace Python environment.

## Create, publish and update

Set `MYPLACE_DATA_DIR` to the directory used by the dashboard, or pass `--data-dir DIR` before the command. Do not copy or share that state directory. All commands print JSON on success.

```sh
python -m myplace.tools create reading-queue --title 'Reading queue' \
  --description 'Recent reading queue results' \
  --metric count=Queued --column title=Title \
  --setup 'Read the owner-approved title list and count its entries.' \
  --output reading-queue.tool.json
python -m myplace.tools install reading-queue.tool.json
python -m myplace.tools list
```

Have the producer write a separate `snapshot.json`, for example:

```json
{
  "metrics": {"count": 1},
  "rows": [{"title": "Fictional field guide"}],
  "alerts": [{"level": "info", "message": "One book is ready to read."}]
}
```

```sh
python -m myplace.tools publish reading-queue snapshot.json
python -m myplace.tools show reading-queue
```

Reload MyPlace to find a newly installed tab. Select **Refresh results** to view the latest snapshot on an open tab. `show` contains private results. `publish` replaces the whole snapshot rather than appending to it. An invalid publish leaves the last good snapshot in place. If a data source failed, keep the last good results and report the failure to the owner.

Edit the package and run `python -m myplace.tools update reading-queue.tool.json` to change a definition. Keep the ID unchanged. Label changes and compatible schema changes preserve the last snapshot. If the schema no longer accepts the saved snapshot, the update is rejected. Only use `--clear-results` if you intend to discard it and publish again. Imports never overwrite a matching ID.

## Share and import packages

Use **Download package** on a tool tab or `python -m myplace.tools export reading-queue --output shared.tool.json`. The export reads only the definition and setup steps. Review those fields before sharing: MyPlace excludes snapshot data by design, but it cannot tell whether you put a private name, token or path in the description or instructions.

Send the JSON file directly or list it under `kind: "tool"` in a community index, with the package ID, title, description, sibling filename and SHA-256 of the exact JSON bytes. See [`packages/community.json`](../packages/community.json) for the Camera prices example alongside Garden. In Marketplace, browse the bundled examples, read a local index or fetch a public GitHub index. A matching hash proves that the bytes match the index, not that the author or setup is trustworthy. GitHub transport uses a pinned public raw file and never installs it.

For a standalone file, find **Tool packages**, choose the JSON, then select **Review package**. In the community index, verify the file first, then select **Review tool package**.

Confirm that you reviewed the package and choose **Import tool**. The tab starts empty. If you want results, read the setup notes and ask your own Hermes to propose the producer, data sources and permissions. Approve only the steps you want. Don't forward notes blindly or run code from untrusted publishers. Import does not run code, transmit prompts, grant credentials or activate a job.

## Package and snapshot format

Version 1 packages contain exactly `format: "myplace-tool"`, `version: 1`, `definition` and `setup`. `definition` contains `id`, `title`, `description`, `metrics` and `columns`. Metrics and columns are arrays of up to 16 `{ "key": "field-id", "label": "Field label" }` objects per group. IDs and keys use lowercase letters, digits and internal hyphens, at most 64 characters. `setup` is an array of up to 12 plain-text steps. Packages must be UTF-8 JSON no larger than 64 KiB.

A snapshot contains exactly `metrics`, `rows` and `alerts`. Metric keys and row keys must appear in the matching definition group. Omitted values and `null` both render as a dash. Values can also be strings, booleans and finite numbers, with whole integers limited to JavaScript's safe integer range. Snapshots can have up to 1,000 rows and 50 alerts and must fit within 1 MiB. Alerts contain `level` (`info`, `warning` or `error`) and `message`. Strings are always rendered as text, never as HTML or Markdown.

## App integration

Register `myplace.tools.create_router(store, plugins)` with the normal loopback and same-origin protections. Load `hermes-tools.js` and `hermes-tools.css`. The shell lists definitions with `MyPlaceHermesTools.list()`, mounts an installed tab with `MyPlaceHermesTools.render(node, id)`, and mounts file import with `MyPlaceHermesTools.renderCommunity(node)`. Listen for `myplace:tools-changed` to refresh navigation after browser imports. The community index hands verified bytes to `MyPlaceHermesTools.review(node, bytes)`. The server validates the bytes again before saving anything.
