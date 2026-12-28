"""Host allowlist: the guard against DNS rebinding.

A page on any website can make its own hostname resolve to the gateway's LAN
address (DNS rebinding). The browser then treats the gateway as that site, so
the Origin check in web/handler.py passes (Origin and Host are both the
attacker's name) and, with WEB_LAN_NO_LOGIN on, the page can POST /key or
/reboothost. The one thing the attacker can't choose is a Host the gateway
recognises, so requests naming an unknown host get 421 Misdirected Request.

Recognised without any setting:
  * an IP address (typed by hand; a rebinding page always uses a name)
  * localhost and *.localhost
  * this machine's own name, alone or under a home-network suffix
    (optiplex, optiplex.local, optiplex.lan ...)
  * any *.ts.net name and any name without a dot (gateway). A machine's
    Tailscale name often isn't its hostname, and an attacker can't point
    either kind at a LAN address: Tailscale answers for ts.net, and a website
    always has a dot in its name.
  * the current Cloudflare tunnel hostname (short links redirect to it)
WEB_ALLOWED_HOSTS adds more, comma separated: exact names, ".example.com" for a
domain and everything under it, or "*" to switch the check off.
"""

import ipaddress
import socket

# Names under these suffixes count as this machine when their first label is
# its hostname. A public name can't sit under any of them.
_HOME_SUFFIXES = ('.local', '.lan', '.home', '.home.arpa', '.localdomain',
                  '.internal')

_own_names = None


def split_host(value):
    """'Host' header value -> lower-case host without port or brackets."""
    h = (value or '').strip().lower()
    if not h:
        return ''
    if h.startswith('['):                 # [::1]:8080
        end = h.find(']')
        return h[1:end] if end > 0 else h
    if h.count(':') == 1:                 # name:port, 1.2.3.4:port
        h = h.split(':', 1)[0]
    return h.rstrip('.')


def _is_ip(host):
    try:
        ipaddress.ip_address(host.split('%', 1)[0])
        return True
    except ValueError:
        return False


def own_names():
    """This machine's names, lower case: short hostname and FQDN."""
    global _own_names
    if _own_names is None:
        names = set()
        try:
            hn = socket.gethostname()
            if hn:
                names.add(hn.lower())
                names.add(hn.lower().split('.', 1)[0])
        except OSError:
            pass
        try:
            fq = socket.getfqdn()
            if fq and fq not in ('localhost', 'localhost.localdomain'):
                names.add(fq.lower())
        except OSError:
            pass
        _own_names = frozenset(n for n in names if n)
    return _own_names


def parse_allowed(value):
    """WEB_ALLOWED_HOSTS -> tuple of lower-case entries (ports dropped)."""
    out = []
    for part in str(value or '').replace(';', ',').split(','):
        p = part.strip().lower()
        if not p:
            continue
        if p == '*' or p.startswith('.'):
            out.append(p)
        else:
            out.append(split_host(p))
    return tuple(out)


def is_allowed(host_header, allowed=(), tunnel_hosts=(), names=None):
    """True when the Host header names this gateway."""
    host = split_host(host_header)
    if not host:
        return True            # no Host: not a browser (HTTP/1.0 tools)
    if '*' in allowed:
        return True
    if _is_ip(host):
        return True
    if '.' not in host or host.endswith(('.localhost', '.ts.net')):
        return True
    for t in tunnel_hosts:
        if t and host == split_host(t):
            return True
    for a in allowed:
        if a.startswith('.'):
            if host == a[1:] or host.endswith(a):
                return True
        elif host == a:
            return True
    names = own_names() if names is None else names
    if host in names:
        return True
    first, _, rest = host.partition('.')
    if rest and first in names and ('.' + rest).endswith(_HOME_SUFFIXES):
        return True
    return False
