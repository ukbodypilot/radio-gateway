"""Replies from the web handlers."""
import json


def send_json(handler, obj, code=200, cache=None):
    """Send obj as a JSON reply. cache sets Cache-Control (e.g. 'no-cache');
    None sends none. A client that went away mid-reply is ignored."""
    body = json.dumps(obj).encode('utf-8')
    try:
        handler.send_response(code)
        handler.send_header('Content-Type', 'application/json')
        if cache:
            handler.send_header('Cache-Control', cache)
        handler.end_headers()
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass
