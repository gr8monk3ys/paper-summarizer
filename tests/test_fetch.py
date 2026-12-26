"""Downloading user-supplied URLs, against real local servers.

`public.test` resolves to 127.0.0.1, which these tests treat as public. Everything
else is judged by the real rules. The "internal" service listens on every loopback
address, so a request that got past the checks would really reach it.
"""

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from paper_summarizer.core import fetch as fetch_module
from paper_summarizer.core.fetch import fetch, is_public_ip
from paper_summarizer.core.text import url_text

SECRET = b"internal secret"


class Site:
    def __init__(self):
        self.redirect_to = ""
        self.hits = []  # (path, Host header, address the client connected to)
        self.port = 0


@pytest.fixture
def site(monkeypatch):
    site = Site()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            address = self.connection.getsockname()[0]
            site.hits.append((self.path, self.headers["Host"], address))
            if self.path == "/redirect":
                self.send_response(302)
                if site.redirect_to is not None:
                    self.send_header("Location", site.redirect_to)
                self.end_headers()
            elif self.path == "/huge":
                self.send_response(200)
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b"x" * 1000)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            elif self.path == "/drip":
                self.send_response(200)
                self.end_headers()
                try:
                    for _ in range(50):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.1)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            elif self.path == "/gzip":
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                self.wfile.write(b"\x1f\x8b")
            else:
                body = SECRET if self.path == "/secret" else b"a public paper"
                self.send_response(200 if self.path != "/missing" else 404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
    site.port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()

    names = {"public.test": ["127.0.0.1"], "internal.test": ["127.0.0.2"]}
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        if host not in names:
            return real_getaddrinfo(host, port, *args, **kwargs)
        answers = names[host]
        address = (
            answers if len(answers) == 1 or host == "mixed.test" else [answers.pop(0)]
        )
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in address]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(
        fetch_module, "is_public_ip", lambda a: a == "127.0.0.1" or is_public_ip(a)
    )
    monkeypatch.setattr(fetch_module, "ALLOWED_PORTS", {site.port})
    site.names = names
    yield site
    server.shutdown()
    server.server_close()


def test_public_page(site):
    page = fetch(f"http://public.test:{site.port}/paper")
    assert page.content == b"a public paper"
    # The name goes in the Host header while the connection goes to the address.
    assert site.hits == [("/paper", f"public.test:{site.port}", "127.0.0.1")]


def test_text_of_a_page(site):
    assert url_text(f"http://public.test:{site.port}/paper") == "a public paper"


def test_redirect_to_a_public_page(site):
    site.redirect_to = "/paper"
    assert (
        fetch(f"http://public.test:{site.port}/redirect").content == b"a public paper"
    )


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.2:{port}/secret",
        "http://internal.test:{port}/secret",
        "http://localhost:{port}/secret",
        "http://[::1]:{port}/secret",
        "http://[::ffff:127.0.0.2]:{port}/secret",
        "http://2130706434:{port}/secret",  # 127.0.0.2 written as one number
        "http://169.254.169.254:{port}/latest/meta-data/",
        "http://10.0.0.1:{port}/",
        "file:///etc/passwd",
        "http://public.test:1/",
    ],
)
def test_redirect_to_a_private_address_is_refused(site, target):
    site.redirect_to = target.format(port=site.port)
    with pytest.raises(ValueError, match="not allowed|must be http|could not be res"):
        fetch(f"http://public.test:{site.port}/redirect")
    assert [hit[0] for hit in site.hits] == ["/redirect"]


def test_dns_rebinding_connects_to_the_address_that_was_checked(site):
    """The name answers with a public address first and a private one after."""
    site.names["rebind.test"] = ["127.0.0.1", "127.0.0.2"]
    fetch(f"http://rebind.test:{site.port}/paper")
    assert [hit[2] for hit in site.hits] == ["127.0.0.1"]
    # The next request resolves again, sees the private address and is refused.
    with pytest.raises(ValueError, match="not allowed"):
        fetch(f"http://rebind.test:{site.port}/secret")


def test_host_with_one_private_address_is_refused(site):
    site.names["mixed.test"] = ["127.0.0.1", "127.0.0.2"]
    with pytest.raises(ValueError, match="not allowed"):
        fetch(f"http://mixed.test:{site.port}/paper")
    assert site.hits == []


def test_size_limit(site, monkeypatch):
    monkeypatch.setattr(fetch_module, "MAX_BYTES", 5000)
    with pytest.raises(ValueError, match="larger than"):
        fetch(f"http://public.test:{site.port}/huge")


def test_time_limit_covers_a_slow_drip(site, monkeypatch):
    monkeypatch.setattr(fetch_module, "TOTAL_TIMEOUT_SECONDS", 0.5)
    start = time.monotonic()
    with pytest.raises(ValueError, match="timed out"):
        fetch(f"http://public.test:{site.port}/drip")
    assert time.monotonic() - start < 2


def test_redirect_loop(site):
    site.redirect_to = "/redirect"
    with pytest.raises(ValueError, match="Too many redirects"):
        fetch(f"http://public.test:{site.port}/redirect")


def test_redirect_that_names_no_address(site):
    site.redirect_to = None
    with pytest.raises(ValueError, match="HTTP 302"):
        fetch(f"http://public.test:{site.port}/redirect")


def test_compressed_answer_is_refused(site):
    with pytest.raises(ValueError, match="compressed"):
        fetch(f"http://public.test:{site.port}/gzip")


def test_missing_page(site):
    with pytest.raises(ValueError, match="HTTP 404"):
        fetch(f"http://public.test:{site.port}/missing")


@pytest.mark.parametrize(
    "address, public",
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("64:ff9b::5db8:d822", True),  # NAT64 of a public IPv4 address
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.0.1", False),
        ("100.64.0.1", False),  # carrier-grade NAT
        ("169.254.169.254", False),  # cloud metadata
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("255.255.255.255", False),
        ("::1", False),
        ("::", False),
        ("fe80::1", False),
        ("fec0::1", False),
        ("fd00:ec2::254", False),  # AWS metadata over IPv6
        ("ff02::1", False),
        ("::ffff:10.0.0.1", False),
        ("::127.0.0.1", False),
        ("64:ff9b::a9fe:a9fe", False),  # NAT64 of 169.254.169.254
        ("2002:a9fe:a9fe::1", False),  # 6to4 of 169.254.169.254
        ("not an address", False),
    ],
)
def test_is_public_ip(address, public):
    assert is_public_ip(address) is public


def test_api_refuses_a_private_url(client, auth_headers, together):
    response = client.post(
        "/summarize",
        data={
            "source_type": "url",
            "url": "http://169.254.169.254/latest/meta-data/",
            "model_type": "deepseek",
        },
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "not allowed" in response.json()["error"]


def test_evidence_does_not_fetch_an_imported_private_url(client, auth_headers, site):
    """Import lets a user set source_value, which evidence used to fetch unchecked."""
    client.post(
        "/api/summaries/import",
        json=[
            {
                "summary": "A summary that is long enough to hold a claim.",
                "source_type": "url",
                "source_value": f"http://127.0.0.2:{site.port}/secret",
            }
        ],
        headers=auth_headers,
    )
    [item] = client.get("/api/summaries", headers=auth_headers).json()["items"]
    evidence = client.post(
        f"/api/summaries/{item['id']}/evidence/generate", headers=auth_headers
    ).json()["items"]
    assert site.hits == []
    assert evidence[0]["evidence"] == "No source text available for verification."
