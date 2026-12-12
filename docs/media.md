# Media

Search for films in Radarr and series in Sonarr, add titles to either service, and check their download queues. Plex and qBittorrent are optional. Plex counts the libraries the token can see. qBittorrent reports its connection state and transfer rates. Neither optional integration changes downloads or libraries.

## Configure a service

Install and enable **Media** in Marketplace. Set the variables below in the environment of the MyPlace server, not in the browser or a plugin manifest. Restart MyPlace after changing its environment. Configure only the services you use.

Each name below starts with `MYPLACE_MEDIA_`.

| Service | Settings |
| --- | --- |
| Sonarr | `SONARR_URL`, `SONARR_API_KEY` |
| Radarr | `RADARR_URL`, `RADARR_API_KEY` |
| Plex | `PLEX_URL`, `PLEX_TOKEN` |
| qBittorrent | `QBITTORRENT_URL`, `QBITTORRENT_USERNAME`, `QBITTORRENT_PASSWORD` |

Use the base URL of each application. Include any reverse-proxy prefix, such as `https://media.example.test/sonarr`, but no `/api/v3`, query string, fragment, or embedded credentials. Use HTTPS for remote services. Plain HTTP is supported only on `localhost` or a literal loopback address, such as `http://127.0.0.1:8989`. MyPlace verifies HTTPS certificates and does not follow redirects. Set the final base URL if your proxy redirects to another host or path.

Any setting can come from a file instead: append `_FILE` to the variable name and set it to the file's path. Set either the value or the file path, not both. Use a private regular file (mode `0600` or `0400`) containing one UTF-8 value with an optional final newline. Store these files outside the checkout, MyPlace data directory, and any directory served by a web server. For example, with a pre-provisioned key file:

```sh
export MYPLACE_MEDIA_SONARR_URL=https://media.example.test/sonarr
export MYPLACE_MEDIA_SONARR_API_KEY_FILE="$HOME/.config/myplace/sonarr-key"
```

The API returns extracted display fields, not upstream URLs, credentials, login cookies, library paths or raw error bodies. MyPlace sends qBittorrent credentials to its Web UI API, uses the returned session for the status request, then attempts to log it out. Use an account with the access you intend to give MyPlace. Anyone with access to the enabled local dashboard can use its configured add action.

## Enable adding

Search and queue status work without write settings. To enable **Add**, set both `MYPLACE_MEDIA_SONARR_QUALITY_PROFILE_ID` and `MYPLACE_MEDIA_SONARR_ROOT_FOLDER` for Sonarr, or the corresponding `MYPLACE_MEDIA_RADARR_QUALITY_PROFILE_ID` and `MYPLACE_MEDIA_RADARR_ROOT_FOLDER` for Radarr. Use the numerical profile ID and the root folder as configured **on that media server**, even if MyPlace runs on another machine.

Added titles are monitored. Sonarr monitors all seasons and uses season folders. Radarr sets the release as the earliest point at which it should look for a download. To trigger an immediate search when adding, set `MYPLACE_MEDIA_SONARR_SEARCH_ON_ADD=1` or `MYPLACE_MEDIA_RADARR_SEARCH_ON_ADD=1`. Monitoring may still pick up new releases later when immediate searching is off. MyPlace checks for an existing title before adding and reads back the new entry before reporting success. An add does not confirm a grab or import. If MyPlace cannot confirm the add, check the service before trying again.

## Integration and tests

- Register `create_router(store, plugins)` from `myplace.media` on the MyPlace app. The router checks the installed and enabled snapshot for ID `media` and kind `media`. Keep the shell's same-origin write protection in place.
- Load `/static/media.css` and `/static/media.js`. Call `window.MyPlaceMedia.mount(root, tab, context)` for the enabled built-in tab. The mount uses `context.actions` for its refresh button and `context.signal` to stop rendering and cancel browser requests when you leave. Cancelling a browser request does not undo an upstream add.
- `GET /api/media` reports configuration state without connecting. `GET /api/media/{service}/status` checks the service and returns up to 20 queue rows for Sonarr or Radarr. `GET /api/media/{sonarr|radarr}/search?q=...` returns up to 25 matches. `POST /api/media/{sonarr|radarr}/add/{id}` uses a TVDB ID for Sonarr or TMDB ID for Radarr and takes no request body.
- Run `python -m unittest discover -s tests -p test_media.py -v`. The tests replace the upstream HTTP connections and do not load real credentials or contact media servers.
