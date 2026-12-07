"""Turn-scoped MCP access to the player's existing story tools."""
import base64
from contextlib import contextmanager
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from secrets import token_urlsafe
import threading

from story_tools import SourceImage, story_tool_definitions


@contextmanager
def serve_story_mcp(tools):
    path = '/mcp/' + token_urlsafe(32)
    tool_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_error(405)

        def do_POST(self):
            host = f'127.0.0.1:{self.server.server_port}'
            if (not compare_digest(self.path.encode(), path.encode()) or self.headers.get('Host') != host
                    or self.headers.get('Origin') not in (None, f'http://{host}')):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2 * 1024 * 1024:
                    raise ValueError()
                request = json.loads(self.rfile.read(length))
                if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                    raise ValueError()
            except (ValueError, OSError):
                self.send_error(400)
                return
            if 'id' not in request:
                self.send_response(202)
                self.end_headers()
                return
            response = {'jsonrpc': '2.0', 'id': request['id']}
            method = request.get('method')
            params = request.get('params') or {}
            if method == 'initialize':
                response['result'] = {
                    'protocolVersion': params.get('protocolVersion', '2025-03-26'),
                    'capabilities': {'tools': {}},
                    'serverInfo': {'name': 'ai_story', 'version': '1'},
                }
            elif method == 'tools/list':
                response['result'] = {'tools': story_tool_definitions(tools.runner.provider['kind'])}
            elif method == 'tools/call':
                try:
                    with tool_lock:
                        result = tools.execute(params['name'], params.get('arguments', {}))
                    if isinstance(result, SourceImage):
                        block = {'type': 'image', 'mimeType': result.mime,
                                 'data': base64.b64encode(result.data).decode('ascii')}
                    else:
                        content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
                        block = {'type': 'text', 'text': content}
                    response['result'] = {'content': [block]}
                except Exception as exc:
                    response['result'] = {
                        'isError': True,
                        'content': [{'type': 'text', 'text': str(exc)[:500] or '故事工具已停止。'}],
                    }
            elif method == 'ping':
                response['result'] = {}
            else:
                response['error'] = {'code': -32601, 'message': 'Method not found'}
            payload = json.dumps(response, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except OSError:
                pass  # The CLI may have been stopped while the tool was running.

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.daemon_threads = False
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}{path}'
        finally:
            server.shutdown()
