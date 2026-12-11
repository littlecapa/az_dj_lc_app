import datetime
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import ConnectorCheck, WorkLog

SEND = 'cowork.services.send_telegram_message'


@override_settings(COWORK_API_KEY='cowork-key', MCP_WRITE_API_KEY='write-key', MCP_READONLY_API_KEY='read-key')
class CoworkTestCase(TestCase):
    def post(self, url, body, token='cowork-key'):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'} if token else {}
        return self.client.post(url, data=body if isinstance(body, str) else json.dumps(body),
                                content_type='application/json', **headers)


class ApiTests(CoworkTestCase):
    def test_auth(self):
        body = {'connector': 'Gmail', 'status': 'ok'}
        self.client.force_login(User.objects.create_superuser('chef', password='x'))  # Session reicht nicht
        for url in ('/cowork/api/checks', '/cowork/api/worklog', '/cowork/mcp'):
            for token in (None, '', 'falsch', 'write-key', 'read-key'):
                self.assertEqual(self.post(url, body, token).status_code, 401, (url, token))
            with override_settings(COWORK_API_KEY=None):
                self.assertEqual(self.post(url, body, 'None').status_code, 401)
        self.assertEqual(self.client.get('/cowork/api/checks', HTTP_AUTHORIZATION='Bearer cowork-key').status_code, 405)
        # Der Cowork-Key öffnet keine anderen Bereiche
        for url in ('/leisure/mcp', '/leisure/mcp/write', '/fintech/mcp'):
            self.assertEqual(self.post(url, {}).status_code, 401, url)
        self.assertFalse(ConnectorCheck.objects.exists())

    def test_success_without_telegram(self):
        with patch(SEND) as send:
            r = self.post('/cowork/api/checks', {'connector': ' Gmail ', 'status': 'ok', 'info': 'Suche klappt'})
        self.assertEqual((r.status_code, r.json()), (201, {'saved': 1, 'failed': [], 'alert_sent': False}))
        send.assert_not_called()
        self.assertEqual(ConnectorCheck.objects.get().connector, 'Gmail')

    def test_failures_send_one_telegram_message(self):
        with patch(SEND, return_value=True) as send:
            r = self.post('/cowork/api/checks', {'checks': [
                {'connector': 'Gmail', 'status': 'ok'},
                {'connector': 'Slack', 'status': 'error', 'info': 'Anmeldung abgelaufen'},
                {'connector': 'Drive', 'status': 'error'}]})
        self.assertEqual(r.json(), {'saved': 3, 'failed': ['Slack', 'Drive'], 'alert_sent': True})
        send.assert_called_once()
        text = send.call_args[0][0]
        self.assertIn('Slack', text)
        self.assertIn('Anmeldung abgelaufen', text)
        self.assertNotIn('Gmail', text)
        self.assertEqual(ConnectorCheck.objects.filter(alert_sent=True).count(), 2)

    def test_log_is_kept_when_telegram_fails(self):
        with patch(SEND, return_value=False):
            r = self.post('/cowork/api/checks', {'connector': 'Slack', 'status': 'error'})
        self.assertEqual((r.status_code, r.json()['alert_sent']), (201, False))
        self.assertFalse(ConnectorCheck.objects.get().alert_sent)

    def test_long_message_fits_telegram(self):
        checks = [{'connector': f'C{i}', 'status': 'error', 'info': 'x' * 3000} for i in range(50)]
        with patch(SEND, return_value=True) as send:
            self.post('/cowork/api/checks', {'checks': checks})
        self.assertLessEqual(len(send.call_args[0][0]), 4096)

    def test_invalid_is_rejected_completely(self):
        good = {'connector': 'Gmail', 'status': 'ok'}
        bad = ['{kaputt', [good], {}, {'checks': []}, {'checks': 'x'}, {'checks': [good, 'x']}, {'checks': [good] * 51},
               {'checks': [good, {'connector': 'Slack', 'status': 'kaputt'}]}, {'connector': 5, 'status': 'ok'},
               {'connector': 'x' * 101, 'status': 'ok'}, {**good, 'info': 7}, {**good, 'status': ['ok']},
               {**good, 'checked_at': 'gestern'}, {**good, 'checked_at': '2026-13-45T10:00'},
               {**good, 'checked_at': '0001-01-01T00:00:00'}]
        with patch(SEND) as send:
            for body in bad:
                r = self.post('/cowork/api/checks', body)
                self.assertEqual(r.status_code, 400, body)
                self.assertIn('error', r.json())
        send.assert_not_called()
        self.assertFalse(ConnectorCheck.objects.exists())

    def test_times(self):
        base = {'connector': 'Gmail', 'status': 'ok'}
        self.post('/cowork/api/checks', {**base, 'checked_at': '2026-07-01T07:00:00'})  # Ortszeit Berlin
        self.assertEqual(ConnectorCheck.objects.get().checked_at.isoformat(), '2026-07-01T05:00:00+00:00')
        self.post('/cowork/api/checks', {**base, 'checked_at': '2999-01-01T07:00:00Z'})  # Zukunft → jetzt
        self.assertLessEqual(ConnectorCheck.objects.first().checked_at, timezone.now())

    def test_worklog(self):
        with patch(SEND) as send:
            self.assertEqual(self.post('/cowork/api/worklog', {'title': 'Posteingang', 'status': 'ok'}).status_code, 201)
            r = self.post('/cowork/api/worklog', {'entries': [{'title': 'Bericht', 'status': 'partial', 'info': 'ohne DAX'},
                                                              {'title': 'Export', 'status': 'error'}]})
            self.assertEqual(self.post('/cowork/api/worklog', {'title': 'Ohne Status'}).status_code, 400)
        self.assertEqual(r.json(), {'saved': 2})
        self.assertEqual(WorkLog.objects.count(), 3)
        send.assert_not_called()


class McpTests(CoworkTestCase):
    def rpc(self, method, params=None):
        r = self.post('/cowork/mcp', {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}})
        return r.json()['result']

    def test_tools(self):
        self.assertEqual(self.rpc('initialize')['serverInfo']['name'], 'lc-app-cowork')
        tools = self.rpc('tools/list')['tools']
        self.assertEqual([t['name'] for t in tools], ['log_connector_checks', 'log_work'])
        self.assertFalse(any(t['annotations']['readOnlyHint'] for t in tools))

    def test_calls(self):
        with patch(SEND, return_value=True) as send:
            result = self.rpc('tools/call', {'name': 'log_connector_checks', 'arguments': {
                'checks': [{'connector': 'Slack', 'status': 'error', 'info': 'Timeout'}]}})
        self.assertFalse(result['isError'])
        self.assertTrue(result['structuredContent']['alert_sent'])
        send.assert_called_once()
        self.rpc('tools/call', {'name': 'log_work', 'arguments': {'entries': [{'title': 'Mails', 'status': 'ok'}]}})
        self.assertEqual(WorkLog.objects.get().title, 'Mails')
        self.assertTrue(self.rpc('tools/call', {'name': 'log_work', 'arguments': {'entries': [{'title': 'x'}]}})['isError'])


class PageTests(CoworkTestCase):
    def test_only_superuser(self):
        self.assertEqual(self.client.get('/cowork/').status_code, 302)
        self.client.force_login(User.objects.create_user('staff', password='x', is_staff=True))
        self.assertEqual(self.client.get('/cowork/').status_code, 302)
        self.assertNotContains(self.client.get('/menue/'), 'href="/cowork/"')

    def test_page_and_admin(self):
        self.client.force_login(User.objects.create_superuser('chef', password='x'))
        self.assertContains(self.client.get('/cowork/'), 'Noch keine Prüfungen')
        old = timezone.now() - datetime.timedelta(days=1)
        ConnectorCheck.objects.create(connector='Slack', status='error', info='alt', checked_at=old)
        ConnectorCheck.objects.create(connector='Slack', status='ok', info='<b>neu</b>')
        WorkLog.objects.create(title='Mails sortiert', status='ok')
        r = self.client.get('/cowork/')
        self.assertEqual([(c.connector, c.status) for c in r.context['latest']], [('Slack', 'ok')])
        self.assertContains(r, '&lt;b&gt;neu&lt;/b&gt;')
        self.assertContains(r, 'Mails sortiert')
        self.assertContains(self.client.get('/menue/'), 'href="/cowork/"')
        for model in ('connectorcheck', 'worklog'):
            self.assertEqual(self.client.get(f'/admin/cowork/{model}/').status_code, 200)
            self.assertEqual(self.client.get(f'/admin/cowork/{model}/add/').status_code, 403)
