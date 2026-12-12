# MyPlace

MyPlace is a personal dashboard for Linux. See how your machine is running, plan spending from payday to payday or pick a game to play next. Choose which tabs appear the first time you open it.

[Install on Linux](#run-on-linux) · [Browse the marketplace](docs/marketplace.png) · [Contribute a tab](CONTRIBUTING.md)

![MyPlace setup with System and Games selected](docs/welcome.png)

**Local alpha.** There's no login. Anyone who can reach the server can read and change your data. Use it on a trusted, single-user machine. Keep it on loopback, away from public networks, shared hosts and reverse proxies.

## Run on Linux

You'll need Git and Python 3.11 or later with `venv` and pip. Installation downloads dependencies. You can use local features offline. Connected tabs need access to the services you configure.

```sh
git clone https://github.com/brookewhatnall/myplace.git
cd myplace
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/myplace
```

Open [MyPlace](http://127.0.0.1:8000). Choose System in the setup wizard to try live monitoring, or skip setup and explore Marketplace. You can install more tabs later. Stop the server with Ctrl+C. To start it again, run `.venv/bin/myplace` from the same directory.

Prefer Docker? With Docker Engine 28+ and Compose, run `docker compose up --build` in the checkout instead. The container uses its own data volume. System figures can reflect the host rather than container limits.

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

For a custom interface, download a tab's [source package](docs/extensions.md). Open **Marketplace → Browse bundled example** to try Garden log. You can also load a community index from a file or a specific GitHub commit. There’s no hosted store or automatic update service.

## Your data

MyPlace stores data on the machine running the server. **Uninstall keeps your records.** Reinstall and activate a tab to get them back. A downloaded manifest describes a tab, not a backup of your entries.

For a native backup, stop MyPlace and copy the entire `~/.local/share/myplace/` directory somewhere safe. To restore, stop the app, keep a copy of the current directory, replace it with the backup and start again. See [storage and API details](docs/api.md) for custom paths and Docker. The database isn't encrypted by MyPlace. If another window saves first, MyPlace rejects the older edit. Copy your draft before reloading the latest version.

## Personalise with your own AI

Open the downloaded project folder in your preferred coding assistant. Use the setup guide in MyPlace to describe the change you want. For example, ask for a tracker for seedlings with a transplant date and a sunlight field. You can review and import the resulting JSON yourself. For deeper changes, the full source is available to edit. No AI account is required to run MyPlace.

## Help and contributions

[Report a bug](https://github.com/brookewhatnall/myplace/issues/new) using fictional data. Please don't post your database, personal links or credentials. Read [how to contribute](CONTRIBUTING.md) before submitting a tab.

Self-hosting is free under the [MIT licence](LICENSE).