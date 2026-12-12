import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from myplace.registry import KINDS
from myplace.store import Store, save_installation


MANIFEST = dict(id='listings', kind='listings', name='Watched', description='', version='2.0.0', api=1)
WATCH = dict(name='Used Camera Q42', query='Camera Q42', location='Berlin', country='DE', currency='EUR',
             condition='used', source='manual', budget=100, enabled=True)


def enable(store, enabled=True):
    with store.session(write=True) as db:
        save_installation(db, MANIFEST)
        db.execute('UPDATE installed SET enabled = ? WHERE id = ?', (int(enabled), 'listings'))


def offer(key, price, **fields):
    return dict(id=key, title='Camera Q42', price=price, shipping=5, currency='EUR',
                country='DE', condition='used') | fields


@patch('myplace.registry.KINDS', KINDS | {'listings'})
class WatchTests(unittest.TestCase):
    def test_edit_pausing_watch_discards_in_flight_sample(self):
        from myplace.watches import Sources, create_router, refresh_due

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'state')
            enable(store)
            app = FastAPI()
            spec = WATCH | {'source': 'feed'}

            class FixtureSource(Sources):
                def fetch(self, watch):
                    result = client.put(f'/api/listings/watches/{watch["id"]}', json=spec | {'enabled': False})
                    self_test.assertEqual(result.status_code, 200)
                    return [offer('stale-result', 99)]

            self_test = self
            sources = FixtureSource({'MYPLACE_WATCHES_FEED': 'unused'})
            app.include_router(create_router(store, root / 'plugins', sources=sources, schedule=False))
            with TestClient(app) as client:
                added = client.post('/api/listings/watches', json=spec)
                self.assertEqual(added.status_code, 201)
                self.assertEqual(refresh_due(store, sources, now=3600), 0)
                saved, = client.get('/api/listings').json()['watches']
                self.assertEqual(saved['status'], 'paused')
                self.assertEqual(saved['offers'], [])
                self.assertIsNone(saved['last_checked'])

    def test_rejects_oversize_watch_body_without_saving_it(self):
        from myplace.watches import create_router

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'state')
            enable(store)
            app = FastAPI()
            app.include_router(create_router(store, root / 'plugins', schedule=False))
            with TestClient(app) as client:
                result = client.post('/api/listings/watches', json=WATCH | {'notes': 'x' * 40_000})
                self.assertEqual(result.status_code, 413)
                self.assertEqual(client.get('/api/listings').json()['watches'], [])

    def test_router_lifespan_checks_existing_enabled_watch_on_startup(self):
        from myplace.watches import Sources, create_router

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'state')
            enable(store)
            checking = Event()
            class FixtureSource(Sources):
                def fetch(self, watch):
                    checking.set()
                    return [offer('startup', 25)]

            sources = FixtureSource({'MYPLACE_WATCHES_FEED': 'unused'})
            setup = FastAPI()
            setup.include_router(create_router(store, root / 'plugins', sources=sources, schedule=False))
            with TestClient(setup) as client:
                created = client.post('/api/listings/watches', json=WATCH | {'source': 'feed'})
                self.assertEqual(created.status_code, 201)
            app = FastAPI()
            app.include_router(create_router(store, root / 'plugins', sources=sources))
            with TestClient(app):
                self.assertTrue(checking.wait(timeout=3))
            with TestClient(setup) as client:
                saved, = client.get('/api/listings').json()['watches']
                self.assertEqual(saved['offers'][0]['total'], 30)

    def test_scheduled_local_feed_refresh_preserves_results_on_failure_and_dedupes_alerts(self):
        from myplace.watches import Sources, create_router, refresh_due

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'state')
            feed = root / 'offers.json'
            sources = Sources({'MYPLACE_WATCHES_FEED': str(feed)})
            app = FastAPI()
            with patch('myplace.watches.HTTPSConnection') as connect:
                app.include_router(create_router(store, root / 'plugins', sources=sources, schedule=False))
                enable(store)
                with TestClient(app) as client:
                    active = client.post('/api/listings/watches', json=WATCH | {'source': 'feed'}).json()['id']
                    paused = client.post('/api/listings/watches', json=WATCH | {'source': 'feed', 'enabled': False}).json()['id']
                    def read(key=active):
                        return next(row for row in client.get('/api/listings').json()['watches'] if row['id'] == key)

                    write = lambda *rows: feed.write_text(json.dumps({'offers': rows}))
                    write(offer('initial', 80, seller='never-store-this'))
                    enable(store, False)
                    self.assertEqual(refresh_due(store, sources, now=3600), 0)
                    enable(store)
                    self.assertEqual(refresh_due(store, sources, now=3600), 1)
                    self.assertEqual(read()['alerts'], [])
                    self.assertEqual(read()['offers'][0]['total'], 85)
                    self.assertNotIn('never-store-this', json.dumps(read()))
                    self.assertIsNone(read(paused)['last_checked'])
                    write(offer('initial', 80), offer('new', 65))
                    self.assertEqual(refresh_due(store, sources, now=3601), 0)
                    self.assertEqual(refresh_due(store, sources, now=7200), 1)
                    alert, = read()['alerts']
                    self.assertEqual(alert['offer_id'], 'new')
                    self.assertEqual(client.post(f'/api/listings/watches/{active}/alerts/{alert["id"]}/read').status_code, 204)
                    self.assertTrue(read()['alerts'][0]['read'])
                    self.assertEqual(refresh_due(store, sources, now=10800), 1)
                    self.assertEqual(len(read()['alerts']), 1)
                    feed.write_text('broken JSON')
                    self.assertEqual(refresh_due(store, sources, now=14400), 1)
                    self.assertEqual(read()['status'], 'unavailable')
                    self.assertEqual(read()['last_checked'], 10800)
                    self.assertEqual(len(read()['offers']), 2)
                    write(offer('new', 50))
                    self.assertEqual(refresh_due(store, sources, now=18000), 1)
                    row = read()
                    self.assertEqual(row['status'], 'ok')
                    self.assertEqual([point['total'] for point in row['offers'][0]['history']], [70, 55])
                    self.assertEqual(len(row['alerts']), 2)
                connect.assert_not_called()

    def test_ebay_adapter_uses_explicit_opt_in_and_official_endpoints(self):
        from myplace.watches import Sources, WatchSpec

        env = {'MYPLACE_EBAY_CLIENT_ID': 'fixture-id', 'MYPLACE_EBAY_CLIENT_SECRET': 'fixture-secret'}
        spec = WatchSpec(**(WATCH | {'source': 'ebay'})).model_dump()
        calls = []
        def request(method, path, headers, body=None):
            calls.append((method, path, headers, body))
            if method == 'POST':
                return {'access_token': 'fixture-token', 'expires_in': 7200}
            return {'itemSummaries': [dict(itemId='v1|123456789012|0', title='Camera Q42',
                price={'value': '14', 'currency': 'EUR'}, itemWebUrl='https://www.ebay.de/itm/123456789012?track=1',
                conditionId='3000', buyingOptions=['FIXED_PRICE'], seller={'username': 'private'},
                itemLocation={'city': 'Berlin', 'country': 'DE'}, shippingOptions=[
                    {'shippingCostType': 'FIXED', 'shippingCost': {'value': '4', 'currency': 'EUR'}}])]}

        self.assertFalse(Sources(env, request=request).available(spec))
        self.assertEqual(calls, [])
        source = Sources(env | {'MYPLACE_WATCHES_EBAY': '1'}, request=request)
        self.assertTrue(source.available(spec))
        result, = source.fetch(spec)
        source.fetch(spec)
        self.assertEqual([call[:2] for call in calls[:1]], [('POST', '/identity/v1/oauth2/token')])
        self.assertEqual([call[0] for call in calls], ['POST', 'GET', 'GET'])
        self.assertIn('/buy/browse/v1/item_summary/search?', calls[1][1])
        self.assertIn('deliveryCountry%3ADE', calls[1][1])
        self.assertEqual(calls[1][2]['X-EBAY-C-MARKETPLACE-ID'], 'EBAY_DE')
        self.assertEqual(result['shipping'], 4)
        self.assertEqual(result['url'], 'https://www.ebay.de/itm/123456789012')
        self.assertNotIn('private', json.dumps(result))

    def test_comparison_uses_distinct_relevant_delivered_peers(self):
        from myplace.watches import compare_prices

        listings = [offer('deal', 60), offer('peer-1', 95), offer('peer-2', 105), offer('peer-3', 115),
                    offer('peer-3', 115), offer('unknown', 1, shipping=None),
                    offer('foreign', 1, currency='USD'), offer('variant', 1, title='Camera Q43'),
                    offer('parts', 1, title='Camera Q42 for parts'), offer('new', 300, condition='new')]
        result = compare_prices(listings, currency='EUR', condition='used', query='Camera Q42', country='DE')
        self.assertEqual(result['comparisons']['used'], {'median': 105, 'count': 4})
        rows = {row['id']: row for row in result['offers']}
        self.assertEqual(set(rows), {'deal', 'peer-1', 'peer-2', 'peer-3', 'unknown'})
        self.assertEqual(rows['deal']['total'], 65)
        self.assertEqual(rows['deal']['peer_median'], 110)
        self.assertEqual(rows['deal']['deal'], 'below_median')
        self.assertIsNone(rows['unknown']['deal'])

    def test_pickup_matches_a_saved_location_and_excludes_delivery_only(self):
        from myplace.watches import compare_prices

        rows = [offer('local', 65, pickup=True, location='Berlin Mitte'),
                offer('wrong', 5, pickup=True, location='Bernau bei Berlin'),
                offer('shipped', 20, location='Berlin Mitte')]
        result = compare_prices(rows, currency='EUR', location='Berlin Mitte', pickup_only=True, budget=70)
        single, = result['offers']
        self.assertEqual((single['id'], single['total'], single['deal']), ('local', 65, 'within_budget'))

    def test_saves_intention_without_configuring_a_provider(self):
        from myplace.watches import create_router

        with TemporaryDirectory() as tmp, patch.dict('os.environ', {}, clear=True):
            root = Path(tmp)
            store = Store(root / 'state')
            app = FastAPI()
            app.include_router(create_router(store, root / 'plugins'))
            with TestClient(app) as client:
                self.assertEqual(client.get('/api/listings').status_code, 404)
                enable(store, False)
                self.assertEqual(client.get('/api/listings').status_code, 409)
                enable(store)
                created = client.post('/api/listings/watches', json=WATCH)
                self.assertEqual(created.status_code, 201)
                saved, = client.get('/api/listings').json()['watches']
                self.assertEqual(saved['location'], 'Berlin')
                self.assertEqual(saved['name'], WATCH['name'])
                self.assertEqual(saved['source'], 'manual')
                self.assertEqual(saved['offers'], [])
                self.assertEqual(client.delete('/api/listings/watches/' + saved['id']).status_code, 204)
                self.assertEqual(client.get('/api/listings').json()['watches'], [])
