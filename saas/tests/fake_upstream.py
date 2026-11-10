"""A stand-in for the model provider: a local HTTP server that answers POST /v1/responses as configured and records what it got.

No real provider call is made anywhere in the tests; this server is how the gateway's provider adapter is exercised."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FULL_REPLY = {
    'id': 'resp_fake_1', 'object': 'response', 'created_at': 1, 'status': 'completed', 'model': 'gpt-6-luna', 'error': None,
    'incomplete_details': None, 'instructions': None, 'metadata': {}, 'parallel_tool_calls': False, 'temperature': 1.0,
    'tool_choice': 'auto', 'tools': [], 'top_p': 1.0, 'store': False,
    'output': [{'type': 'message', 'id': 'msg_1', 'role': 'assistant', 'status': 'completed',
                'content': [{'type': 'output_text', 'text': 'ready', 'annotations': []}]}],
    'usage': {'input_tokens': 120, 'input_tokens_details': {'cached_tokens': 0}, 'output_tokens': 15,
              'output_tokens_details': {'reasoning_tokens': 0}, 'total_tokens': 135},
}


class FakeUpstream:
    def __init__(self):
        self.requests = []  # (path, headers, parsed body)
        self.status, self.body, self.raw = 200, dict(FULL_REPLY), None
        self.extra_headers = {}
        self.delay = 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length) or b'null')
                outer.requests.append((self.path, dict(self.headers), body))
                if outer.delay:
                    threading.Event().wait(outer.delay)
                data = outer.raw if outer.raw is not None else json.dumps(outer.body).encode()
                self.send_response(outer.status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                for name, value in outer.extra_headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *args: None  # a client that gave up (timeout tests) is not an error here
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f'http://127.0.0.1:{self.server.server_address[1]}/v1'

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
