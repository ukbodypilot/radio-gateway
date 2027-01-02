"""One reverse proxy for the apps the web UI serves under a path prefix.

/prometheus/, /grafana/, /family/, /tesla/, /ring/, /pat/ and /adsb/ each
used to carry their own copy of this code, and the copies had drifted:

- Most of them let urllib follow redirects on the server side, so the
  browser never saw the 3xx. A page reached through a redirect then sat at
  the wrong URL, its relative links resolved against it, and a Set-Cookie
  on the redirect was lost. Family Locator's /v/<token> -> /v/<token>/
  redirect, which exists only to add the slash, was one such case.
- /pat and /adsb forwarded the browser's Accept-Encoding but not the
  upstream's Content-Encoding, so a compressed reply reached the browser
  as binary garbage. /pat also turned every reply into a 200.

Here no redirect is followed: the 3xx goes to the browser, and a Location
that is an absolute path on the app is moved under the prefix. The proxy
asks for an uncompressed body, and if the app compresses anyway its
Content-Encoding header is passed on with the bytes.
"""

import urllib.error
import urllib.request

from log_util import log_exc

# Hop-by-hop headers, plus Content-Length, which is set from the body sent.
_DROP_RESPONSE = frozenset({'connection', 'keep-alive', 'transfer-encoding', 'content-length',
                            'proxy-authenticate', 'proxy-connection', 'te', 'trailer', 'upgrade'})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None   # urllib then raises HTTPError with the 3xx, which is relayed


_OPENER = urllib.request.build_opener(_NoRedirect)


def _send(handler, status, headers, body):
    handler._proxied = True      # the app's own headers, not the gateway's CSP
    handler.send_response(status)
    for k, v in headers:
        if k.lower() not in _DROP_RESPONSE:
            handler.send_header(k, v)
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    if body and handler.command != 'HEAD':
        handler.wfile.write(body)


def _fix_location(value, prefix):
    """'/x' on the app is '<prefix>/x' to the browser. Relative and absolute URLs stay."""
    if not prefix or not value.startswith('/') or value.startswith('//'):
        return value
    if value == prefix or value.startswith(prefix + '/') or value.startswith(prefix + '?'):
        return value
    return prefix + value


def reverse_proxy(handler, port, path, *, prefix='', forward=('Accept', 'Accept-Language'),
                  extra_headers=None, timeout=15, allow_body=True, rewrite_body=None,
                  down_page=b'Not running'):
    """Relay the current request to http://127.0.0.1:<port><path> and send back the reply.

    prefix:        where the app is mounted, for Location rewriting ('' = none).
    forward:       request headers copied to the app.
    extra_headers: headers added for the app, e.g. X-Forwarded-For.
    allow_body:    read and forward a request body (POST); False sends a bare GET.
    rewrite_body:  fn(body, content_type) -> body, applied to uncompressed 2xx replies.
    down_page:     HTML sent with a 503 when the app can't be reached.
    """
    try:
        body_in = None
        method = 'GET'
        if allow_body:
            method = handler.command or 'GET'
            n = int(handler.headers.get('Content-Length') or 0)
            body_in = handler.rfile.read(n) if n > 0 else None
        req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=body_in, method=method)
        for h in forward:
            v = handler.headers.get(h)
            if v:
                req.add_header(h, v)
        for h, v in (extra_headers or {}).items():
            if v:
                req.add_header(h, v)
        req.add_header('Accept-Encoding', 'identity')
        try:
            resp = _OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            resp = e      # 3xx/4xx/5xx: relay it as the app sent it
        with resp:
            status = getattr(resp, 'status', None) or resp.getcode()
            headers = list(resp.headers.items()) if resp.headers else []
            body = resp.read() if resp.fp is not None else b''
        headers = [(k, _fix_location(v, prefix) if k.lower() == 'location' else v)
                   for k, v in headers]
        if rewrite_body and 200 <= status < 300 and not any(
                k.lower() == 'content-encoding' and v.strip().lower() not in ('', 'identity')
                for k, v in headers):
            ctype = next((v for k, v in headers if k.lower() == 'content-type'), '')
            body = rewrite_body(body, ctype)
        _send(handler, status, headers, body)
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:
        if not isinstance(e, (urllib.error.URLError, OSError, TimeoutError, ValueError)):
            log_exc()
        try:
            _send(handler, 503, [('Content-Type', 'text/html; charset=utf-8'),
                                 ('Cache-Control', 'no-store')], down_page)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log_exc()
