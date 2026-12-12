# Watched

Save an item you want to buy, the words that identify it, and an optional budget, condition and pickup area. Choose **Saved only** to keep an intention without checking a source. You can also save an intention with a source and turn **Check automatically** on later.

## Set up a source

Sources are off by default. Configure them in the MyPlace server environment and restart MyPlace. Keep credentials out of the browser and the repository.

- **Local feed:** Set `MYPLACE_WATCHES_FEED` to the path of a regular JSON file supplied by a source you have permission to use. MyPlace reads this file locally and does not fetch its listing links. Replace the file atomically to avoid partial reads. The file is the current offer snapshot, not an append-only log. Do not feed scraped listings unless you have permission to collect and store them.
- **eBay:** Set `MYPLACE_WATCHES_EBAY=1`, `MYPLACE_EBAY_CLIENT_ID` and `MYPLACE_EBAY_CLIENT_SECRET` using your own eBay Developer Program production keyset, with Browse API access and any applicable eBay data retention or account-deletion requirements met. Choose **eBay Browse API** on each watch you want to run. The server sends search words and delivery country to eBay, along with condition and fixed-price filters. It does not send your saved city, budget or notes. It does not store seller identities or tokens. The supported country/currency pairs are DE/EUR, US/USD, GB/GBP, FR/EUR, IT/EUR, ES/EUR, AU/AUD and CA/CAD. eBay watches support delivery only.

Example authorised feed (fictional data):

```json
{
  "offers": [
    {
      "id": "example-camera-001",
      "title": "Camera Q42 body",
      "price": 90,
      "shipping": 6,
      "currency": "EUR",
      "condition": "used",
      "country": "DE",
      "location": "Berlin Mitte",
      "pickup": true,
      "delivery": true,
      "url": "https://example.invalid/listings/camera-001"
    }
  ]
}
```

Use stable offer IDs. `country` is the market where the offer can be purchased. `location` is the published pickup area. Use `shipping: 0` only for confirmed free delivery. Omit it or use `null` when the cost is unknown. Use `delivery: false` for pickup-only offers and `active: false` to omit inactive offers. Use `new` or `used` for known condition. Only HTTPS links are shown. The feed is limited to 1 MiB and 2,000 rows.

## Checks, comparisons and alerts

- MyPlace checks due watches on startup and looks for more every minute while running. An installed and enabled Watched tab, an enabled watch, and a configured source are all required. Each watch can attempt a check once per hour, including **Check now**. The tab supports up to 20 watches. **Reload view** reads the latest saved results without checking a source.
- A failed check keeps the last successful sample and shows that the source is unavailable. A successful empty check shows no matching offers. Neither means an item sold. Browse searches return up to 50 active eBay offers per check. Watched displays up to 50 matching offers per watch.
- Matches must contain every search word. Add distinctive model and variant words to narrow the results, or list phrases to exclude. Pickup uses the saved area as a text match, not a radius. Offers with unknown shipping can appear but do not count as deals or comparisons.
- Prices are item price plus known shipping, or item price alone for pickup. Medians use distinct current asks in the same currency and condition. Three comparable asks are needed for a median. A listing needs three *other* asks for its own comparison. These are asking prices, not sold prices or checkout quotes. Check availability, taxes, duties and final shipping before paying.
- A deal is a known total within your budget, or at least 15% below the other asks' median if you leave the budget blank. The first successful sample is silent. Later deals appear under **Deal alerts**. An already qualifying offer needs a drop of at least 10% from its last notified total before it can alert again. Alerts are in the tab only. You can mark them as read or switch them off for a watch.
- Watched keeps the last 15 price or shipping changes per listing and 30 alerts per watch. It keeps price history for up to 50 listings no longer in the current sample in case they reappear. Changing the search, provider, currency, country, condition, exclusions or pickup criteria starts a new baseline.

## Integration

- Include `myplace.watches.create_router(store, plugins)` in the MyPlace app. Its router lifespan owns the check loop. The built-in tab ID and kind are both `listings`. Load `watches.js` and `watches.css`, then call `window.MyPlaceWatches.mount(root, tab, context)`.
- `GET /api/listings` returns watches, comparisons, recent alerts and source availability. `POST /api/listings/watches`, `PUT /api/listings/watches/{id}` and `DELETE /api/listings/watches/{id}` manage a watch. `POST /api/listings/watches/{id}/refresh` checks whether it is due, and `POST /api/listings/watches/{id}/alerts/{alert_id}/read` marks an alert as read. Requests to change settings use `alerts` (boolean). Responses expose that switch as `alerts_enabled` and use `alerts` for the alert list.
- Games can call the same pure Python pricing function, `myplace.watches.compare_prices(rows, currency=..., query=..., condition=..., country=...)`, with normalized authorised offers. It returns `offers` and per-condition `comparisons`, with no I/O or dependency on Watched being installed. Games can optionally link to `#listings` when that tab is enabled. Do not add a second marketplace poller just to populate that link.
- The SQLite storage is separate from the old generic listing tracker. This implementation does not convert manually entered tracker rows into scheduled watches.
