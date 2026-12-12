# MyPlace

MyPlace is a dashboard for [Hermes Agent](https://hermes-agent.nousresearch.com/docs/) and the tools you build with it. See what Hermes is running, check which projects used your tokens and give a recurring task its own tab.

For example, ask Hermes to show the results of a camera price check in MyPlace. The next time the check runs, Hermes can update the same tab instead of leaving the results in another chat. [See how tool tabs work](docs/tools.md).

[Install MyPlace](#install-myplace) · [Browse the marketplace](docs/marketplace.png) · [Contribute a tab](CONTRIBUTING.md)

![MyPlace setup](docs/welcome.png)

## Install MyPlace

Run MyPlace on the machine where Hermes stores its data. If you use Hermes Desktop on a Mac with a gateway on another computer, install MyPlace on the gateway host. For WSL, run both in the same distribution.

**Keep this alpha on localhost.** There’s no login. Anyone who can reach the server can read and change dashboard data. For a remote machine, use an SSH tunnel, not an open network port.

You need Git and Python 3.11 or later with pip and venv. If you downloaded a release ZIP, extract it and open the project folder instead of running the first two commands.

### macOS and Linux

```sh
git clone https://github.com/brookewhatnall/myplace.git
cd myplace
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/myplace
```

### Windows (PowerShell)

```powershell
git clone https://github.com/brookewhatnall/myplace.git
cd myplace
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\myplace.exe
```

### Connect Hermes

Open [MyPlace](http://127.0.0.1:8000), select **Connect Hermes** and finish setup. If you skipped setup, open **Marketplace → Connect Hermes**. Use **System** to check processes and machine resources. Stop MyPlace with Ctrl+C. To start it again, repeat the last command for your platform.

For a remote host, leave MyPlace running there and run the following command on your own computer. Replace `user@host` with your SSH destination, then open [the forwarded dashboard](http://127.0.0.1:18000).

```sh
ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 user@host
```

**Docker:** Run `docker compose up --build` with Docker Engine 28+ and Compose. By default the container sees its own files and processes, not the host’s Hermes profile. Use the native install for local Hermes discovery. Never mount your entire Hermes home into a container just to expose usage data.

## Try a tool tab

In **Marketplace → Browse bundled examples**, find **Camera prices** and choose **Fetch and verify**. Review the package before importing it. It starts empty. Follow the [example](examples/camera-prices/README.md) to publish three fictional listings. You should see one option under €350.

![Camera prices tab showing three fictional listings and one within budget](docs/camera.png)

## Choose your tabs

- [System and Agents](docs/telemetry.md): check processes and drives, or see where an AI project spent its tokens. Agent data sources are optional.
- [Budget](docs/budget.md): review a bank CSV and see how much you can spend before payday.
- [Ideas and Research](docs/library.md): keep a thought, a session summary or a full report where you can find it again.
- [Media](docs/media.md): search for a title and send it to your own Sonarr or Radarr server.
- [Watched](docs/watches.md): save something you want to buy and compare offers.
- [Life progress and Recipes](docs/life.md): see which areas of your life got attention, or browse recipes from Paprika.
- [Games](docs/games.md): bring your libraries together and check your progress.

## Share a tab

Try **Import tracker** with [Garden](static/garden.json). You can [make your own](CONTRIBUTING.md) and share the JSON file. The dashboard reads its fields without running someone else's code.

For a custom interface, download a tab's [source package](docs/extensions.md). Open **Marketplace → Browse bundled examples** to try Garden log or Camera prices. You can also load a community index from a file or a specific GitHub commit. There’s no hosted store or automatic update service.

## Your data

MyPlace stores data on the machine running the server. **Uninstall keeps your records.** Reinstall and activate a tab to get them back. A downloaded manifest describes a tab, not a backup of your entries.

For a native backup, stop MyPlace and copy the entire `~/.local/share/myplace/` directory somewhere safe. To restore, stop the app, keep a copy of the current directory, replace it with the backup and start again. See [storage and API details](docs/api.md) for custom paths and Docker. The database isn't encrypted by MyPlace. If another window saves first, MyPlace rejects the older edit. Copy your draft before reloading the latest version.

## Build a tab with Hermes

Follow the [tool guide](docs/tools.md) to give Hermes a place to publish results. Keep data collection and scheduling in Hermes. Share the tab definition separately so someone else can connect their own data. MyPlace is an independent project. It doesn’t replace the Hermes administration dashboard.

## Help and contributions

[Report a bug](https://github.com/brookewhatnall/myplace/issues/new) using fictional data. Please don't post your database, personal links or credentials. Read [how to contribute](CONTRIBUTING.md) before submitting a tab.

Self-hosting is free under the [MIT licence](LICENSE).