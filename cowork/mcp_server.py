"""MCP-Server für Claude Cowork: POST /cowork/mcp

Dieselben Meldungen wie die REST-API (views.py), aber als MCP-Tools, damit Cowork sie über einen Connector
aufrufen kann und der Key nicht im Prompt steht. Auth nur per COWORK_API_KEY.
"""

from core.mcp_server import WriteMcpView

from .models import ConnectorCheck, WorkLog
from .services import MAX_ENTRIES, ReportError, report_checks, report_work

_INFO = {'type': 'string', 'description': 'German, short: what was tested / done, or the error message. No secrets.'}
_TIME = {'type': 'string', 'format': 'date-time', 'description': 'Optional ISO time, default: now'}


def _tool(report, key):
    def run(args):
        try:
            return 200, report(args[key])
        except ReportError as exc:
            return 400, {'error': str(exc)}
    return run


TOOLS = {
    'log_connector_checks': {
        'title': 'Log connector checks',
        'description': 'Report the results of the connector check, all connectors in one call (also the successful '
                       'ones). Failed checks are sent to the owner via Telegram by the server.',
        'inputSchema': {
            'type': 'object',
            'properties': {'checks': {'type': 'array', 'minItems': 1, 'maxItems': MAX_ENTRIES, 'items': {
                'type': 'object',
                'properties': {
                    'connector': {'type': 'string', 'maxLength': 100, 'description': 'Connector name, always '
                                                                                     'spelled the same'},
                    'status': {'type': 'string', 'enum': ConnectorCheck.Status.values},
                    'info': _INFO,
                    'checked_at': _TIME,
                },
                'required': ['connector', 'status'],
            }}},
            'required': ['checks'],
        },
        'run': _tool(report_checks, 'checks'),
    },
    'log_work': {
        'title': 'Log daily work',
        'description': 'Add entries to the daily work log: one entry per finished piece of work.',
        'inputSchema': {
            'type': 'object',
            'properties': {'entries': {'type': 'array', 'minItems': 1, 'maxItems': MAX_ENTRIES, 'items': {
                'type': 'object',
                'properties': {
                    'title': {'type': 'string', 'maxLength': 200, 'description': 'German: what was done'},
                    'status': {'type': 'string', 'enum': WorkLog.Status.values},
                    'info': _INFO,
                    'logged_at': _TIME,
                },
                'required': ['title', 'status'],
            }}},
            'required': ['entries'],
        },
        'run': _tool(report_work, 'entries'),
    },
}


class CoworkMcpView(WriteMcpView):
    API_KEY_SETTING = 'COWORK_API_KEY'
    TOOLS = TOOLS
    SERVER_INFO = {'name': 'lc-app-cowork', 'title': 'LC Cowork (log)', 'version': '1.0.0'}
    INSTRUCTIONS = (
        "Write-only log for the owner's Claude Cowork: report connector checks with log_connector_checks and the "
        'daily work with log_work. Nothing can be read, changed or deleted here.'
    )
