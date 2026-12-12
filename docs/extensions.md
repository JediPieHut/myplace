# Edit and share a MyPlace tab

Open **Marketplace** and choose **Download source** on a bundled tab. The ZIP contains the shipped manifest, renderer and styles, plus an editable `plugin.js`, `plugin.css`, a README and a sandboxed offline preview. It contains no live records, credentials, device metrics or saved settings. `fixture.json` holds fictional data; the ZIP is made from the installed release's assets, not your personal tab.

| Built-in tabs | Editable renderer files (plus `base.css`) |
| --- | --- |
| System, Agents | `telemetry.js`, `telemetry.css` |
| Budget | `paycycle/core.js`, `paycycle/budget.js`, `paycycle/budget.css` |
| Games | `tools.js`, `tools.css` |
| Media | `media.js`, `media.css` |
| Listings | `watches.js`, `watches.css` |
| Ideas, Research | `library.js`, `library.css` |
| Todoist, Recipes | `life.js`, `life.css` |

The preview uses in-memory storage and canned API responses. No requests are forwarded to MyPlace or connected services. Save actions that use in-memory storage reset on reload. Live operations such as sync, adding to a media server, and refreshing listings are not simulated.

## Choose what to change

- **Tracker fields or statuses:** start with the Garden example or another tracker manifest, edit its fields or statuses, give the copy a new `id` and `name`, then use **Import tracker**. Install and activate it in Community. The new ID has its own empty data store. Built-in tabs are not trackers, and existing IDs cannot be replaced by an import.
- **JavaScript or CSS:** unpack the source into a folder you own. Open the reviewed `preview.html` locally. Edit `plugin.js` and `plugin.css`, or change the shipped renderer files listed above. Keep the unpacked folder as your editable copy. Keep the ID and kind when customising a built-in tab.
- **AI help, if you want it:** choose **Export AI context** on the tab's Marketplace card. Give that JSON and the matching ZIP to an assistant that can read local files. The JSON includes the tab schema, the source ZIP's SHA-256, fictional fixtures, and a prompt with review and permission steps. MyPlace does not contact an assistant. Check what your assistant sends to its own provider.

## Run your reviewed source in MyPlace

Read the README and every file in your copy before opening its offline preview or installing it. A match against an index hash does not mean the code is safe. Run these commands from the MyPlace checkout or with MyPlace installed in your Python environment:

```sh
python -m myplace.extensions preview /path/to/unpacked-source
python -m myplace.extensions digest /path/to/unpacked-source
python -m myplace.extensions install /path/to/unpacked-source --sha256 REVIEWED_DIGEST
python -m myplace.extensions activate TAB_ID REVIEWED_DIGEST
```

Run `preview` after editing any source or fixture, then reload `preview.html`. The page embeds the source files so it can run in a sandbox from `file://`; it does not pick up edits until you regenerate it. Run `digest` after editing is complete, and check that `install` receives the digest of the copy you actually reviewed. If MyPlace uses a non-default state directory, pass `--state-dir /path/to/state` **before** the subcommand or set `MYPLACE_DATA_DIR` to the same value as the server. Use the same local account as the server.

Install saves an immutable-by-digest snapshot under `extensions/` in the state directory. Activate selects that snapshot but does not execute it. Open or reload the enabled tab and choose **Run local customisation**. The frame uses fictional data only and has no bridge to app state. The original tab stays usable. Closing the frame discards its temporary edits. These packs do not support installing Python, new app permissions, or a live-data JavaScript replacement.

Close the frame to stop the running copy. For a persistent rollback, run `python -m myplace.extensions deactivate TAB_ID` or activate a previously reviewed digest, then reload the tab. Existing frames are not remotely terminated by CLI changes. None of these commands changes your saved tab data or the project's files. Only you own the edits in your unpacked folder. Keep a copy of it before changing it again.

## Browse a community index

The Marketplace does not fetch community indexes in the background. Choose **Browse bundled examples** for Garden log and Camera prices, **Read local index** for an index on your device, or **Fetch GitHub index** for a public GitHub index you choose. To try the local path, pick `packages/community.json` and then select `packages/garden.json` on its entry.

A GitHub URL must use `https://raw.githubusercontent.com/OWNER/REPO/FULL_COMMIT_SHA/PATH/index.json`. MyPlace requests only that pinned file and the sibling files you explicitly choose. It does not follow redirects or send credentials. The GitHub host receives normal request metadata. Fetching alone never installs or executes a file. For a tool, choose **Review tool package** and read the setup notes before importing it.

An index is a JSON object with `schema: 1` and up to 100 `entries`. Each entry has a unique tab `id`, `name`, `description`, `kind` (`tracker`, `tool` or `source`), a sibling `file` name ending in `.json` or `.zip`, and a lowercase `sha256` of the exact file bytes. See `packages/community.json` for a working entry. Use `sha256sum FILE` when preparing a local index. The checksum catches corruption and changes relative to the index. It does not establish who wrote or controls the index. For a tracker, download the verified JSON and use the existing import review flow. For source, download and inspect the ZIP as text before using the local commands. Avoid extracting archives with extra paths or files.

## Application integration

- In `create_app`, register `extension_router(assets, static, store.path)` (the third argument is the **state directory**, not the SQLite filename). The parent shell CSP needs `frame-src 'self'`. Preserve the response CSP and `X-Frame-Options` on successful `…/frame/…` responses so the opaque-origin sandbox can mount. Keep the default headers everywhere else. The frame HTML builds from allowed source files only and never serves raw custom code as a same-origin JavaScript asset. The iframe and response sandbox never grant `allow-same-origin`.
- In `static/app.js`, keep the existing renderer available as `context.renderDefault(target)`. It must render into `target` using the existing signal, actions, guards and storage rather than calling the route again. The extension's `mount` calls it once. `market(view, fetchTabs)` adds browsing and download controls to the already rendered Marketplace. Verified tracker files use the existing import UI rather than a new write endpoint.
- Wheel assets must include `packages` as `myplace/assets/packages` and `LICENSE` as `myplace/assets/LICENSE`. Include `/packages` in the sdist, allow it in `.dockerignore` and copy it in the Docker build stage before building the wheel. The `plugins` and `static` assets are already used by the app. No publication or third-party hosting is required.
