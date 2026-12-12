# {{name}} source pack

Review the files, then open `preview.html` in a browser. It opens offline in a sandbox without your MyPlace database, credentials, or live services. Save actions backed by in-memory storage reset on reload. Live actions such as sync, import to a service, and remote refresh are not simulated. Use fictional files if you try a file picker.

- `manifest.json`: the shipped tab declaration. Keep the ID and kind when customising a built-in tab.
- {{assets}}, `base.css`: the shipped renderer and styles, included as editable files.
- `plugin.js`, `plugin.css`: start here to edit the view. `harness.js` supplies in-memory storage and canned API responses from `fixture.json`.
- `extension.json`: source pack format version. `preview.html` embeds a snapshot of the files so it works from `file://`.

After editing any source or fixture, run `python -m myplace.extensions preview PATH` from your checkout to regenerate `preview.html`, then reload it. Do not edit the generated HTML directly.

To attach your revision to a matching MyPlace tab, review the entire directory, then run:

```sh
python -m myplace.extensions digest PATH
python -m myplace.extensions install PATH --sha256 REVIEWED_DIGEST
python -m myplace.extensions activate {{id}} REVIEWED_DIGEST
```

Run the commands as the same user and with the same `MYPLACE_DATA_DIR` as MyPlace. Open the active tab and click **Run local customisation**. It runs in a separate frame with no access to the stock tab or live data. The stock tab stays usable. Preview edits last only until the frame closes.

Keep your edited source outside the MyPlace checkout. Install makes a separate snapshot. Later changes on disk cannot alter that snapshot. To remove the custom view, run `python -m myplace.extensions deactivate {{id}}`. To go back to an older reviewed revision, activate its digest. Neither action changes your saved tab data.
