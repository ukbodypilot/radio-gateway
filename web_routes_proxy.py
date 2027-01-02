"""GET handlers that proxy or redirect to the other services on the box:
Prometheus, Grafana, family-locator, tesla-tools, ring-timeline, Pat, ADS-B."""



def _down_page(title, hint):
    return (f'<html><body style="background:#1a1a1a;color:#888;font-family:sans-serif;'
            f'text-align:center;padding-top:80px"><h3>{title}</h3><p>{hint}</p></body></html>').encode()


def handle_prometheus_proxy(handler, parent):
    """GET/POST /prometheus/* — reverse proxy to local Prometheus on :9090.

    Prometheus runs with --web.route-prefix=/prometheus, so the path goes through
    unchanged. Prometheus 3.x redirects /prometheus/ to /query (no prefix); the
    proxy moves that Location back under /prometheus.
    """
    from web.proxy import reverse_proxy
    reverse_proxy(handler, 9090, handler.path, prefix='/prometheus',
                  forward=('Accept', 'Accept-Language', 'Content-Type', 'Cookie'),
                  down_page=_down_page('Prometheus not running', 'systemctl status prometheus'))


def handle_grafana_proxy(handler, parent):
    """GET/POST /grafana/* — reverse proxy to local Grafana on :3000.

    Grafana is configured with `serve_from_sub_path = true` and
    `root_url = .../grafana/`, so it natively expects the /grafana prefix.
    This lets the embedded dashboard work over the Cloudflare tunnel and any
    other route that only exposes the gateway port.
    """
    from web.proxy import reverse_proxy
    reverse_proxy(handler, 3000, handler.path, prefix='/grafana',
                  forward=('Accept', 'Accept-Language', 'Content-Type', 'Cookie', 'Authorization'),
                  down_page=_down_page('Grafana not running', 'systemctl status grafana'))


FAMILY_LOCATOR_PORT = 8790


def handle_family_redirect(handler, parent):
    """GET /family -> /family/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/family/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()

def handle_family_proxy(handler, parent):
    """GET/POST /family/* — reverse proxy to the Family Locator app (~/Downloads/family-locator, :8790).

    Lets the app work from a phone over the Cloudflare tunnel. The gateway's own login applies first
    (_check_access runs before dispatch); the app then asks for its own password. The prefix is
    stripped, the real client address is passed in X-Forwarded-For (the app throttles failed logins
    per client), and Set-Cookie headers are passed back. The app tunnels PUT/PATCH/DELETE as POST with
    X-HTTP-Method-Override because this server only implements GET and POST.
    """
    from web.proxy import reverse_proxy
    client = (handler.headers.get('Cf-Connecting-Ip')
              or (handler.client_address[0] if handler.client_address else ''))
    # "Locate now" waits up to ~40 s for a device to answer.
    reverse_proxy(handler, FAMILY_LOCATOR_PORT, handler.path[len('/family'):], prefix='/family',
                  forward=('Accept', 'Accept-Language', 'Content-Type', 'Cookie', 'User-Agent',
                           'X-HTTP-Method-Override'),
                  extra_headers={'X-Forwarded-For': client}, timeout=90,
                  down_page=_down_page('Family Locator is not running',
                                       'systemctl --user status family-locator'))


TESLA_PORT = 9877


def handle_tesla_redirect(handler, parent):
    """GET /tesla -> /tesla/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/tesla/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def tesla_client_address(handler):
    """The address the Tesla app judges LAN-vs-outside by (outside needs the app's own password).

    Over the Cloudflare tunnel the TCP peer is the local cloudflared, so the visitor is
    Cf-Connecting-Ip; a tunnel request without it is reported as 'unknown' (never local).
    """
    if handler.headers.get('Cf-Connecting-Ip') or handler.headers.get('Cf-Ray'):
        return handler.headers.get('Cf-Connecting-Ip') or 'unknown'
    return handler.client_address[0] if handler.client_address else 'unknown'

def handle_tesla_proxy(handler, parent):
    """GET/POST /tesla/* — reverse proxy to the Tesla page (~/tesla-tools, tesla-poller user service, :9877).

    The gateway login applies first. The Tesla app then lets LAN/Tailscale clients straight in and
    asks everyone else for its own password, judged from X-Forwarded-For (tesla_client_address).
    """
    from web.proxy import reverse_proxy
    reverse_proxy(handler, TESLA_PORT, handler.path[len('/tesla'):], prefix='/tesla',
                  forward=('Accept', 'Accept-Language', 'Content-Type', 'Cookie', 'User-Agent',
                           'X-Requested-With'),
                  extra_headers={'X-Forwarded-For': tesla_client_address(handler)}, timeout=40,
                  down_page=_down_page('The Tesla page is not running',
                                       'systemctl --user status tesla-poller'))


RING_PORT = 9878


def handle_ring_redirect(handler, parent):
    """GET /ring -> /ring/ so the app's relative asset and API URLs resolve under the prefix."""
    handler.send_response(301)
    handler.send_header('Location', '/ring/')
    handler.send_header('Content-Length', '0')
    handler.end_headers()

def handle_ring_proxy(handler, parent):
    """GET /ring/* — reverse proxy to the Ring timeline (~/ring-timeline, ring-timeline user service, :9878).

    Read-only page; the gateway login is its only login. Only page/JSON traffic passes through here:
    the clips themselves are signed URLs on Ring's CDN that the browser fetches directly.
    """
    from web.proxy import reverse_proxy
    # A 24 h window pages through Ring's history (up to ~2 min worst case in the app).
    reverse_proxy(handler, RING_PORT, handler.path[len('/ring'):], prefix='/ring',
                  forward=('Accept', 'Accept-Language', 'User-Agent'), timeout=130, allow_body=False,
                  down_page=_down_page('The Ring timeline is not running',
                                       'systemctl --user status ring-timeline'))


def _pat_base_href(body, ctype):
    """Inject <base href="/pat/"> so relative asset paths resolve through the proxy."""
    if 'text/html' in ctype and b'<head>' in body:
        return body.replace(b'<head>', b'<head><base href="/pat/">', 1)
    return body


def handle_pat_proxy(handler, parent):
    """GET/POST /pat or /pat/* — reverse proxy to Pat Winlink web UI."""
    from web.proxy import reverse_proxy
    port = 8082
    if parent.gateway and parent.gateway.packet_plugin:
        port = getattr(parent.gateway.packet_plugin, '_pat_port', 8082)
    # Strip /pat prefix — /pat → /ui, /pat/ui → /ui, /pat/dist/x → /dist/x; keep the query.
    path, _, qs = handler.path[4:].partition('?')
    if path in ('', '/'):
        path = '/ui'
    reverse_proxy(handler, port, path + ('?' + qs if qs else ''), prefix='/pat',
                  forward=('Accept', 'Accept-Language', 'Content-Type'), timeout=10,
                  rewrite_body=_pat_base_href,
                  down_page=_down_page('Pat not running', 'Switch to Winlink mode to start Pat.'))


def handle_adsb_proxy(handler, parent):
    """GET /adsb or /adsb/* — reverse proxy to the dump1090-fa web interface."""
    from web.proxy import reverse_proxy
    port = int(parent.config.ADSB_PORT) if parent.config else 30080
    reverse_proxy(handler, port, handler.path[5:] or '/', prefix='/adsb',
                  forward=('Accept', 'Accept-Language', 'If-Modified-Since', 'If-None-Match'),
                  timeout=10, allow_body=False,
                  down_page=_down_page('ADS-B unavailable',
                                       f'dump1090-fa is not running on port {port}. '
                                       'Start it with: sudo systemctl start dump1090-fa'))
