"""HTTP-only redirect handling shared by the cover and plugin fetchers.

Destination-IP discipline (#535): a scheme check alone let a remote
product page's redirect, or an og:image it names, turn into a request at
loopback, link-local, or a metadata-style multicast address. Every
redirect target now resolves through ``getaddrinfo`` and internal
address classes refuse, unless the chain itself STARTED at an internal
host the caller explicitly chose (an explicit local ``--url``, the test
fixtures): then the chain may stay local, and nothing else changes.
"""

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


def open_http(
    request: str | urllib.request.Request,
    *,
    timeout: float,
    internal_origin: bool = False,
):
    """One HTTP(S) fetch. ``internal_origin`` marks a chain the caller
    chose to start at an internal host: its redirects may stay internal.
    A public origin's redirects refuse when their target resolves to
    loopback, link-local, unspecified, or multicast."""
    opener = urllib.request.build_opener(_WebRedirectHandler(internal_origin))
    return opener.open(request, timeout=timeout)
