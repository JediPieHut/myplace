# Make a MyPlace tab

For a tab that shows the results of a Hermes task, start with the [tool guide](docs/tools.md) and [Camera prices](packages/camera-prices.tool.json). Use `kind: tool` in the community index. Share only the definition and setup instructions. Test it with fictional results and explain any credentials, costs or scheduled work the owner would need to arrange.

For a tracker that people fill in themselves, start with [Garden](static/garden.json). Save the raw file, change the ID to something unique, rename the tab and edit the fields. Use lowercase letters, digits and single hyphens in the ID. Keep `api` at `1` and use a version like `1.0.0`.

1. Open **Marketplace → Import tracker** and choose the JSON file. The file must fit within 64 KiB. Import adds a listing without activating it.
2. Select **Install → Activate → Open** on your listing. Check the form and status choices.
3. Choose **Download manifest** to share the definition. Review the file first. The file excludes your saved records.

For a collection of records, copy the [Garden log tracker](packages/garden.json). Give it its own `id`, named `fields` and a list of `statuses`. Use `title` as the first field key and `text` as its type. MyPlace supplies the form and storage. See [the API contract](docs/api.md).

Imports can't replace an existing ID. Use a fresh ID for experiments. Uninstalling keeps the listing and its data. MyPlace doesn't run Python or JavaScript from imported tabs.

## Propose a listing

Fork the project and add `packages/<id>.json`. Add an entry to [the community index](packages/community.json) with the file name and its SHA-256 checksum. Test both files in Marketplace using **Read local index**. Open a pull request explaining who the tab helps, how you tested it and where any links go. Include a screenshot with fictional records. Don't include trackers that collect visitor data, personal addresses, private hosts, access tokens or assets you can't redistribute.

Maintainers check the manifest, links, licence, layout and save behaviour before including a tab in a release. A new renderer or service integration needs a separate code review. Open an issue describing what the existing types can't do before starting that work.

## Test locally

From the checkout, with a virtual environment as in the README:

```sh
.venv/bin/python -m pip install '.[test]'
.venv/bin/python -m unittest discover -s tests -v
MYPLACE_DATA_DIR="$(mktemp -d)" .venv/bin/python -m myplace --port 8081
```

Open http://127.0.0.1:8081 and check an empty tab, a saved record after reload, and a disable/activate cycle. Test a narrow window too. Use only disposable data.