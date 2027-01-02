"""Send a file from web_pages/ with revalidation and gzip.

Pages are served `no-cache` so an update shows at once, but without a
validator the browser re-downloaded common.css, rig.css and the 43 KB
common.js on every iframe navigation, over Tailscale on a phone. Now each
response carries an ETag (file size + mtime): the browser asks again and
gets a 304 with no body unless the file changed. Text over 1 KB is gzipped
when the browser accepts it.
"""
import gzip
import os

_TEXT_TYPES = ('text/', 'application/javascript', 'application/json',
               'application/manifest+json', 'image/svg+xml')


def send_file(handler, path, content_type):
    """Reply with *path*. Raises OSError if it can't be read (caller replies)."""
    st = os.stat(path)
    etag = f'"{st.st_size:x}-{st.st_mtime_ns:x}"'
    inm = handler.headers.get('If-None-Match', '')
    if etag in [t.strip() for t in inm.split(',')] or inm.strip() == '*':
        handler.send_response(304)
        handler.send_header('ETag', etag)
        handler.send_header('Cache-Control', 'no-cache')
        handler.end_headers()
        return
    with open(path, 'rb') as f:
        body = f.read()
    gz = (len(body) > 1024 and content_type.startswith(_TEXT_TYPES)
          and 'gzip' in handler.headers.get('Accept-Encoding', ''))
    if gz:
        body = gzip.compress(body, compresslevel=6)
    handler.send_response(200)
    handler.send_header('Content-Type', content_type)
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('Cache-Control', 'no-cache')
    handler.send_header('ETag', etag)
    if gz:
        handler.send_header('Content-Encoding', 'gzip')
    handler.send_header('Vary', 'Accept-Encoding')
    handler.end_headers()
    handler.wfile.write(body)
