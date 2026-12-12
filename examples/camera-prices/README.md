# Camera prices example

This example compares three fictional camera listings to a budget. The tab reads the latest published snapshot. The producer does not fetch listings, use credentials or start a scheduled job.

From the MyPlace checkout, with MyPlace installed in your Python environment:

The commands below use a temporary dashboard so they won’t replace your own listings. For an existing dashboard, omit the temporary directory setting and use the same environment as MyPlace. If you imported Camera prices in the browser, skip the install command.

### Windows PowerShell

```powershell
$env:MYPLACE_DATA_DIR = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))).FullName
.\.venv\Scripts\python.exe -m myplace.tools install packages/camera-prices.tool.json
.\.venv\Scripts\python.exe examples/camera-prices/build_snapshot.py examples/camera-prices/sample-listings.json --ceiling 350 | Set-Content -Encoding ascii "$env:MYPLACE_DATA_DIR\snapshot.json"
.\.venv\Scripts\python.exe -m myplace.tools publish camera-prices "$env:MYPLACE_DATA_DIR\snapshot.json"
.\.venv\Scripts\myplace.exe --port 8017
```

### macOS and Linux

```sh
export MYPLACE_DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/myplace-camera.XXXXXXXX")"
python -m myplace.tools install packages/camera-prices.tool.json
python examples/camera-prices/build_snapshot.py examples/camera-prices/sample-listings.json --ceiling 350 > "$MYPLACE_DATA_DIR/snapshot.json" &&
  python -m myplace.tools publish camera-prices "$MYPLACE_DATA_DIR/snapshot.json"
python -m myplace.tools show camera-prices
```

Run `python -m myplace --port 8017` in that shell, with the same `MYPLACE_DATA_DIR`. Open `http://127.0.0.1:8017`, finish or skip welcome setup, then choose **Camera prices**. Expect three rows, a lowest asking price of 310 EUR and an info alert for one listing at or below 350 EUR. Rerun the builder and publish command with another budget and select **Refresh results**.

To try the browser install instead, start with another empty state directory and skip the CLI `install` step. In **Marketplace**, select **Browse bundled examples**, then **Fetch and verify** on Camera prices.

Select **Review tool package**, read the setup notes, and confirm **Import tool**. You can then publish the same fictional snapshot to the imported tab.

`python -m myplace.tools export camera-prices` prints the package without snapshot data. To pass the project to a friend, send that JSON. They use their own Hermes to create or obtain results.

The fixture fields are `model`, `condition` and a whole EUR `price`. Give the producer an owner-approved local file in the same format if you adapt it to another source. It computes a count, minimum, number within budget and sorted rows. No package setup note runs this script automatically.
