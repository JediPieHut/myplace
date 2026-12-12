"""Purchase intentions and opt-in price monitoring for the Watched tab."""

import asyncio
from base64 import b64encode
from contextlib import asynccontextmanager, closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.client import HTTPException as HTTPClientError, HTTPSConnection
import json
import logging
import os
import re
import sqlite3
import stat
from statistics import median
from threading import Event, Lock
import time
from typing import Literal
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from .registry import decode_object, disk_catalog, encode
from .store import installed, read_data, replace_data

TAB = 'listings'
# Do not expose scheduler state as writable generic tab data.
_STORAGE = 'watches-private'
_MAX_WATCHES = 20
_MAX_OFFERS = 50
_REFRESH_INTERVAL = 3600
_MAX_BODY = 1024 * 1024
_MARKETS = {
    'DE': ('EBAY_DE', 'EUR', 'www.ebay.de'), 'US': ('EBAY_US', 'USD', 'www.ebay.com'),
    'GB': ('EBAY_GB', 'GBP', 'www.ebay.co.uk'), 'FR': ('EBAY_FR', 'EUR', 'www.ebay.fr'),
    'IT': ('EBAY_IT', 'EUR', 'www.ebay.it'), 'ES': ('EBAY_ES', 'EUR', 'www.ebay.es'),
    'AU': ('EBAY_AU', 'AUD', 'www.ebay.com.au'), 'CA': ('EBAY_CA', 'CAD', 'www.ebay.ca'),
}
_SCOPE = 'https://api.ebay.com/oauth/api_scope'
_CONDITIONS = {'1000': 'new', '2750': 'used', '3000': 'used', '4000': 'used', '5000': 'used', '6000': 'used'}
_PARTS = re.compile(r'\b(?:for parts|parts only|not working|broken|defekt|ersatzteilspender)\b')
_log = logging.getLogger(__name__)


def _tokens(text):
    return ' '.join(re.findall(r'[^\W_]+', text.casefold()))


def _money(value):
    if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool) or len(str(value)) > 40:
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 <= number <= 10_000_000:
            return number.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        pass
    return None


def _text(value, length):
    if isinstance(value, str):
        value = value.strip()[:length]
        try:
            value.encode('utf-8')
            return value
        except UnicodeError:
            pass
    return ''


def _link(value):
    safe = _text(value, 2048)
    try:
        if '\\' not in safe and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in safe):
            parsed = urlsplit(safe)
            if parsed.scheme == 'https' and parsed.hostname and parsed.username is None and parsed.password is None:
                return safe
    except ValueError:
        pass
    return None


def _deal(total, ceiling, peer=None):
    if total is None:
        return None
    if ceiling is not None:
        return 'within_budget' if total <= ceiling else None
    return 'below_median' if peer is not None and total <= peer * Decimal('.85') else None


def compare_prices(rows, *, currency, query='', condition='any', country='', location='',
                   pickup_only=False, budget=None, exclude=''):
    """Normalize active asks and compare like-for-like totals; no I/O (also used by Games)."""
    query_tokens = set(_tokens(query).split())
    excluded = [_tokens(term) for term in exclude.split(',') if _tokens(term)]
    near = _tokens(location)
    offers = {}
    groups = {'new': {}, 'used': {}}
    ceiling = _money(budget)
    for raw in rows:
        if not isinstance(raw, dict) or raw.get('currency') != currency or raw.get('active') is False:
            continue
        key, title = _text(raw.get('id'), 120), _text(raw.get('title'), 240)
        title_tokens = _tokens(title)
        if not key or not title or key in offers or not query_tokens <= set(title_tokens.split()):
            continue
        if _PARTS.search(title_tokens) or any(f' {term} ' in f' {title_tokens} ' for term in excluded):
            continue
        item_condition = raw.get('condition')
        item_condition = item_condition if item_condition in ('new', 'used') else 'unknown'
        item_country = _text(raw.get('country'), 2)
        item_location = _text(raw.get('location'), 120)
        if (condition != 'any' and item_condition != condition) or (country and item_country != country):
            continue
        if pickup_only and (raw.get('pickup') is not True or not near or f' {near} ' not in f' {_tokens(item_location)} '):
            continue
        if not pickup_only and raw.get('delivery') is False:
            continue
        price = _money(raw.get('price'))
        if price is None or price <= 0:
            continue
        shipping = Decimal(0) if pickup_only else _money(raw.get('shipping'))
        total = price + shipping if shipping is not None else None
        offers[key] = dict(id=key, title=title, price=float(price), currency=currency, condition=item_condition,
                           country=item_country, location=item_location, pickup=pickup_only, url=_link(raw.get('url')),
                           shipping=float(shipping) if shipping is not None else None,
                           total=float(total) if total is not None else None, peer_count=0, peer_median=None,
                           deal=_deal(total, ceiling))
        if item_condition != 'unknown' and total is not None:
            groups[item_condition][key] = total

    comparisons = {}
    for name, group in groups.items():
        count = len(group)
        if count:
            comparisons[name] = dict(count=count, median=float(median(group.values())) if count >= 3 else None)
        for key, total in group.items():
            row = offers[key]
            row['peer_count'] = count - 1
            if count >= 4:
                baseline = median(value for other, value in group.items() if other != key)
                row['peer_median'] = float(baseline)
                row['deal'] = _deal(total, ceiling, baseline)
    result = sorted(offers.values(), key=lambda row: (row['total'] is None,
                                                     row['total'] if row['total'] is not None else row['price'],
                                                     row['id']))
    return dict(offers=result, comparisons=comparisons)


def _read_feed(path):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(os.path.expanduser(path), flags), 'rb') as feed:
        if not stat.S_ISREG(os.fstat(feed.fileno()).st_mode):
            raise ValueError('Expected a regular file')
        body = feed.read(_MAX_BODY + 1)
    if len(body) > _MAX_BODY:
        raise ValueError('Feed exceeds size limit')
    offers = decode_object(body).get('offers')
    if not isinstance(offers, list) or len(offers) > 2000:
        raise ValueError('Expected a bounded offers array')
    for row in offers:
        if (not isinstance(row, dict) or not _text(row.get('id'), 120) or not _text(row.get('title'), 240)
                or not re.fullmatch(r'[A-Z]{3}', _text(row.get('currency'), 4))
                or not re.fullmatch(r'[A-Z]{2}', _text(row.get('country'), 3)) or _money(row.get('price')) is None
                or any(name in row and type(row[name]) is not bool for name in ('active', 'delivery', 'pickup'))):
            raise ValueError('Invalid feed offer')
    return offers


def _ebay_request(method, path, headers, body=None):
    # Fixed endpoint, no redirects and no proxy environment variables.
    with closing(HTTPSConnection('api.ebay.com', timeout=5)) as connection:
        connection.request(method, path, body=body, headers=headers)
        with closing(connection.getresponse()) as result:
            if result.status == 401:
                raise PermissionError('eBay authorization failed')
            if result.status != 200:
                raise OSError('eBay request failed')
            raw = result.read(_MAX_BODY + 1)
            if len(raw) > _MAX_BODY:
                raise ValueError('eBay response exceeds size limit')
    return decode_object(raw)


def _ebay_offer(summary, country, host):
    if not isinstance(summary, dict) or not isinstance(summary.get('itemId'), str):
        return None
    match = re.fullmatch(r'v1\|([0-9]+)\|([0-9]+)', summary['itemId'])
    options = summary.get('buyingOptions')
    if not match or not isinstance(options, list) or 'FIXED_PRICE' not in options:
        return None
    condition = _CONDITIONS.get(str(summary.get('conditionId')))
    price = summary.get('price')
    if condition is None or not isinstance(price, dict) or _money(price.get('value')) is None:
        return None
    costs = []
    if isinstance(summary.get('shippingOptions'), list):
        for option in summary['shippingOptions']:
            cost = option.get('shippingCost') if isinstance(option, dict) else None
            if (isinstance(cost, dict) and cost.get('currency') == price.get('currency')
                    and option.get('shippingCostType') == 'FIXED' and (value := _money(cost.get('value'))) is not None):
                costs.append(value)
    seller_location = summary.get('itemLocation')
    seller_location = seller_location if isinstance(seller_location, dict) else {}
    place = ', '.join(filter(None, (_text(seller_location.get(field), 50) for field in ('city', 'country'))))
    item, variant = match.groups()
    link = f'https://{host}/itm/{item}' + (f'?var={variant}' if variant != '0' else '')
    return dict(id=summary['itemId'], title=summary.get('title'), condition=condition, country=country,
                location=place, url=link, price=price.get('value'), currency=price.get('currency'),
                shipping=float(min(costs)) if costs else None)


class Sources:
    def __init__(self, env=None, *, request=_ebay_request):
        env = os.environ if env is None else env
        self._feed = env.get('MYPLACE_WATCHES_FEED')
        client_id = env.get('MYPLACE_EBAY_CLIENT_ID')
        secret = env.get('MYPLACE_EBAY_CLIENT_SECRET')
        self._auth = (client_id, secret) if env.get('MYPLACE_WATCHES_EBAY') == '1' and client_id and secret else None
        self._request = request
        self._token = None
        self._lock = Lock()

    def settings(self):
        return dict(feed=bool(self._feed), ebay=bool(self._auth),
                    ebay_markets={country: market[1] for country, market in _MARKETS.items()})

    def available(self, watch):
        if watch['source'] == 'feed':
            return bool(self._feed)
        market = _MARKETS.get(watch['country'])
        return bool(watch['source'] == 'ebay' and self._auth and not watch['pickup_only']
                    and market and market[1] == watch['currency'])

    def _access_token(self):
        with self._lock:
            if self._auth is None:
                raise ValueError('eBay is not configured')
            now = time.monotonic()
            if self._token and self._token[1] > now:
                return self._token[0]
            basic = b64encode(':'.join(self._auth).encode()).decode('ascii')
            data = self._request('POST', '/identity/v1/oauth2/token', {
                'Accept': 'application/json', 'Authorization': f'Basic {basic}',
                'Content-Type': 'application/x-www-form-urlencoded',
            }, urlencode(dict(grant_type='client_credentials', scope=_SCOPE)))
            token, expires = data.get('access_token'), data.get('expires_in')
            if (not isinstance(token, str) or not 1 <= len(token) <= 8192
                    or not re.fullmatch(r'[!-~]+', token) or type(expires) is not int or expires <= 0):
                raise ValueError('Invalid eBay token response')
            self._token = (token, now + min(expires, 86_400) - 30)
            return token

    def fetch(self, watch):
        if not self.available(watch):
            raise ValueError('Source is not configured')
        if watch['source'] == 'feed':
            return _read_feed(self._feed)
        country = watch['country']
        market, _, host = _MARKETS[country]
        filters = [f'deliveryCountry:{country}', 'buyingOptions:{FIXED_PRICE}']
        if watch['condition'] != 'any':
            ids = '|'.join(key for key, name in _CONDITIONS.items() if name == watch['condition'])
            filters.append(f'conditionIds:{{{ids}}}')
        query = urlencode(dict(q=watch['query'], limit=_MAX_OFFERS, filter=','.join(filters)))
        token = self._access_token()
        try:
            data = self._request('GET', '/buy/browse/v1/item_summary/search?' + query, {
                'Accept': 'application/json', 'Authorization': f'Bearer {token}',
                'X-EBAY-C-MARKETPLACE-ID': market,
            })
        except PermissionError:
            with self._lock:
                if self._token and self._token[0] == token:
                    self._token = None
            raise
        rows = data.get('itemSummaries', [] if data.get('total') == 0 else None)
        if not isinstance(rows, list) or data.get('errors'):
            raise ValueError('Invalid Browse response')
        return [offer for row in rows[:_MAX_OFFERS] if (offer := _ebay_offer(row, country, host)) is not None]


class WatchSpec(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=120)
    query: str = Field(min_length=1, max_length=120)
    location: str = Field(default='', max_length=100)
    country: str = Field(default='DE', pattern=r'^[A-Z]{2}$')
    currency: str = Field(default='EUR', pattern=r'^[A-Z]{3}$')
    condition: Literal['new', 'used', 'any'] = 'used'
    source: Literal['manual', 'feed', 'ebay'] = 'manual'
    budget: float | None = Field(default=None, ge=.01, le=10_000_000, allow_inf_nan=False, strict=True)
    enabled: StrictBool = False
    pickup_only: StrictBool = False
    alerts: StrictBool = True
    notes: str = Field(default='', max_length=1000)
    exclude: str = Field(default='', max_length=240)

    @field_validator('name', 'query', 'location', 'notes', 'exclude')
    @classmethod
    def valid_unicode(cls, value):
        value.encode('utf-8')
        return value

    @model_validator(mode='after')
    def valid_scope(self):
        if not _tokens(self.query):
            raise ValueError('Use at least one product search word')
        if self.pickup_only and not _tokens(self.location):
            raise ValueError('Enter an area for pickup')
        if self.source == 'ebay' and (self.pickup_only or _MARKETS.get(self.country, (None, None))[1] != self.currency):
            raise ValueError('Use delivery and a supported country/currency pair for eBay')
        return self


async def _watch_spec(request: Request):
    media_type = request.headers.get('content-type', '').partition(';')[0].strip().lower()
    if media_type != 'application/json':
        raise HTTPException(415, 'Expected application/json')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32 * 1024:
            raise HTTPException(413, 'Watch settings are too large')
        body.extend(chunk)
    try:
        return WatchSpec.model_validate(decode_object(bytes(body)))
    except ValueError:
        raise HTTPException(422, 'Invalid watch settings') from None


def _tab(db):
    manifest, enabled = installed(db, TAB)
    return manifest, enabled and manifest['kind'] == TAB


def _load(db):
    return json.loads(read_data(db, TAB, _STORAGE)[0])


def _save(db, watches):
    replace_data(db, TAB, _STORAGE, encode(watches))


def _find(watches, key):
    if key not in watches:
        raise HTTPException(404, 'Watch not found')
    return watches[key]


_SCOPE_FIELDS = ('query', 'country', 'currency', 'condition', 'source', 'pickup_only', 'exclude')


def _record_result(row, result, now):
    first = row['last_checked'] is None
    timeline = row['_history']
    alerts = row['_alerts']
    offers = result['offers'][:_MAX_OFFERS]
    row.update(status='ok', last_checked=now, offers=offers, comparisons=result['comparisons'])
    for offer in offers:
        key = offer['id']
        saved = timeline.setdefault(key, {'points': [], 'low_notified': None})
        points = saved['points']
        observation = {field: offer[field] for field in ('price', 'shipping', 'total')}
        if not points or any(points[-1][field] != value for field, value in observation.items()):
            points.append(dict(at=now, **observation))
            del points[:-15]
        saved['seen'] = now
        if not offer['deal']:
            continue
        total, previous = offer['total'], saved['low_notified']
        if previous is not None and Decimal(str(total)) > Decimal(str(previous)) * Decimal('.90'):
            continue
        saved['low_notified'] = total
        if not first and row['alerts']:
            alerts.insert(0, {field: offer[field] for field in ('title', 'price', 'shipping', 'total', 'currency', 'url', 'deal', 'pickup')} |
                          dict(id=uuid4().hex, offer_id=key, at=now, read=False))
    del alerts[30:]
    current = {item['id'] for item in offers}
    archived = sorted(timeline.keys() - current, key=lambda key: (-timeline[key]['seen'], key))
    for key in archived[50:]:
        del timeline[key]


def _empty():
    return dict(offers=[], comparisons={}, status='waiting', last_checked=None, _history={}, _alerts=[])


def _refresh(store, sources, key, now):
    with store.session(write=True) as db:
        active = _tab(db)[1]
        watches = _load(db) if active else {}
        row = watches.get(key)
        if not row or not row['enabled'] or row['source'] == 'manual':
            return 'paused'
        if not sources.available(row):
            return 'not_configured'
        previous = row.get('last_attempt')
        if previous is not None and now < previous + _REFRESH_INTERVAL:
            return 'not_due'
        claim = uuid4().hex
        row.update(last_attempt=now, _claim=claim)
        _save(db, watches)

    # No SQLite lock is held during provider I/O. A concurrent pause or edit
    # invalidates this snapshot before any results or alerts can be published.
    parameters = {field: row[field] for field in (*_SCOPE_FIELDS, 'location', 'budget') if field != 'source'}
    try:
        result = compare_prices(sources.fetch(row), **parameters)
    except (OSError, ValueError, HTTPClientError, RecursionError):
        result = None

    with store.session(write=True) as db:
        if not _tab(db)[1]:
            return 'paused'
        watches = _load(db)
        row = watches.get(key)
        if not row or row.get('_claim') != claim or not row['enabled']:
            return 'paused'
        del row['_claim']
        if result is None:
            row['status'] = 'unavailable'
        else:
            _record_result(row, result, now)
        _save(db, watches)
    return 'unavailable' if result is None else 'ok'


def refresh_due(store, sources, *, now=None, stop=None):
    """One scheduler tick. Shared SQLite claims also gate manual refreshes."""
    attempted = 0
    with store.session() as db:
        keys = [key for key, row in _load(db).items() if row['enabled'] and row['source'] != 'manual'] if _tab(db)[1] else []
    for key in keys:
        if stop and stop.is_set():
            break
        state = _refresh(store, sources, key, int(time.time()) if now is None else now)
        attempted += state in ('ok', 'unavailable')
    return attempted


def _public(row, sources):
    view = {key: value for key, value in row.items() if not key.startswith('_')}
    view['alerts_enabled'] = view.pop('alerts')
    view['alerts'] = row['_alerts']
    view['offers'] = [item | {'history': row['_history'][item['id']]['points']} for item in row['offers']]
    view['status'] = ('manual' if row['source'] == 'manual' else 'paused' if not row['enabled'] else
                      'not_configured' if not sources.available(row) else row['status'])
    last_attempt = row.get('last_attempt')
    view['next_refresh'] = last_attempt + _REFRESH_INTERVAL if last_attempt is not None else None
    return view


def create_router(store, plugins, *, sources=None, schedule=True):
    sources = Sources() if sources is None else sources

    @asynccontextmanager
    async def lifespan(_app):
        shutdown = asyncio.Event()
        stop = Event()

        async def run():
            while not stop.is_set():
                try:
                    await run_in_threadpool(refresh_due, store, sources, stop=stop)
                except (OSError, sqlite3.Error):
                    _log.warning('Could not access Watched scheduler state')
                try:
                    await asyncio.wait_for(shutdown.wait(), timeout=60)
                except TimeoutError:
                    pass

        task = asyncio.create_task(run()) if schedule else None
        try:
            yield
        finally:
            stop.set()
            shutdown.set()
            if task:
                await task

    router = APIRouter(prefix='/api/listings', lifespan=lifespan)

    def require_tab(db):
        manifest, enabled = _tab(db)
        available = manifest or disk_catalog(plugins).get(TAB)
        if not available or available['kind'] != TAB:
            raise HTTPException(404, 'Unknown tab')
        if not enabled:
            raise HTTPException(409, 'Install and enable Watched first')

    @router.get('')
    def overview(response: Response):
        response.headers['Cache-Control'] = 'no-store'
        with store.session() as db:
            require_tab(db)
            return {'watches': [_public(row, sources) for row in _load(db).values()], 'sources': sources.settings()}

    @router.post('/watches', status_code=201)
    def create(spec: WatchSpec = Depends(_watch_spec)):
        with store.session(write=True) as db:
            require_tab(db)
            watches = _load(db)
            if len(watches) >= _MAX_WATCHES:
                raise HTTPException(409, 'Remove a watch before adding another')
            key = uuid4().hex
            watches[key] = row = dict(id=key, **spec.model_dump(), **_empty())
            _save(db, watches)
            return _public(row, sources)

    @router.put('/watches/{key}')
    def update(key: str, spec: WatchSpec = Depends(_watch_spec)):
        with store.session(write=True) as db:
            require_tab(db)
            watches = _load(db)
            row = _find(watches, key)
            body = spec.model_dump()
            scope = (*_SCOPE_FIELDS, 'location') if body['pickup_only'] else _SCOPE_FIELDS
            if any(row[field] != body[field] for field in scope):
                row.update(_empty())
            elif row['budget'] != body['budget']:
                # Old alert snapshots are historical; don't label current deals using an old budget.
                for offer in row['offers']:
                    total = Decimal(str(offer['total'])) if offer['total'] is not None else None
                    peer = Decimal(str(offer['peer_median'])) if offer['peer_median'] is not None else None
                    ceiling = _money(body['budget'])
                    offer['deal'] = _deal(total, ceiling, peer)
            row.update(body)
            row.pop('_claim', None)
            _save(db, watches)
            return _public(row, sources)

    @router.post('/watches/{key}/refresh')
    def refresh(key: str):
        with store.session() as db:
            require_tab(db)
            _find(_load(db), key)
        status = _refresh(store, sources, key, int(time.time()))
        return {'status': status}

    @router.post('/watches/{key}/alerts/{alert_id}/read', status_code=204)
    def read_alert(key: str, alert_id: str):
        with store.session(write=True) as db:
            require_tab(db)
            watches = _load(db)
            row = _find(watches, key)
            alert = next((alert for alert in row['_alerts'] if alert['id'] == alert_id), None)
            if alert is None:
                raise HTTPException(404, 'Alert not found')
            alert['read'] = True
            _save(db, watches)

    @router.delete('/watches/{key}', status_code=204)
    def remove(key: str):
        with store.session(write=True) as db:
            require_tab(db)
            watches = _load(db)
            _find(watches, key)
            del watches[key]
            _save(db, watches)

    return router
