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


class _Proxy(threading.Thread):
    """One request through a plain proxy: it notes the first line it was sent,
    then opens the tunnel a CONNECT asks for, or answers a GET itself."""

    def __init__(self):
        super().__init__(daemon=True)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(10)
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        self.first_line = None

    def run(self):
        with contextlib.suppress(OSError), self.listener.accept()[0] as client:
            client.settimeout(10)
            head = b""
            while b"\r\n\r\n" not in head:
                if not (part := client.recv(4096)):
                    return
                head += part
                if not head[:1].isalpha():  # a TLS greeting, not a request
                    self.first_line = head[:8]
                    return
            self.first_line = head.split(b"\r\n")[0]
            if not self.first_line.startswith(b"CONNECT "):
                client.sendall(b"HTTP/1.0 200 OK\r\n\r\n" + PNG)
                return
            port = int(self.first_line.split()[1].rpartition(b":")[2])
            with socket.create_connection(("localhost", port), 10) as site:
                client.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
                back = threading.Thread(target=self.copy, args=(site, client))
                back.start()
                self.copy(client, site)
                back.join(10)

    @staticmethod
    def copy(source, target):
        with contextlib.suppress(OSError):
            while data := source.recv(4096):
                target.sendall(data)
            target.shutdown(socket.SHUT_WR)


class TestProxy(HttpsCase):
    """#577: the proxy is the user's choice, so it may be on localhost; the
    address guard looks at the site instead."""

    def setUp(self):
        super().setUp()
        self.proxy = _Proxy()
        self.addCleanup(self.proxy.join, 10)
        self.addCleanup(self.proxy.listener.close)
        # Wakes an accept() that no request reached; close() alone doesn't.
        self.addCleanup(self._stop_listening)
        self.proxy.start()
        self.env(no_proxy="", http_proxy=self.proxy.url, https_proxy=self.proxy.url)

    def _stop_listening(self):
        with contextlib.suppress(OSError):
            self.proxy.listener.shutdown(socket.SHUT_RDWR)

    def resolve(self, **hosts):
        real = socket.getaddrinfo

        def lookup(host, *args, **kwargs):
            name = host.partition(".")[0]
            return real(hosts.get(name, host), *args, **kwargs)

        self.enterContext(mock.patch.object(socket, "getaddrinfo", lookup))

    def fetch(self, url, **kwargs):
        with httpfetch.open_http(url, timeout=10, **kwargs) as response:
            return response.read()

    def test_https_asks_the_proxy_for_a_tunnel(self):
        self.assertEqual(self.fetch(self.url(), internal_origin=True), PNG)
        self.assertEqual(
            self.proxy.first_line, f"CONNECT localhost:{self.port} HTTP/1.1".encode()
        )

    def test_a_certificate_for_another_name_is_refused_through_a_tunnel(self):
        with self.assertRaisesRegex(urllib.error.URLError, "not valid for"):
            self.fetch(self.url(host="127.0.0.1"), internal_origin=True)

    def test_a_public_site_works_through_a_proxy_on_localhost(self):
        self.resolve(books="93.184.216.34")
        self.assertEqual(self.fetch("http://books.example/cover.png"), PNG)
        self.assertEqual(
            self.proxy.first_line, b"GET http://books.example/cover.png HTTP/1.1"
        )

    def test_an_internal_site_is_refused_before_the_proxy_is_asked(self):
        self.resolve(rebind="127.0.0.1")
        for url in ("http://rebind.example/x", "https://rebind.example/x"):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(urllib.error.URLError, "internal address"),
            ):
                self.fetch(url)
        self.assertIsNone(self.proxy.first_line)


class TestEveryAddressIsTried(unittest.TestCase):
    """#577: a name with a dead first address still works."""

    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"no_proxy": "*"}))
        server = _Server(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]

    def fetch(self, *addresses, **kwargs):
        infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, self.port))
            for address in addresses
        ]
        dialled = []

        def dial(address, *args, **more):
            dialled.append(address[0])
            # Resolving is patched, so connect to the literal address directly.
            sock = socket.socket()
            try:
                sock.connect(address)
            except OSError:
                sock.close()
                raise
            return sock

        with (
            mock.patch.object(socket, "getaddrinfo", return_value=infos),
            mock.patch.object(socket, "create_connection", dial),
        ):
            try:
                with httpfetch.open_http(
                    f"http://books.example:{self.port}/cover.png", timeout=5, **kwargs
                ) as response:
                    return response.read(), dialled
            except urllib.error.URLError as e:
                return e, dialled

    def test_the_second_address_answers(self):
        # Nothing listens on 127.0.0.2 at this port.
        body, dialled = self.fetch("127.0.0.2", "127.0.0.1", internal_origin=True)
        self.assertEqual(body, PNG)
        self.assertEqual(dialled, ["127.0.0.2", "127.0.0.1"])

    def test_the_last_error_is_reported_when_none_answers(self):
        error, dialled = self.fetch("127.0.0.2", "127.0.0.3", internal_origin=True)
        self.assertIsInstance(error.reason, ConnectionRefusedError)
        self.assertEqual(dialled, ["127.0.0.2", "127.0.0.3"])

    def test_one_internal_address_refuses_the_name_before_any_is_tried(self):
        for addresses in (
            ("93.184.216.34", "127.0.0.1"),
            ("127.0.0.1", "93.184.216.34"),
        ):
            with self.subTest(addresses=addresses):
                error, dialled = self.fetch(*addresses)
                self.assertIn("internal address", str(error))
                self.assertEqual(dialled, [])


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
