"""``open_http`` over real TLS (#563): the https handler crashed on every fetch
because the tests only ever used http. A server on localhost answers here, with
a certificate the test trusts through ``SSL_CERT_FILE``."""

import contextlib
import http.server
import io
import os
import shutil
import socket
import ssl
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli import httpfetch
from cquarry_cli.cli import main
from cquarry_cli.plugins.gates import _NetworkLog

from _fixtures import build_library

CERT = Path(__file__).with_name("localhost-test.pem")
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02"
    b"\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01"
    b"\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/page":
            body = b'<html><meta property="og:image" content="/cover.png"></html>'
            ctype = "text/html"
        else:
            body, ctype = PNG, "image/png"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    def handle_error(self, *_args):
        """A client that refuses the certificate is what one test is for."""


class HttpsCase(unittest.TestCase):
    def setUp(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(CERT)
        # The guard dials the first address localhost resolves to, so listen there.
        family, *_, address = socket.getaddrinfo(
            "localhost", 0, type=socket.SOCK_STREAM
        )[0]
        self.address = f"[{address[0]}]" if ":" in address[0] else address[0]
        with mock.patch.object(_Server, "address_family", family):
            server = _Server((address[0], 0), _Handler)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]
        # A proxy variable in the caller's shell must not reroute the fetch.
        self.env(SSL_CERT_FILE=str(CERT), no_proxy="*")

    def env(self, **values):
        patch = mock.patch.dict(os.environ, values)
        patch.start()
        self.addCleanup(patch.stop)

    def url(self, path="/cover.png", host="localhost"):
        return f"https://{host}:{self.port}{path}"


class TestOpenHttps(HttpsCase):
    def fetch(self, url, **kwargs):
        with httpfetch.open_http(url, timeout=10, **kwargs) as response:
            return response.read()

    def test_an_https_fetch_returns_the_body(self):
        self.assertEqual(self.fetch(self.url(), internal_origin=True), PNG)

    def test_an_untrusted_certificate_is_refused(self):
        self.env(SSL_CERT_FILE=os.devnull, SSL_CERT_DIR=os.devnull)
        with self.assertRaisesRegex(urllib.error.URLError, "CERTIFICATE_VERIFY_FAILED"):
            self.fetch(self.url(), internal_origin=True)

    def test_a_certificate_for_another_name_is_refused(self):
        with self.assertRaisesRegex(urllib.error.URLError, "not valid for"):
            self.fetch(self.url(host=self.address), internal_origin=True)

    def test_the_address_guard_still_applies(self):
        with self.assertRaisesRegex(urllib.error.URLError, "internal address"):
            self.fetch(self.url())


class TestHttpsCallers(HttpsCase):
    def test_cover_source_takes_a_cover_from_an_https_page(self):
        tmp = Path(tempfile.mkdtemp(prefix="cquarry_https_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        library = tmp / "library"
        library.mkdir()
        db_path = library / "metadata.db"
        build_library(db_path, [{"book_id": 1, "title": "T", "path": "A/T (1)"}])
        (library / "A" / "T (1)").mkdir(parents=True)
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                ["run", "cover-source", "--db", str(db_path), "--ids", "1"]
                + ["--url", f"1={self.url('/page')}"]
                + ["--apply", "--backup-dir", str(tmp / "backups")]
            )
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        with CalibreDB(str(db_path)) as db:
            self.assertEqual(db.get_cover_bytes(1), PNG)

    def test_the_plugin_network_gate_fetches_over_https(self):
        context = mock.Mock(plugin_name="t", capabilities={"network"})
        body = _NetworkLog(context).fetch_bytes(self.url(), timeout=10, max_bytes=4096)
        self.assertEqual(body, PNG)


if __name__ == "__main__":
    unittest.main()
