"""HTTP-only redirect handling shared by the cover and plugin fetchers.

Destination-IP discipline (#535): a scheme check alone let a remote
product page's redirect, or an og:image it names, turn into a request at
loopback, link-local, or a metadata-style multicast address. Every
redirect target now resolves through ``getaddrinfo`` and internal
address classes refuse, unless the chain itself STARTED at an internal
host the caller explicitly chose (an explicit local ``--url``, the test
fixtures): then the chain may stay local, and nothing else changes.
"""

import functools
import http.client
import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit


def internal_host_reason(host: str | None) -> str | None:
    """Why a fetch must not talk to this host, or None (#535).

    Resolves every address family and refuses loopback, link-local,
    unspecified, and multicast targets. Public and RFC1918 hosts pass.
    A host that resolves to nothing is not refused here: the fetch
    fails on its own, with urllib's own error."""
    if not host:
        return None
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror, UnicodeError:
        return None
    for _family, _type, _proto, _canon, sockaddr in infos:
        addr = ipaddress.ip_address(sockaddr[0])
        if (
            addr.is_loopback
            or addr.is_link_local
            or addr.is_unspecified
            or addr.is_multicast
        ):
            return f"{host} resolves to an internal address ({sockaddr[0]})"
    return None


def internal_literal(host: str | None) -> bool:
    """True when the URL's own spelling names an internal host without
    resolving (#535): ``localhost`` or an internal IP literal. The
    origin decision is judged from what the caller WROTE -- never from
    DNS -- so an explicit local ``--url`` or test fixture keeps its
    internal chain, and a remotely-named origin is conservative."""
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
    )


class _WebRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, internal_origin: bool = False):
        # internal_origin: the chain started at an internal host the
        # caller explicitly chose. Only such a chain may stay internal;
        # a public origin can never redirect into one (#535).
        self._internal_origin = internal_origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urljoin(req.full_url, newurl)
        scheme = urlsplit(newurl).scheme
        if scheme not in ("http", "https"):
            raise urllib.error.URLError(
                f"only http/https redirects are allowed (got {scheme or 'no'} scheme)"
            )
        if not self._internal_origin:
            reason = internal_host_reason(urlsplit(newurl).hostname)
            if reason:
                raise urllib.error.URLError(f"redirect refused: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _resolve_addresses(host, port, *, allow_internal: bool) -> list[str]:
    """Resolve once, guard the answers, and hand back the literal addresses
    to connect to, in order (#552).

    ``internal_host_reason`` checks BEFORE urllib connects, but urllib
    resolves AGAIN at connect time -- a rebinding answer (public to the
    guard, internal to the connection) slipped past it. This resolver IS
    the connection's resolution: the guard and the socket read the same
    answer, so there is no second lookup to poison. One internal
    resolved address refuses the whole host (the fail-closed reading the
    #535 guard uses), unless the chain started at an explicitly internal
    origin."""
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    addresses: dict[str, None] = {}
    for _family, _type, _proto, _canon, sockaddr in infos:
        addr = ipaddress.ip_address(sockaddr[0])
        internal = (
            addr.is_loopback
            or addr.is_link_local
            or addr.is_unspecified
            or addr.is_multicast
        )
        if internal and not allow_internal:
            raise urllib.error.URLError(
                f"{host} resolved to an internal address at connection "
                f"time ({sockaddr[0]})"
            )
        addresses[sockaddr[0]] = None
    if not addresses:
        raise urllib.error.URLError(f"{host} resolved to no connectable address")
    return list(addresses)


def _dial(allow_internal: bool, address, timeout, source_address=None):
    """``socket.create_connection`` over the addresses the guard checked:
    each one in turn, and the last error when none answers (#577)."""
    host, port = address
    failure = None
    for pinned in _resolve_addresses(host, port, allow_internal=allow_internal):
        try:
            return socket.create_connection((pinned, port), timeout, source_address)
        except OSError as e:
            failure = e
    raise failure


class _GuardedHTTPConnection(http.client.HTTPConnection):
    """Connects to the addresses it resolved itself (issue #552).

    Only the dial is replaced. ``http.client`` still opens the proxy tunnel
    and, in the TLS twin, checks the certificate against the HOSTNAME."""

    def __init__(self, *args, allow_internal: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = functools.partial(_dial, allow_internal)


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, allow_internal: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = functools.partial(_dial, allow_internal)


def _may_dial_internal(req: urllib.request.Request, internal_origin: bool) -> bool:
    """Whether this request's own connection may go to an internal address.

    Through a proxy the connection goes to the proxy, which the user chose and
    which is often on localhost. The proxy does the real lookup, so the site is
    checked here instead (#577)."""
    if not (req.has_proxy() or req._tunnel_host):
        return internal_origin
    if not internal_origin:
        reason = internal_host_reason(urlsplit(req.full_url).hostname)
        if reason:
            raise urllib.error.URLError(f"fetch refused: {reason}")
    return True


class _GuardedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, internal_origin: bool = False):
        urllib.request.AbstractHTTPHandler.__init__(self)
        self._internal_origin = internal_origin

    def http_open(self, req):
        return self.do_open(
            functools.partial(
                _GuardedHTTPConnection,
                allow_internal=_may_dial_internal(req, self._internal_origin),
            ),
            req,
        )


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, internal_origin: bool = False):
        urllib.request.HTTPSHandler.__init__(self)
        self._internal_origin = internal_origin

    def https_open(self, req):
        return self.do_open(
            functools.partial(
                _GuardedHTTPSConnection,
                allow_internal=_may_dial_internal(req, self._internal_origin),
            ),
            req,
            context=self._context,
        )


def open_http(
    request: str | urllib.request.Request,
    *,
    timeout: float,
    internal_origin: bool = False,
):
    """One HTTP(S) fetch. ``internal_origin`` marks a chain the caller
    chose to start at an internal host: its redirects may stay internal.
    A public origin's redirects refuse when their target resolves to
    loopback, link-local, unspecified, or multicast -- and every hop
    resolves once at connection time through the guarded handlers, so a
    rebinding answer cannot pass the check and connect internally
    (#552)."""
    opener = urllib.request.build_opener(
        _WebRedirectHandler(internal_origin),
        _GuardedHTTPHandler(internal_origin),
        _GuardedHTTPSHandler(internal_origin),
    )
    return opener.open(request, timeout=timeout)
