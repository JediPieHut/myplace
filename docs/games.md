# Games

Use **Profiles** to keep separate libraries. Existing games appear under **My library** with their notes, progress and wishlist prices intact. To add a profile, open **Add or edit a profile**. To rename it or set a SteamID64, choose **Edit selected profile**.

Search, filters and suggestions apply to the selected profile. Suggestions put pinned backlog or in-progress games first, then games you have already started. Wishlist entries remain in Games. **Open Watched** takes you to the separate tab where you can set up price monitoring. The link does not create a watch or copy prices.

## Import from a file

Choose the destination profile, select the file format, and import a JSON file. Extract JSON from any export archive first. Games reads the file in your browser and saves the result in MyPlace. It does not send files to Steam, Sony or a guide site.

- **Steam:** accepts the `IPlayerService/GetOwnedGames` JSON response (`response.games`), a `games` or `rgGames` list, or a bare list. It reads Steam app IDs, names and minutes played (`appid`, `name`, `playtime_forever`, or `unAppID`, `strName`, `nPlaytimeForever`). A `GetPlayerAchievements` response with `playerstats.gameName` and `playerstats.achievements` can also be imported after the related game is in the library. Games are matched by app ID when present.
- **PlayStation:** accepts JSON title and trophy-title lists (`titles`, `trophyTitles`, `games`, or a bare list). Common PSN exporter fields include `npCommunicationId`, `titleId`, `trophyTitleName`, `trophyTitlePlatform`, `earnedTrophies` and `definedTrophies`. The last two can contain counts for `bronze`, `silver`, `gold` and `platinum`. A title can include a `trophies` array with `trophyId`, `trophyName`, `trophyType`, `trophyDetail` and `earned`. Convert a differently structured export to generic JSON. Games does not sign in to Sony or open PlayStation account archives.
- **Generic JSON:** use a list of games or an object with `"schema": 1` and a `games` list. Use `source` and `sourceId` to give records from another platform a stable identity. Unsupported fields are ignored.

A generic file can look like this:

```json
{
  "schema": 1,
  "games": [
    {
      "title": "Example Game",
      "platform": "PC",
      "source": "my-exporter",
      "sourceId": "example-001",
      "status": "Playing",
      "hours": 2.5,
      "earned": 1,
      "total": 2,
      "trophies": [{"id": "first", "title": "First Steps", "earned": true}],
      "notes": "Try co-op next time."
    }
  ]
}
```

Optional generic fields include `pinned` (boolean), `release` (`YYYY-MM-DD`), `target` and `seen` (euro cents), and `tips` (plain text). Trophy entries can also have `description`, `type` and `tip`. Status is `Backlog`, `Playing`, `Completed` or `Wishlist`.

Re-importing updates the selected profile without removing games missing from a file. Games first checks source and ID, then a unique matching title on a compatible platform. For existing entries, imports leave the title, status, pin, notes, release date and wishlist prices alone. Playtime and trophy progress can update when provided. Keep files under 4 MB, with at most 10,000 games per file. MyPlace also limits the saved Games tab to 1 MiB across profiles.

## Import trophy guides

Choose **Trophy guides** to add tips without changing completion, playtime or wishlist status. The file uses a `guides` list. Match an existing game with `source` and `sourceId`, or with its `title` and optional `platform`. Unmatched or ambiguous guides are skipped rather than creating a new game.

```json
{
  "schema": 1,
  "guides": [
    {
      "source": "my-exporter",
      "sourceId": "example-001",
      "tips": "Check the chapter selector before starting a new run.",
      "trophies": [{"id": "first", "tip": "Finish the first side quest."}]
    }
  ]
}
```

Open **Trophies and tips** on a game to see its guide, then expand individual trophies for their tips. Guide text is displayed as plain text. You can also add a game-level guide in the manual game editor.

## Optional Steam sync

1. Set `MYPLACE_STEAM_API_KEY` in the MyPlace server environment and restart MyPlace. Keep the key out of the browser and game exports.
2. Save the account’s 17-digit SteamID64 in the relevant Games profile. Steam must allow the Web API to see that account’s game details.
3. Click **Sync Steam library**. This sends the SteamID64 to MyPlace, which uses the official Steam Web API to read owned games and playtime. It does not fetch individual achievements, run on a schedule or remove entries.

The local API is `GET /api/games/steam` for configuration status and `POST /api/games/steam` with `{"steam_id":"76561198012345678"}` for a library read. Both require Games to be installed and enabled. The POST returns importable data without saving it. The tab saves it through the normal conditional Games data request. No API key is returned or stored in tab data.
