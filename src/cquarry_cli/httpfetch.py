"""HTTP-only redirect handling shared by the cover and plugin fetchers."""

import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit


class _WebRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urljoin(req.full_url, newurl)
        scheme = urlsplit(newurl).scheme
        if scheme not in ("http", "https"):
            raise urllib.error.URLError(
                f"only http/https redirects are allowed (got {scheme or 'no'} scheme)"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_http(request: str | urllib.request.Request, *, timeout: float):
    opener = urllib.request.build_opener(_WebRedirectHandler())
    return opener.open(request, timeout=timeout)
