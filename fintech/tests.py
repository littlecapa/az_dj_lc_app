import json
import re
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import URLPattern, URLResolver

from fintech import urls as fintech_urls

SAMPLE_ARGS = {'str': 'DE0005140008', 'slug': 'aktien', 'path': 'test', 'int': '1'}


def _walk(patterns, prefix):
    for p in patterns:
        route = prefix + str(p.pattern)
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, route)
        elif isinstance(p, URLPattern):
            yield re.sub(r'<(?:(\w+):)?\w+>', lambda m: SAMPLE_ARGS[m.group(1) or 'str'], route)


FINTECH_PATHS = sorted(set(_walk(fintech_urls.urlpatterns, '/fintech/')))


@override_settings(FINTECH_API_KEY='test-key')
class FintechAdminOnlyTests(TestCase):
    """Jede URL unter /fintech/ darf nur mit Superuser-Login oder API-Key etwas liefern."""

    def assert_blocked(self, path, method, response):
        allowed = {401, 403, 405}
        if response.status_code == 302:
            self.assertRegex(response['Location'], r'/(admin|accounts)/login/', f'{method} {path}')
        else:
            self.assertIn(response.status_code, allowed, f'{method} {path} ist ohne Admin erreichbar')

    def check_all(self):
        self.assertGreater(len(FINTECH_PATHS), 40)
        for path in FINTECH_PATHS:
            for method in ('get', 'post', 'patch', 'delete'):
                response = getattr(self.client, method)(path)
                self.assert_blocked(path, method.upper(), response)

    def test_anonymous_blocked_everywhere(self):
        self.check_all()

    def test_logged_in_non_staff_blocked_everywhere(self):
        self.client.force_login(User.objects.create_user('crew', password='pw'))
        self.check_all()

    def test_staff_without_superuser_blocked_everywhere(self):
        self.client.force_login(User.objects.create_user('turnierleitung', password='pw', is_staff=True))
        self.check_all()

    def test_wrong_api_key_blocked(self):
        r = self.client.get('/fintech/api/securities/DE0005140008/price', HTTP_X_API_KEY='falsch')
        self.assertEqual(r.status_code, 401)

    def test_superuser_gets_through(self):
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        self.assertEqual(self.client.get('/fintech/backup/').status_code, 200)
        self.assertEqual(self.client.get('/fintech/api/news').status_code, 200)


@override_settings(MCP_READONLY_API_KEY='mcp-key', FINTECH_API_KEY='test-key')
class McpServerTests(TestCase):
    """Rein lesender MCP-Server unter /fintech/mcp (fintech.apis.mcp_server)."""

    def rpc(self, method, params=None, msg_id=1, token='mcp-key'):
        body = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if msg_id is not None:
            body['id'] = msg_id
        return self.client.post('/fintech/mcp', data=json.dumps(body), content_type='application/json',
                                HTTP_AUTHORIZATION=f'Bearer {token}')

    def test_auth_only_with_mcp_key(self):
        r = self.client.post('/fintech/mcp', data='{}', content_type='application/json')
        self.assertEqual(r.status_code, 401)
        self.assertIn('Bearer', r['WWW-Authenticate'])
        # FINTECH_API_KEY öffnet den MCP-Server nicht, egal in welchem Header
        self.assertEqual(self.rpc('ping', token='test-key').status_code, 401)
        r = self.client.post('/fintech/mcp', data='{}', content_type='application/json', HTTP_X_API_KEY='test-key')
        self.assertEqual(r.status_code, 401)
        # Admin-Session ebenfalls nicht
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        r = self.client.post('/fintech/mcp', data='{}', content_type='application/json')
        self.assertEqual(r.status_code, 401)

    @override_settings(MCP_READONLY_API_KEY=None)
    def test_unset_key_blocks_everything(self):
        self.assertEqual(self.rpc('ping', token='').status_code, 401)
        self.assertEqual(self.rpc('ping', token='None').status_code, 401)

    def test_mcp_key_does_not_open_other_endpoints(self):
        for path in ('/fintech/api/portfolio', '/fintech/api/watchlist', '/fintech/export'):
            for headers in ({'HTTP_AUTHORIZATION': 'Bearer mcp-key'}, {'HTTP_X_API_KEY': 'mcp-key'}):
                r = self.client.get(path, **headers)
                self.assertIn(r.status_code, (302, 401, 403), f'{path} {headers}')

    def test_get_not_allowed(self):
        r = self.client.get('/fintech/mcp', HTTP_AUTHORIZATION='Bearer mcp-key')
        self.assertEqual(r.status_code, 405)

    def test_initialize_negotiates_version(self):
        result = self.rpc('initialize', {'protocolVersion': '2025-06-18'}).json()['result']
        self.assertEqual(result['protocolVersion'], '2025-06-18')
        self.assertIn('tools', result['capabilities'])
        result = self.rpc('initialize', {'protocolVersion': '1999-01-01'}).json()['result']
        self.assertEqual(result['protocolVersion'], '2025-11-25')

    def test_notification_returns_202(self):
        self.assertEqual(self.rpc('notifications/initialized', msg_id=None).status_code, 202)

    def test_tools_are_all_read_only(self):
        tools = self.rpc('tools/list').json()['result']['tools']
        self.assertGreaterEqual(len(tools), 7)
        for tool in tools:
            self.assertTrue(tool['annotations']['readOnlyHint'], tool['name'])
            self.assertTrue(re.match(r'^get_', tool['name']), tool['name'])

    def test_get_watchlist_with_filter(self):
        from fintech.models import Asset, Watchlist, WatchlistEntry
        user = User.objects.create_user('owner', password='pw')
        # Migration fintech/0043 legt CoreWeave bereits an
        asset, _ = Asset.objects.update_or_create(
            isin='US21873S1087', defaults={'name': 'CoreWeave', 'current_price': Decimal('100')})
        for name in ('Neo Cloud Anbieter', 'Andere'):
            WatchlistEntry.objects.create(watchlist=Watchlist.objects.create(name=name, user=user), asset=asset)

        result = self.rpc('tools/call', {'name': 'get_watchlist', 'arguments': {}}).json()['result']
        self.assertFalse(result['isError'])
        self.assertEqual(result['structuredContent']['count'], 2)

        result = self.rpc('tools/call', {'name': 'get_watchlist',
                                         'arguments': {'watchlist': 'neo cloud anbieter'}}).json()['result']
        self.assertEqual(result['structuredContent']['count'], 1)
        self.assertEqual(json.loads(result['content'][0]['text'])['entries'][0]['isin'], 'US21873S1087')

    def test_tool_errors(self):
        result = self.rpc('tools/call', {'name': 'get_price_history', 'arguments': {'isin': 'kaputt'}}).json()['result']
        self.assertTrue(result['isError'])
        error = self.rpc('tools/call', {'name': 'get_price_history', 'arguments': {}}).json()['error']
        self.assertEqual(error['code'], -32602)
        error = self.rpc('tools/call', {'name': 'delete_everything'}).json()['error']
        self.assertEqual(error['code'], -32602)
        error = self.rpc('resources/list').json()['error']
        self.assertEqual(error['code'], -32601)
        r = self.client.post('/fintech/mcp', data='{kein json', content_type='application/json',
                             HTTP_AUTHORIZATION='Bearer mcp-key')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error']['code'], -32700)


class CurrencyProxySarTests(TestCase):
    def test_sar_uses_usd_peg(self):
        from datetime import datetime, timezone
        from fintech.apis.services.exchange_rate_proxy import CurrencyProxy
        proxy = CurrencyProxy()
        proxy._data, proxy._fetched_at = {'rates': {'USD': '1.1'}}, datetime.now(timezone.utc)
        self.assertEqual(proxy.get_rate('SAR'), Decimal('4.125'))


class WatchlistLinkTests(TestCase):
    def test_link_button_only_when_set(self):
        from fintech.models import Watchlist
        admin = User.objects.create_superuser('admin', password='pw')
        self.client.force_login(admin)
        wl = Watchlist.objects.create(name='AAA Zertifikate', user=admin)
        url = '/fintech/watchlist-performance/AAA Zertifikate/'
        self.assertNotContains(self.client.get(url), 'Rechner öffnen')
        wl.link = 'https://docs.google.com/spreadsheets/d/abc'
        wl.save()
        self.assertContains(self.client.get(url), 'href="https://docs.google.com/spreadsheets/d/abc"')


class PriceFetchFailureTicketTests(TestCase):
    def test_no_ticket_for_lookthrough_placeholders(self):
        from unittest import mock
        from fintech.models import Asset, Holdings, Watchlist, WatchlistEntry
        from fintech.services import report_price_fetch_failures

        def asset(isin, quantity=None):
            a = Asset.objects.create(isin=isin, name=isin, asset_class='STOCK')
            if quantity is not None:
                Holdings.objects.create(asset=a, quantity=Decimal(quantity), average_purchase_price=Decimal('0'))
            return a

        asset('XS3104481257', '0')  # Anleihe nur über einen Fonds
        asset('DE0005140008', '5')  # eigener Bestand
        watched = asset('US00724F1012')
        wl = Watchlist.objects.create(name='Test', user=User.objects.create_user('u'))
        WatchlistEntry.objects.create(watchlist=wl, asset=watched)
        failures = [{'isin': i, 'name': i, 'asset_class': 'STOCK', 'error': 'kein Kurs'}
                    for i in ('XS3104481257', 'DE0005140008', 'US00724F1012')]

        with mock.patch('fintech.services.JiraClient') as jira:
            report_price_fetch_failures(failures[:1])
            jira.assert_not_called()
            report_price_fetch_failures(failures)
            description = jira.return_value.create_issue.call_args.kwargs['description']
        self.assertIn('DE0005140008', description)
        self.assertIn('US00724F1012', description)
        self.assertNotIn('XS3104481257', description)


class IsinChangeTests(TestCase):
    """ISIN-Wechsel (fintech/isin_change.py, Command change_isin, Seite /fintech/isin-change/)."""

    OLD, NEW = 'DE000PFSE212', 'DE000PFSE253'

    def setUp(self):
        from django.utils import timezone
        from fintech.models import (
            Asset, FondHolding, Holdings, NewsEvent, Price, PriceAlarm, Watchlist, WatchlistEntry,
        )
        self.user = User.objects.create_superuser('littlecapa', password='pw')
        self.asset = Asset.objects.create(
            isin=self.OLD, wkn='PFSE21', symbol='XETR-PFSE', name='Pfisterer Holding',
            price_fetch_blocked=True, price_fetch_failing_since=timezone.now(),
        )
        self.other = Asset.objects.create(isin='DE0007164600', wkn='716460', name='SAP')
        self.fund = Asset.objects.create(isin='IE00B4L5Y983', name='MSCI World', asset_class='ETF')
        Holdings.objects.create(asset=self.asset, quantity=Decimal('30'), average_purchase_price=Decimal('62.80'))
        Price.objects.create(asset=self.asset, current_price=Decimal('67.85'), timestamp=timezone.now())
        Price.objects.create(asset=self.other, current_price=Decimal('210'), timestamp=timezone.now())
        watchlist = Watchlist.objects.create(name='Test', user=self.user)
        WatchlistEntry.objects.create(watchlist=watchlist, asset=self.asset)
        PriceAlarm.objects.create(asset=self.asset, target_price=Decimal('80'))
        FondHolding.objects.create(fund=self.fund, holding=self.asset, percentage=Decimal('1.5'))
        event = NewsEvent.objects.create(event_type='new_high', new_value=Decimal('70'))
        event.assets.add(self.asset, self.other)

    def patch_lookups(self, figi='XETR-PFSE', yahoo=None, price=Decimal('68.00'), wkn=None):
        """Externe Abfragen ersetzen; yahoo = {isin: symbol}."""
        from unittest import mock
        from fintech import isin_change
        yahoo = yahoo or {}
        pm = mock.Mock()
        pm.isin2price.return_value = price
        pm.isin2wkn.return_value = wkn
        patches = [
            mock.patch.object(isin_change, '_lookup_tradingview_symbol', return_value=figi),
            mock.patch.object(isin_change, '_lookup_yahoo_symbol', side_effect=lambda isin: yahoo.get(isin)),
            mock.patch.object(isin_change, '_provider_manager', return_value=pm),
            mock.patch('fintech.services._provider_manager', pm),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return pm

    def test_moves_everything_and_deletes_old(self):
        from fintech.isin_change import change_isin
        from fintech.models import (
            Asset, FondHolding, Holdings, NewsEvent, Price, PriceAlarm, WatchlistEntry,
        )
        created_at = self.asset.created_at
        result = change_isin(self.OLD.lower(), f' {self.NEW} ')

        self.assertFalse(Asset.objects.filter(pk=self.OLD).exists())
        new = Asset.objects.get(pk=self.NEW)
        self.assertEqual((new.name, new.symbol), ('Pfisterer Holding', 'XETR-PFSE'))
        self.assertEqual(new.current_price, Decimal('67.85'))
        self.assertEqual(new.created_at, created_at)
        self.assertIsNone(new.wkn)
        # Der blockierte Kurs-Abruf galt der alten ISIN
        self.assertFalse(new.price_fetch_blocked)
        self.assertIsNone(new.price_fetch_failing_since)

        self.assertEqual(Holdings.objects.get(asset=new).quantity, Decimal('30'))
        self.assertEqual(Price.objects.filter(asset=new).count(), 1)
        self.assertEqual(WatchlistEntry.objects.filter(asset=new).count(), 1)
        self.assertEqual(PriceAlarm.objects.filter(asset=new).count(), 1)
        self.assertEqual(FondHolding.objects.get(fund=self.fund).holding_id, self.NEW)
        self.assertEqual(set(NewsEvent.objects.get().assets.values_list('isin', flat=True)), {self.NEW, 'DE0007164600'})
        # Fremde Daten bleiben unberührt
        self.assertEqual(Price.objects.filter(asset=self.other).count(), 1)
        self.assertEqual(result.total_moved, 6)

    def test_dry_run_changes_nothing(self):
        from fintech.isin_change import change_isin
        from fintech.models import Asset, Holdings
        result = change_isin(self.OLD, self.NEW, dry_run=True)
        self.assertEqual(result.total_moved, 6)
        self.assertFalse(Asset.objects.filter(pk=self.NEW).exists())
        old = Asset.objects.get(pk=self.OLD)
        self.assertEqual(old.wkn, 'PFSE21')
        self.assertTrue(old.price_fetch_blocked)
        self.assertEqual(Holdings.objects.get().asset_id, self.OLD)

    def test_invalid_input_is_rejected(self):
        from fintech.isin_change import IsinChangeError, change_isin
        from fintech.models import Asset
        vorher = set(Asset.objects.values_list('pk', flat=True))
        for old, new in (
            ('kaputt', self.NEW), (self.OLD, 'DE123'), (self.OLD, self.OLD),
            ('DE0000000000', self.NEW),      # altes Asset unbekannt
            (self.OLD, 'DE0007164600'),      # neue ISIN schon vergeben
        ):
            with self.assertRaises(IsinChangeError, msg=f'{old} → {new}'):
                change_isin(old, new)
        self.assertEqual(set(Asset.objects.values_list('pk', flat=True)), vorher)
        self.assertEqual(Asset.objects.get(pk=self.OLD).wkn, 'PFSE21')

    def test_holdings_reference_follows(self):
        from fintech.isin_change import change_isin
        from fintech.models import Asset
        Asset.objects.filter(pk=self.fund.pk).update(holdings_reference=self.asset)
        change_isin(self.OLD, self.NEW)
        self.assertEqual(Asset.objects.get(pk=self.fund.pk).holdings_reference_id, self.NEW)

    def test_attributes_set_automatically(self):
        from fintech.isin_change import change_isin, needs_manual_review, refresh_attributes
        from fintech.models import Asset, Price
        self.patch_lookups(figi='XETR-PFSE', yahoo={self.NEW: 'PFSE.DE'})
        change_isin(self.OLD, self.NEW)
        attributes = refresh_attributes(self.OLD, self.NEW)
        new = Asset.objects.get(pk=self.NEW)
        self.assertEqual(new.wkn, 'PFSE25')       # aus der deutschen ISIN abgeleitet
        self.assertEqual(new.symbol, 'XETR-PFSE')
        self.assertIsNone(new.yahoo_symbol)        # Yahoo findet die neue ISIN, kein Override nötig
        self.assertEqual(new.current_price, Decimal('68.00'))
        self.assertEqual(Price.objects.filter(asset=new).count(), 2)
        self.assertFalse(needs_manual_review(attributes))

    def test_yahoo_falls_back_to_old_ticker(self):
        from fintech.isin_change import change_isin, refresh_attributes
        from fintech.models import Asset
        pm = self.patch_lookups(yahoo={self.OLD: 'PFSE.DE'})
        change_isin(self.OLD, self.NEW)
        refresh_attributes(self.OLD, self.NEW)
        self.assertEqual(Asset.objects.get(pk=self.NEW).yahoo_symbol, 'PFSE.DE')
        self.assertEqual(pm.isin2price.call_args.kwargs['yahoo_symbol'], 'PFSE.DE')

    def test_unresolved_attributes_need_review(self):
        from fintech.isin_change import MANUAL, change_isin, needs_manual_review, refresh_attributes
        from fintech.models import Asset
        self.patch_lookups(figi=None, price=None)
        change_isin(self.OLD, self.NEW)
        attributes = refresh_attributes(self.OLD, self.NEW)
        self.assertTrue(needs_manual_review(attributes))
        status = {a.label: a.status for a in attributes}
        self.assertEqual(status['Symbol (TradingView)'], MANUAL)
        self.assertEqual(status['Yahoo-Symbol'], MANUAL)
        self.assertEqual(status['Kurs'], MANUAL)
        self.assertEqual(Asset.objects.get(pk=self.NEW).symbol, 'XETR-PFSE')  # altes Symbol bleibt stehen

    def test_dry_run_attributes_save_nothing(self):
        from fintech.isin_change import refresh_attributes
        from fintech.models import Asset, Price
        self.patch_lookups(figi='XETR-NEU', yahoo={self.OLD: 'PFSE.DE'})
        attributes = refresh_attributes(self.OLD, self.NEW, dry_run=True)
        self.assertEqual({a.label: a.new for a in attributes}['WKN'], 'PFSE25')
        old = Asset.objects.get(pk=self.OLD)
        self.assertEqual((old.wkn, old.symbol, old.yahoo_symbol), ('PFSE21', 'XETR-PFSE', None))
        self.assertEqual(Price.objects.filter(asset=old).count(), 1)

    def test_command(self):
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from fintech.models import Asset
        self.patch_lookups(yahoo={self.NEW: 'PFSE.DE'})
        out = StringIO()
        call_command('change_isin', self.OLD, self.NEW, '--dry-run', stdout=out)
        self.assertIn('[Dry-Run]', out.getvalue())
        self.assertTrue(Asset.objects.filter(pk=self.OLD).exists())
        call_command('change_isin', self.OLD, self.NEW, stdout=out)
        self.assertEqual(Asset.objects.get(pk=self.NEW).wkn, 'PFSE25')
        with self.assertRaises(CommandError):
            call_command('change_isin', self.OLD, self.NEW, stdout=out)

    def test_page(self):
        from fintech.models import Asset
        self.patch_lookups(figi=None, yahoo={self.NEW: 'PFSE.DE'})
        self.client.force_login(self.user)
        url = '/fintech/isin-change/'
        self.assertContains(self.client.get(url), 'Alte ISIN')
        self.assertContains(self.client.get('/fintech/'), url)

        r = self.client.post(url, {'old_isin': self.OLD, 'new_isin': self.NEW, 'dry_run': 'on'})
        self.assertContains(r, 'Dry-Run – es wurde nichts gespeichert')
        self.assertContains(r, 'Jetzt ausführen')
        self.assertTrue(Asset.objects.filter(pk=self.OLD).exists())

        r = self.client.post(url, {'old_isin': self.OLD, 'new_isin': self.NEW})
        self.assertContains(r, 'ISIN-Wechsel ausgeführt')
        # Symbol ließ sich nicht automatisch klären → Link auf Change Asset der NEUEN ISIN
        self.assertContains(r, f'/admin/fintech/asset/{self.NEW}/change/')
        self.assertFalse(Asset.objects.filter(pk=self.OLD).exists())

        r = self.client.post(url, {'old_isin': self.OLD, 'new_isin': self.NEW})
        self.assertContains(r, 'Nicht ausgeführt')


class PortfolioSnapshotTests(TestCase):
    """Tageswerte von /fintech/winner/ (PortfolioSnapshot) und Seite /fintech/history/."""

    def setUp(self):
        from fintech.models import Asset, Holdings
        self.asset = Asset.objects.create(isin='DE0007164600', name='SAP', current_price=Decimal('120'))
        Holdings.objects.create(asset=self.asset, quantity=Decimal('10'),
                                average_purchase_price=Decimal('100'), category=20)

    def test_snapshot_matches_winner_summary_and_overwrites_same_day(self):
        from fintech.models import PortfolioSnapshot
        from fintech.services import save_portfolio_snapshot

        s = save_portfolio_snapshot()
        self.assertEqual(s.invested, Decimal('1000.00'))
        self.assertEqual(s.current, Decimal('1200.00'))
        self.assertEqual(s.total_perc, Decimal('20.0000'))

        self.asset.current_price = Decimal('90')
        self.asset.save()
        save_portfolio_snapshot()
        self.assertEqual(PortfolioSnapshot.objects.count(), 1)
        s = PortfolioSnapshot.objects.get()
        self.assertEqual(s.current, Decimal('900.00'))
        self.assertEqual(s.total_perc, Decimal('-10.0000'))

    def test_update_prices_saves_snapshot_but_not_on_dry_run(self):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        from fintech.models import PortfolioSnapshot

        with mock.patch('fintech.management.commands.update_prices.Command._get_assets_to_update',
                        new=mock.AsyncMock(return_value=[])):
            call_command('update_prices', '--dry-run', stdout=StringIO())
            self.assertFalse(PortfolioSnapshot.objects.exists())
            call_command('update_prices', stdout=StringIO())
        self.assertEqual(PortfolioSnapshot.objects.get().current, Decimal('1200.00'))

    def test_history_page(self):
        from fintech.services import save_portfolio_snapshot
        save_portfolio_snapshot()
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        r = self.client.get('/fintech/history/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'history-data')
        self.assertContains(self.client.get('/fintech/'), '/fintech/history/')


@override_settings(TRIGGER_API_KEY='trigger-key', FINTECH_API_KEY='test-key')
class UpdatePriceTriggerTests(TransactionTestCase):
    """POST /fintech/trigger/api/update_price/ — Token-Auth und Round-Robin-Kursupdate (fintech/triggers.py).

    TransactionTestCase, weil update_prices Teile der DB-Arbeit in Threads erledigt."""

    URL = '/fintech/trigger/api/update_price/'
    AUTH = {'HTTP_AUTHORIZATION': 'Bearer trigger-key'}
    ISINS = [f'DE00000000{i:02d}' for i in range(10)]

    def setUp(self):
        from fintech.models import Asset, Holdings
        for isin in self.ISINS:
            asset = Asset.objects.create(isin=isin, name=isin, asset_class='STOCK', current_price=Decimal('100'))
            Holdings.objects.create(asset=asset, quantity=Decimal('1'), average_purchase_price=Decimal('100'))

    def _patch_fetch(self, fetch):
        from unittest import mock
        patcher = mock.patch('fintech.management.commands.update_prices.Command._fetch_price',
                             side_effect=fetch, autospec=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ok(self, command, isin, asset_class, yahoo_symbol=None):
        return Decimal('101')

    def test_auth_only_with_trigger_key(self):
        self._patch_fetch(self._ok)
        self.assertEqual(self.client.post(self.URL).status_code, 401)
        self.assertEqual(self.client.post(self.URL, HTTP_AUTHORIZATION='Bearer falsch').status_code, 401)
        # FINTECH_API_KEY und Superuser-Session öffnen den Trigger nicht
        self.assertEqual(self.client.post(self.URL, HTTP_X_API_KEY='test-key').status_code, 401)
        self.assertEqual(self.client.post(self.URL, HTTP_AUTHORIZATION='Bearer test-key').status_code, 401)
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        self.assertEqual(self.client.post(self.URL).status_code, 401)
        self.client.logout()
        # Der Trigger-Key öffnet umgekehrt nichts anderes
        r = self.client.get('/fintech/export', **self.AUTH)
        self.assertIn(r.status_code, (302, 401, 403))
        self.assertEqual(self.client.post(self.URL, **self.AUTH).status_code, 200)

    @override_settings(TRIGGER_API_KEY=None)
    def test_unset_key_blocks_everything(self):
        self.assertEqual(self.client.post(self.URL, HTTP_AUTHORIZATION='Bearer None').status_code, 401)
        self.assertEqual(self.client.post(self.URL, HTTP_AUTHORIZATION='Bearer ').status_code, 401)

    def test_method_name_and_parameter_errors(self):
        self.assertEqual(self.client.get(self.URL, **self.AUTH).status_code, 405)
        r = self.client.post('/fintech/trigger/api/gibts_nicht/', **self.AUTH)
        self.assertEqual(r.status_code, 404)
        self.assertIn('update_price', r.json()['triggers'])
        for bad in ('abc', '0', '-5', '101'):
            r = self.client.post(f'{self.URL}?percent={bad}', **self.AUTH)
            self.assertEqual(r.status_code, 400, bad)
            self.assertIn('percent', r.json()['error'])

    def test_round_robin_covers_every_asset(self):
        from fintech.models import Asset
        self._patch_fetch(self._ok)
        seen = []
        for _ in range(4):  # 30 % von 10 = 3 je Aufruf → nach 4 Aufrufen jedes Asset mindestens einmal
            r = self.client.post(f'{self.URL}?percent=30', **self.AUTH)
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertEqual(data['selected'], 3)
            self.assertEqual(len(data['updated']), 3)
            seen += [row['isin'] for row in data['updated']]
        self.assertEqual(set(seen), set(self.ISINS))
        self.assertEqual(len(set(seen[:9])), 9)  # die ersten drei Runden ohne Doppelte
        self.assertFalse(Asset.objects.filter(price_attempted_at__isnull=True).exists())
        self.assertEqual(Asset.objects.get(isin=self.ISINS[0]).current_price, Decimal('101'))

    def test_failing_asset_does_not_abort_and_moves_to_the_back(self):
        from fintech.models import Asset
        broken = self.ISINS[0]

        def fetch(command, isin, asset_class, yahoo_symbol=None):
            if isin == broken:
                raise RuntimeError('Comdirect 401')
            return None if isin == self.ISINS[1] else Decimal('101')

        self._patch_fetch(fetch)
        data = self.client.post(f'{self.URL}?percent=50', **self.AUTH).json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['selected'], 5)
        self.assertEqual(len(data['updated']), 3)
        failed = {row['isin']: row['error'] for row in data['failed']}
        self.assertEqual(set(failed), {broken, self.ISINS[1]})
        self.assertIn('Comdirect 401', failed[broken])
        self.assertIsNotNone(Asset.objects.get(isin=broken).price_fetch_failing_since)
        # Nächster Aufruf nimmt erst die übrigen fünf, das kaputte Asset kommt danach wieder dran
        data = self.client.post(f'{self.URL}?percent=50', **self.AUTH).json()
        self.assertEqual({row['isin'] for row in data['updated']}, set(self.ISINS[5:]))
        data = self.client.post(f'{self.URL}?percent=10', **self.AUTH).json()
        self.assertIn(broken, [row['isin'] for row in data['failed']])

    def test_time_budget_reports_timeouts(self):
        import time
        from io import StringIO
        from django.core.management import call_command
        from fintech.management.commands.update_prices import Command

        def slow(command, isin, asset_class, yahoo_symbol=None):
            time.sleep(1)
            return Decimal('101')

        self._patch_fetch(slow)
        command = Command(stdout=StringIO(), stderr=StringIO())
        call_command(command, percent=100, time_budget=0.3)
        self.assertEqual(command.results['selected'], 10)
        self.assertEqual(len(command.results['timeout']), 10)
        self.assertEqual(command.results['updated'], [])


@override_settings(TRIGGER_API_KEY='trigger-key')
class MoreTriggerTests(TestCase):
    """Trigger update_etf_holdings, update_news, update_week52 (fintech/triggers.py) mit Round Robin."""

    AUTH = {'HTTP_AUTHORIZATION': 'Bearer trigger-key'}

    def _post(self, name, percent):
        r = self.client.post(f'/fintech/trigger/api/{name}/?percent={percent}', **self.AUTH)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def _asset(self, isin, asset_class='STOCK', quantity='1'):
        from fintech.models import Asset, Holdings
        asset = Asset.objects.create(isin=isin, name=f'Name {isin}', asset_class=asset_class)
        Holdings.objects.create(asset=asset, quantity=Decimal(quantity), average_purchase_price=Decimal('1'))
        return asset

    def test_all_triggers_listed_and_need_key(self):
        r = self.client.post('/fintech/trigger/api/gibts_nicht/', **self.AUTH)
        self.assertEqual(set(r.json()['triggers']),
                         {'update_price', 'update_etf_holdings', 'update_news', 'update_week52'})
        for name in r.json()['triggers']:
            self.assertEqual(self.client.post(f'/fintech/trigger/api/{name}/').status_code, 401, name)
            self.assertEqual(self.client.post(f'/fintech/trigger/api/{name}/?percent=0', **self.AUTH).status_code,
                             400, name)

    def test_etf_holdings_round_robin(self):
        from unittest import mock
        from fintech.models import FondHolding
        funds = [self._asset(f'IE00000000{i}', 'ETF') for i in range(3)]
        stock = self._asset('US0000000001', quantity='0')
        top = [{'isin': stock.isin, 'name': stock.name, 'percentage': Decimal('5')}]

        def holdings(isin):
            if isin == funds[1].isin:
                raise RuntimeError('JustETF down')
            return top

        module = 'fintech.management.commands.update_etf_holdings'
        with mock.patch(f'{module}.JustEtfRequest') as justetf, \
                mock.patch(f'{module}._is_nested_fund', return_value=False):
            justetf.return_value.get_top_holdings.side_effect = holdings
            seen = []
            for _ in range(3):
                data = self._post('update_etf_holdings', 30)  # 30 % von 3 → 1 Fonds je Aufruf
                self.assertEqual(data['selected'], 1)
                seen += [row['isin'] for row in data['updated'] + data['failed']]
        self.assertEqual(sorted(seen), sorted(f.isin for f in funds))
        self.assertEqual(FondHolding.objects.filter(holding=stock).count(), 2)

    def test_news_round_robin_and_time_budget(self):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        from fintech.management.commands.update_news import Command
        from fintech.models import NewsArticle
        from tasks.models import RoundRobinMark
        rows = [{'isin': f'DE00000000{i}', 'name': f'Firma {i}', 'row_key': f'DE00000000{i}'} for i in range(4)]

        def news(query, count):
            if query.startswith('Firma 0'):
                raise RuntimeError('Google 429')
            return [{'link': f'https://example.org/{query}', 'title': query, 'source': 'X'}]

        module = 'fintech.management.commands.update_news'
        with mock.patch(f'{module}.get_news_target_rows', return_value=rows), \
                mock.patch(f'{module}.YahooFinanceRequest') as yahoo, \
                mock.patch(f'{module}.GoogleNewsRequest') as google:
            yahoo.return_value.isin2news.return_value = []
            google.return_value.search_news.side_effect = news
            data = self._post('update_news', 50)
            self.assertEqual(data['selected'], 2)
            self.assertEqual([r['isin'] for r in data['failed']], ['DE000000000'])
            self.assertEqual([r['isin'] for r in data['updated']], ['DE000000001'])
            data = self._post('update_news', 50)
            self.assertEqual([r['isin'] for r in data['updated']], ['DE000000002', 'DE000000003'])
            self.assertEqual(NewsArticle.objects.count(), 3)

            # Zeitbudget 0: nichts angefasst, nichts markiert
            RoundRobinMark.objects.all().delete()
            command = Command(stdout=StringIO(), stderr=StringIO())
            call_command(command, percent=100, time_budget=0)
            self.assertEqual(len(command.results['deferred']), 4)
            self.assertFalse(RoundRobinMark.objects.exists())

    def test_week52_only_due_assets(self):
        from datetime import timedelta
        from unittest import mock
        from django.utils import timezone
        from fintech.models import FiftyTwoWeekRange
        fresh, blocked, expired, missing, broken = (self._asset(f'DE00000001{i}') for i in range(5))
        self._asset('DE000000019', quantity='0')  # nur Look-Through, nicht auf /overall/
        FiftyTwoWeekRange.objects.create(asset=fresh, week52_high=Decimal('9'), week52_low=Decimal('1'))
        FiftyTwoWeekRange.objects.create(asset=blocked, skip_yahoo=True)
        FiftyTwoWeekRange.objects.create(asset=expired, week52_high=Decimal('9'), week52_low=Decimal('1'),
                                         fetched_at=timezone.now() - timedelta(days=400))

        def fetch(isin):
            if isin == broken.isin:
                raise RuntimeError('yahoo: 404; comdirect: 401')
            return Decimal('20'), Decimal('10'), 'yahoo'

        with mock.patch('fintech.management.commands.update_week52.fetch_week52_eur', side_effect=fetch):
            data = self._post('update_week52', 100)
        self.assertEqual(data['due'], 3)
        self.assertEqual({r['isin'] for r in data['updated']}, {expired.isin, missing.isin})
        self.assertEqual([r['isin'] for r in data['failed']], [broken.isin])
        self.assertEqual(FiftyTwoWeekRange.objects.get(asset=expired).week52_high, Decimal('20'))
        self.assertEqual(FiftyTwoWeekRange.objects.get(asset=fresh).week52_high, Decimal('9'))
        self.assertTrue(FiftyTwoWeekRange.objects.get(asset=blocked).skip_yahoo)

        with mock.patch('fintech.management.commands.update_week52.fetch_week52_eur', side_effect=fetch):
            data = self._post('update_week52', 20)  # 20 % von 5 Assets → 1, nur der fällige broken
        self.assertEqual((data['due'], data['selected']), (1, 1))


class WinnerDayChangeTests(TestCase):
    """Tageswerte auf /fintech/winner/: nur gegen einen aktuellen, plausiblen Vortageskurs.

    Anlass: Alphabet A stand am 08.12.2026 mit −20,53 % in „📉 Day“, weil der letzte
    gespeicherte Kurs vor heute vom Mai 2026 war (334,85 € → 266,10 €)."""

    # Feste Uhrzeit: Mittwoch 16.12.2026, 14:00 deutscher Zeit (Handelstag, nach 09:00)
    NOW = datetime(2026, 12, 16, 13, 0, tzinfo=dt_timezone.utc)

    def setUp(self):
        from datetime import timedelta
        from fintech.models import Asset, Holdings, Price
        patcher = mock.patch('django.utils.timezone.now', return_value=self.NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        now = self.NOW

        def position(isin, name, asset_class, prices, qty='10', avg='200'):
            asset = Asset.objects.create(isin=isin, name=name, asset_class=asset_class)
            for days_ago, price in prices:
                Price.objects.create(asset=asset, current_price=Decimal(price),
                                     timestamp=now - timedelta(days=days_ago))
            Holdings.objects.create(asset=asset, quantity=Decimal(qty),
                                    average_purchase_price=Decimal(avg), category=20)

        # Letzter Kurs vor heute ist 194 Tage alt
        position('US02079K3059', 'Alphabet A', 'STOCK', [(194, '334.85'), (0, '266.10')], avg='219.74')
        # Normaler Tag: +1 %
        position('DE0007164600', 'SAP', 'STOCK', [(1, '100'), (0, '101')])
        # Kursfehler: −40 % gegen gestern
        position('DE0005140008', 'Deutsche Bank', 'STOCK', [(1, '20'), (0, '12')])

    def _rows(self):
        from fintech.services import winner_rows
        return {r['isin']: r for r in winner_rows()}

    def test_stale_reference_is_not_a_day_change(self):
        r = self._rows()['US02079K3059']
        self.assertIsNone(r['day_perc'])
        self.assertIsNone(r['yesterday'])
        self.assertEqual(r['day_problem'], 'stale')
        self.assertAlmostEqual(float(r['day_raw_perc']), -20.53, places=2)
        self.assertAlmostEqual(float(r['total_perc']), 21.10, places=1)

    def test_normal_and_implausible_day_change(self):
        rows = self._rows()
        self.assertEqual(rows['DE0007164600']['day_perc'], Decimal('1'))
        self.assertIsNone(rows['DE0007164600']['day_problem'])
        self.assertIsNone(rows['DE0005140008']['day_perc'])
        self.assertEqual(rows['DE0005140008']['day_problem'], 'implausible')

    def test_day_totals_only_count_valid_positions(self):
        from fintech.services import winner_rows, winner_totals
        t = winner_totals(winner_rows())
        self.assertEqual(t['yesterday'], Decimal('1000'))
        self.assertEqual(t['day_current'], Decimal('1010'))

    def test_page_lists_flagged_positions_outside_day_columns(self):
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        r = self.client.get('/fintech/winner/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x['isin'] for x in r.context['day_worst']], ['DE0007164600'])
        self.assertEqual(r.context['day_abs_total'], Decimal('10'))
        self.assertEqual({x['isin'] for x in r.context['day_flagged']}, {'US02079K3059', 'DE0005140008'})
        self.assertContains(r, 'kein aktueller Vortageskurs')

    def test_top_n_default_and_all_switch(self):
        from fintech.models import Asset, Holdings
        from fintech.views import TOP_N
        for i in range(TOP_N + 2):
            a = Asset.objects.create(isin=f'XX000000{i:04d}', name=f'Pos {i}', asset_class='STOCK',
                                     current_price=Decimal(100 + i))
            Holdings.objects.create(asset=a, quantity=Decimal('1'),
                                    average_purchase_price=Decimal('100'), category=20)
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        r = self.client.get('/fintech/winner/')
        self.assertEqual(len(r.context['total_best']), TOP_N)
        self.assertFalse(r.context['show_all'])
        self.assertContains(r, 'id="show-all-switch"')
        self.assertEqual(len(r.context['total_worst']), TOP_N)
        r = self.client.get('/fintech/winner/?all=1')
        self.assertTrue(r.context['show_all'])
        # 15 Positionen (12 + 3 aus setUp): jede genau einmal, links 8, rechts 7
        best, worst = r.context['total_best'], r.context['total_worst']
        self.assertEqual((len(best), len(worst)), (8, 7))
        self.assertEqual(len({x['isin'] for x in best + worst}), TOP_N + 2 + 3)
        self.assertGreaterEqual(min(x['total_perc'] for x in best), max(x['total_perc'] for x in worst))
        self.assertEqual(worst[0]['total_perc'], min(x['total_perc'] for x in worst))  # schlechteste zuerst

    def test_fixed_total_perc_ignores_price(self):
        from fintech.models import Asset, Holdings
        a = Asset.objects.create(isin='DE000DTR0CK8', name='Daimler Truck', asset_class='STOCK',
                                 current_price=Decimal('42'))
        Holdings.objects.create(asset=a, quantity=Decimal('37'), average_purchase_price=Decimal('0'),
                                category=20, fixed_total_perc=Decimal('50'))
        self.assertEqual(self._rows()['DE000DTR0CK8']['total_perc'], Decimal('50'))
        a.current_price = Decimal('10'); a.save()
        self.assertEqual(self._rows()['DE000DTR0CK8']['total_perc'], Decimal('50'))

    def test_trading_day_boundaries(self):
        from fintech.services import trading_day, MARKET_TZ
        def td(y, m, d, hh, mm=0):
            return trading_day(datetime(y, m, d, hh, mm, tzinfo=MARKET_TZ))
        t = td(2026, 12, 16, 14)                      # Mittwoch nachmittags
        self.assertEqual(str(t.date), '2026-12-16')
        self.assertEqual(t.ref_cutoff, datetime(2026, 12, 16, 3, 0, tzinfo=MARKET_TZ))
        t = td(2026, 12, 16, 8, 30)                   # vor 09:00 → noch Dienstag
        self.assertEqual(str(t.date), '2026-12-15')
        self.assertEqual(t.ref_cutoff, datetime(2026, 12, 15, 3, 0, tzinfo=MARKET_TZ))
        t = td(2026, 12, 19, 12)                      # Samstag → Freitag gegen Donnerstag
        self.assertEqual(str(t.date), '2026-12-18')
        self.assertEqual(t.ref_cutoff, datetime(2026, 12, 18, 3, 0, tzinfo=MARKET_TZ))
        t = td(2026, 12, 21, 10)                      # Montag: alles vor Mo 03:00 = Freitagsschluss
        self.assertEqual(t.ref_cutoff, datetime(2026, 12, 21, 3, 0, tzinfo=MARKET_TZ))

    def test_reference_is_last_price_before_3am(self):
        """IREN am 17.12.2026: Abruf 20:30 (mitten im US-Handel), US-Schluss erst um
        23:00 abgerufen. Vortageskurs muss der US-Schluss sein, nicht der 20:30-Kurs
        (mit Schnitt 22:00 zeigte die App +1,28 % = gestrige letzte US-Stunden)."""
        from fintech.models import Asset, Holdings, Price
        a = Asset.objects.create(isin='AU0000185993', name='IREN', asset_class='STOCK')
        for ts, price in [(datetime(2026, 12, 15, 19, 30), '11.3369'),  # Di 20:30 Berlin
                          (datetime(2026, 12, 15, 22, 0), '11.4817'),   # Di 23:00, US-Schluss
                          (datetime(2026, 12, 16, 3, 0), '11.4817'),    # Mi 04:00, nach dem Schnitt
                          (datetime(2026, 12, 16, 12, 0), '12.0'),]:    # Mi 13:00
            Price.objects.create(asset=a, current_price=Decimal(price),
                                 timestamp=ts.replace(tzinfo=dt_timezone.utc))
        Holdings.objects.create(asset=a, quantity=Decimal('1'), average_purchase_price=Decimal('20'), category=20)
        r = self._rows()['AU0000185993']
        self.assertEqual(r['yesterday'], Decimal('11.4817'))
        self.assertEqual(r['price_time'], '13:00')

    def test_price_before_open_is_no_price_today(self):
        from fintech.models import Asset, Holdings, Price
        a = Asset.objects.create(isin='DE0005190003', name='BMW', asset_class='STOCK')
        for ts, price in [(datetime(2026, 12, 15, 16, 30), '58.88'),  # Di 17:30 Berlin
                          (datetime(2026, 12, 16, 7, 45), '58.72')]:  # Mi 08:45 Berlin, vor Öffnung
            Price.objects.create(asset=a, current_price=Decimal(price),
                                 timestamp=ts.replace(tzinfo=dt_timezone.utc))
        Holdings.objects.create(asset=a, quantity=Decimal('10'), average_purchase_price=Decimal('50'), category=20)
        r = self._rows()['DE0005190003']
        self.assertIsNone(r['day_perc'])
        self.assertIsNone(r['yesterday'])
        self.assertEqual(r['day_problem'], 'no_price_today')
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        page = self.client.get('/fintech/winner/?all=1')
        self.assertEqual([x['isin'] for x in page.context['day_no_price']], ['DE0005190003'])
        day_isins = {x['isin'] for x in page.context['day_best'] + page.context['day_worst']}
        self.assertNotIn('DE0005190003', day_isins)
        self.assertNotIn('DE0005190003', {x['isin'] for x in page.context['day_flagged']})
        self.assertContains(page, 'Noch kein Kurs heute (1)')
        self.assertEqual(page.context['day_abs_total'], Decimal('10'))  # nur SAP

    def test_other_portfolio_pages_use_same_reference(self):
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        r = self.client.get('/fintech/overall/')
        rows = {x['isin']: x for x in r.context['rows']}
        self.assertIsNone(rows['US02079K3059']['day_perc'])
        self.assertEqual(rows['DE0007164600']['day_perc'], Decimal('1'))
        self.assertEqual(r.context['day_total_abs'], Decimal('10'))
        r = self.client.get('/fintech/portfolio/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['day_abs_total'], Decimal('10'))

    def test_category_page_day_total(self):
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        from fintech.views import _ID_TO_SLUG
        r = self.client.get(f'/fintech/portfolio/{_ID_TO_SLUG[20]}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['day_total_abs'], Decimal('10'))


class ComdirectCurrencyTests(TestCase):
    """Comdirect-Seiten zeigen bei US-Aktien den Nasdaq/NYSE-Kurs in USD — die
    52W-Werte dürfen dann nicht als EUR gespeichert werden (Alphabet A: 287,75 USD)."""

    @staticmethod
    def _page(price, desc, currency_attr=True):
        cur = '<meta itemprop="priceCurrency" content="USD">' if currency_attr else ''
        return (
            f'<meta itemprop="description" content="{desc}">'
            f'<span itemprop="price" content="{price}"></span>{cur}'
            '<th class="x">52W Hoch</th><td class="y">408,61</td>'
            '<th class="x">52W Tief</th><td class="y">262,73</td>'
        )

    def test_week52_currency_from_schema_org(self):
        from fintech.apis.services.comdirect_finance import _extract_week52
        d = _extract_week52(self._page('287.75', 'Alphabet A, Nasdaq, Kurs: 287,75 USD'))
        self.assertEqual(d['currency'], 'USD')
        self.assertEqual(d['high'], '408.61')

    def test_week52_currency_from_description(self):
        from fintech.apis.services.comdirect_finance import _extract_week52
        d = _extract_week52(self._page(
            '287.75', 'Alphabet A, Nasdaq, Kurs: 287,75 USD, Xetra, Kurs: 266,10 EUR', currency_attr=False))
        self.assertEqual(d['currency'], 'USD')

    def test_week52_xetra_fallback_is_eur(self):
        from fintech.apis.services.comdirect_finance import _extract_week52
        html = ('<meta itemprop="description" content="SAP, Xetra, Kurs: 1.189,32 EUR">'
                '<th>52W Hoch</th><td>1.219,65</td><th>52W Tief</th><td>127,50</td>')
        d = _extract_week52(html)
        self.assertEqual((d['currency'], d['high'], d['current']), ('EUR', '1219.65', '1189.32'))

    def test_week52_unknown_currency_returns_nothing(self):
        from fintech.apis.services.comdirect_finance import _extract_week52
        html = ('<span itemprop="price" content="287.75"></span>'
                '<th>52W Hoch</th><td>408,61</td><th>52W Tief</th><td>262,73</td>')
        self.assertIsNone(_extract_week52(html))

    def test_week52_stored_in_eur(self):
        from unittest import mock
        from fintech.models import Asset
        from fintech.management.commands.update_week52 import fetch_week52_eur
        Asset.objects.create(isin='US02079K3059', name='Alphabet A', asset_class='STOCK')
        with mock.patch('fintech.apis.services.yahoo_finance.YahooFinanceRequest.isin2week52',
                        side_effect=Exception('no result')), \
             mock.patch('fintech.apis.services.comdirect_finance.ComdirectFinanceRequest._try_url',
                        return_value={'high': '408.61', 'low': '262.73', 'currency': 'USD', 'current': '287.75'}), \
             mock.patch('fintech.apis.services.exchange_rate_proxy.CurrencyProxy.get_rate',
                        return_value=Decimal('1.0855')):
            high, low, provider = fetch_week52_eur('US02079K3059')
        self.assertEqual(provider, 'comdirect')
        self.assertEqual(high, Decimal('376.4256'))

    def test_price_with_thousands_separator(self):
        from bs4 import BeautifulSoup
        from fintech.apis.services.comdirect import ComdirectRequest
        soup = BeautifulSoup('<meta itemprop="description" content="Rheinmetall, Xetra, Kurs: 1.734,50 EUR">',
                             'html.parser')
        req = ComdirectRequest.__new__(ComdirectRequest)
        self.assertEqual(req._extract_price(soup, 'DE0007030009'), ('1.734,50', 'EUR'))


class GermanVenuePriceTests(TestCase):
    """US-Werte: Comdirect zeigt standardmäßig Nasdaq/NYSE in USD (Stand Vortag 22:00),
    der Kurs kommt dann von gettex (EUR, live) — Anlass IREN am 17.12.2026."""

    HOME = ('<meta itemprop="description" content="Typ: Aktie, WKN: A3C7R6, ISIN: AU0000185993, '
            'Börse: Nasdaq, Kurs: 12,29 USD, Stand: vom 16.12.2026 22:00">'
            '<select name="ID_NOTATION"><option value="1">LT Baader Trading</option>'
            '<option value="463210685">Tradegate</option><option value="463829844">gettex</option>'
            '<option value="2">Nasdaq</option></select>')
    GETTEX = ('<meta itemprop="description" content="Typ: Aktie, WKN: A3C7R6, ISIN: AU0000185993, '
              'Börse: gettex, Kurs: 12,398 EUR, Stand: vom 17.12.2026 14:07">')

    def _req(self):
        from fintech.apis.services.comdirect import ComdirectRequest
        req = ComdirectRequest.__new__(ComdirectRequest)
        req.base_url = 'https://www.comdirect.de/inf/aktien/{isin}'
        return req

    def _soup(self, html):
        from bs4 import BeautifulSoup
        return BeautifulSoup(html, 'html.parser')

    def test_foreign_home_venue_loads_gettex(self):
        req = self._req()
        resp = mock.Mock(content=self.GETTEX.encode(), raise_for_status=mock.Mock())
        with mock.patch.object(req, 'fetch_soup', return_value=self._soup(self.HOME)), \
             mock.patch('fintech.apis.services.comdirect.requests.get', return_value=resp) as get:
            self.assertEqual(req.isin2price_venue('AU0000185993'), ('12,398', 'EUR', 'gettex', True))
        self.assertIn('?ID_NOTATION=463829844', get.call_args[0][0])

    def test_eur_home_venue_unchanged_and_fallback_to_home(self):
        req = self._req()
        xetra = self._soup('<meta itemprop="description" content="Typ: Aktie, ISIN: DE0005190003, '
                           'Börse: Xetra, Kurs: 58,24 EUR, Stand: vom 17.12.2026 13:51">')
        with mock.patch.object(req, 'fetch_soup', return_value=xetra), \
             mock.patch('fintech.apis.services.comdirect.requests.get') as get:
            self.assertEqual(req.isin2price_venue('DE0005190003'), ('58,24', 'EUR', 'Xetra', False))
        get.assert_not_called()
        # Kein deutscher Börsenplatz erreichbar → Heimatbörse wie bisher
        with mock.patch.object(req, 'fetch_soup', return_value=self._soup(self.HOME)), \
             mock.patch('fintech.apis.services.comdirect.requests.get', side_effect=Exception('timeout')):
            self.assertEqual(req.isin2price_venue('AU0000185993'), ('12,29', 'USD', 'Nasdaq', False))

    def _pm(self, comdirect, yahoo, tiebreaker=None):
        from fintech.apis.services.provider_manager import ProviderManager
        pm = ProviderManager.__new__(ProviderManager)
        pm._fetch_comdirect_price = mock.Mock(return_value=comdirect)
        pm._fetch_yahoo_price = mock.Mock(return_value=yahoo)
        pm._fetch_tiebreaker_price = mock.Mock(return_value=tiebreaker)
        return pm

    def test_german_venue_price_wins_over_stale_yahoo(self):
        # gettex +8 % vor US-Eröffnung, Yahoo steht auf Vortagsschluss
        pm = self._pm((Decimal('12.40'), True), Decimal('11.48'))
        self.assertEqual(pm.isin2price('AU0000185993', 'STOCK'), Decimal('12.40'))
        pm._fetch_tiebreaker_price.assert_not_called()

    def test_german_venue_far_off_falls_back_to_median(self):
        pm = self._pm((Decimal('20'), True), Decimal('10'), tiebreaker=Decimal('10.2'))
        self.assertEqual(pm.isin2price('AU0000185993', 'STOCK'), Decimal('10.2'))

    def test_home_venue_keeps_median(self):
        pm = self._pm((Decimal('100'), False), Decimal('102'), tiebreaker=Decimal('101.5'))
        self.assertEqual(pm.isin2price('DE0005190003', 'STOCK'), Decimal('101.5'))


class StalePriceWarningTests(TestCase):
    """update_prices warnt, wenn gehaltene Assets tagelang keinen neuen Kurs bekommen."""

    def test_stale_held_assets_and_warning(self):
        from datetime import timedelta
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        from django.utils import timezone
        from fintech.models import Asset, Holdings
        from fintech.services import stale_held_assets

        now = timezone.now()
        old = Asset.objects.create(isin='US02079K3059', name='Alphabet A', current_price=Decimal('334.85'),
                                   current_price_timestamp=now - timedelta(days=194))
        fresh = Asset.objects.create(isin='DE0007164600', name='SAP', current_price=Decimal('100'),
                                     current_price_timestamp=now - timedelta(hours=2))
        unheld = Asset.objects.create(isin='DE0005140008', name='DB', current_price=Decimal('20'),
                                      current_price_timestamp=now - timedelta(days=30))
        for a, q in ((old, '1'), (fresh, '1'), (unheld, '0')):
            Holdings.objects.create(asset=a, quantity=Decimal(q), average_purchase_price=Decimal('1'), category=20)

        self.assertEqual([a.isin for a in stale_held_assets()], ['US02079K3059'])

        out = StringIO()
        with mock.patch('fintech.management.commands.update_prices.Command._get_assets_to_update',
                        new=mock.AsyncMock(return_value=[])):
            call_command('update_prices', '--dry-run', stdout=out)
        self.assertIn('VERALTETE KURSE: 1', out.getvalue())
        self.assertIn('US02079K3059', out.getvalue())


class UpdatePricesOutlierTests(TransactionTestCase):
    """Ein einzelner Fehlkurs darf den korrekten Folgekurs nicht 24h sperren.

    Alphabet A, 08.12.2026: 264,84 € → 210,47 € (Fehlkurs, −20,5 %, unter dem 25-%-Limit
    gespeichert) → 264,84 € wurde als SUSPICIOUS (+25,8 %) verworfen."""

    def _run(self, price):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        with mock.patch('fintech.management.commands.update_prices.Command._fetch_price',
                        return_value=Decimal(price)):
            call_command('update_prices', '--isin', 'US02079K3059', '--percent', '100', stdout=StringIO())

    def _asset(self, *prices):
        from datetime import timedelta
        from django.utils import timezone
        from fintech.models import Asset, Holdings, Price
        asset = Asset.objects.create(isin='US02079K3059', name='Alphabet A', asset_class='STOCK')
        now = timezone.now()
        for i, p in enumerate(prices):
            Price.objects.create(asset=asset, current_price=Decimal(p),
                                 timestamp=now - timedelta(hours=len(prices) - i + 2))
        Holdings.objects.create(asset=asset, quantity=Decimal('1'), average_purchase_price=Decimal('200'))
        return asset

    def test_price_after_outlier_is_accepted(self):
        asset = self._asset('264.8412', '210.4717')
        self._run('264.8412')
        asset.refresh_from_db()
        self.assertEqual(asset.current_price, Decimal('264.8412'))

    def test_real_jump_still_needs_confirmation(self):
        asset = self._asset('264.8412', '264.8412')
        self._run('180')
        asset.refresh_from_db()
        self.assertEqual(asset.current_price, Decimal('264.8412'))
        self.assertEqual(asset.suspicious_price, Decimal('180'))


class PortfolioImportTests(TestCase):
    """/fintech/import darf kein Kurs-Update starten (dauert 8-14 Min., die Seite hing dadurch)."""

    CSV = (
        'date;time;status;reference;description;assetType;type;isin;shares;price;amount;fee;tax;currency\n'
        '2026-12-16;11:08:23;Executed;1;Mensch und Maschine;Security;Sell;DE0006580806;40;36,35;1.454,00;0,00;0,00;EUR\n'
    )

    def setUp(self):
        from unittest import mock
        from fintech.models import Asset, Holdings
        asset = Asset.objects.create(isin='DE0006580806', name='Mensch und Maschine')
        self.holding = Holdings.objects.create(asset=asset, quantity=Decimal('70'),
                                               average_purchase_price=Decimal('43.91'))
        self.client.force_login(User.objects.create_superuser('littlecapa', password='pw'))
        patcher = mock.patch('fintech.views.call_command')
        self.call_command = patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, **extra):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.post('/fintech/import', {
            'csv_file': SimpleUploadedFile('verkauf.csv', self.CSV.encode()), **extra}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.holding.refresh_from_db()
        return r

    def test_page_loads_without_price_update(self):
        self.assertEqual(self.client.get('/fintech/import').status_code, 200)
        self.call_command.assert_not_called()

    def test_dry_run_changes_nothing(self):
        self.assertContains(self._post(dry_run='on'), 'Dry-Run — keine Daten wurden gespeichert')
        self.assertEqual(self.holding.quantity, Decimal('70'))
        self.call_command.assert_not_called()

    def test_sell_reduces_quantity_and_keeps_average_price(self):
        self._post()
        self.assertEqual(self.holding.quantity, Decimal('30'))
        self.assertEqual(self.holding.average_purchase_price, Decimal('43.91'))
        self.call_command.assert_not_called()

    def test_file_encodings(self):
        """Latin-1 (z. B. aus Excel) und UTF-8 mit BOM werden genauso gelesen wie UTF-8."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from fintech.models import Asset
        for nr, encoding in enumerate(('utf-8', 'utf-8-sig', 'latin-1')):
            with self.subTest(encoding=encoding):
                isin = f'DE000000000{nr}'
                # isin als erste Spalte: ein nicht entferntes BOM würde den Spaltennamen verfälschen
                data = ('isin;status;description;assetType;type;shares;price;currency\n'
                        f'{isin};Executed;Münchener Rück;Security;Buy;2;500,00;EUR\n')
                r = self.client.post('/fintech/import', {
                    'csv_file': SimpleUploadedFile('kauf.csv', data.encode(encoding))}, follow=True)
                self.assertEqual(r.context['result']['imported'], 1)
                self.assertEqual(Asset.objects.get(isin=isin).name, 'Münchener Rück')
