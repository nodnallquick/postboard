"""Check that PostBoard copes with an expired certificate stored in Windows.

Usage: python check_certificates.py EXE [PREVIOUS_EXE]
Adds test certificates to the machine's stores, so run it only on a disposable
Windows machine, as administrator.
"""
from datetime import datetime, timedelta, timezone
import http.server
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

BASE = "http://127.0.0.1:8765"
NOW = datetime.now(timezone.utc)
PEM = serialization.Encoding.PEM


def certificate(name, key, issuer, issuer_key, start, end, ca):
    named = lambda n: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, n)])
    cert = (x509.CertificateBuilder().subject_name(named(name)).issuer_name(named(issuer))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(NOW + timedelta(days=start)).not_valid_after(NOW + timedelta(days=end))
            .add_extension(x509.BasicConstraints(ca, None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                issuer_key.public_key()), False))
    cert = cert.add_extension(x509.KeyUsage(
        True, False, False, False, False, ca, ca, False, False), True)
    if not ca:
        cert = cert.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        cert = cert.add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), False)
    return cert.sign(issuer_key, hashes.SHA256()).public_bytes(PEM)


def make(folder):
    """A valid root, one issuer with a current and an expired certificate, and two sites."""
    root, issuer, site = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    top, middle = "PostBoard test root", "PostBoard test issuer"
    files = {
        "root": certificate(top, root, top, root, -400, 400, True),
        "expired": certificate(middle, issuer, top, root, -300, -30, True),
    }
    current = certificate(middle, issuer, top, root, -10, 300, True)
    key = site.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    files["good"] = key + certificate("localhost", site, middle, issuer, -5, 60, False) + current
    files["bad"] = key + certificate("localhost", site, middle, issuer, -9, -1, False) + current
    for name, body in files.items():
        (folder / f"{name}.pem").write_bytes(body)


def serve(chain, port):
    release = json.dumps(dict(tag_name="v99.0.0", assets=[dict(
        name="PostBoard-Setup.exe", browser_download_url="https://localhost/setup",
        digest="sha256:" + "0" * 64)])).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(release)))
            self.end_headers()
            self.wfile.write(release)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.handle_error = lambda *args: None  # Refused connections are expected.
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"https://localhost:{port}/latest"


def ask(exe, url, folder):
    """What the built app says when told to check for updates at this address."""
    env = dict(os.environ, LANTERN_HOME=str(folder / "User Data"))
    if url:
        env["POSTBOARD_UPDATE_URL"] = url
    process = subprocess.Popen([str(exe), "--silent"], env=env)
    try:
        for _ in range(60):
            try:
                with urlopen(BASE + "/", timeout=3) as r:
                    token = re.search(r'"X-Lantern": "([a-f0-9]+)"', r.read().decode())[1]
                break
            except OSError:
                time.sleep(0.5)

        def post(path, body):
            headers = {"Origin": BASE, "X-Lantern": token}
            with urlopen(Request(BASE + path, body, headers), timeout=40) as r:
                return json.load(r)

        try:
            state = post("/updates", b'{"check": true}')
            answer = state["latest"] or state["message"]
        except HTTPError as error:
            answer = error.read().decode()
        post("/stop", b"{}")
        process.wait(20)
        return answer
    finally:
        if process.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)])


def main(exe, previous=None):
    folder = Path(tempfile.mkdtemp())
    make(folder)
    for store, name in (("Root", "root"), ("CA", "expired")):
        subprocess.run(["certutil", "-addstore", store, str(folder / f"{name}.pem")],
                       check=True, stdout=subprocess.DEVNULL)
    good = serve(folder / "good.pem", 8443)
    bad = serve(folder / "bad.pem", 8444)

    try:
        urlopen(good, timeout=10)
        print("Python's own check accepted the site")
    except OSError as error:
        print("Python's own check:", error)
    if previous:
        print("previous release:", ask(Path(previous).resolve(), good, folder))
    exe = Path(exe).resolve()
    answer = ask(exe, good, folder)
    print("this build:", answer)
    assert answer == "99.0.0", answer
    answer = ask(exe, bad, folder)
    print("this build, site with an expired certificate:", answer)
    assert "certificate" in answer.lower(), answer
    answer = ask(exe, "", folder)
    print("this build, real GitHub:", answer)
    # A release build is newer than anything published, so it is up to date.
    assert answer == "PostBoard is up to date." or re.fullmatch(r"\d+\.\d+\.\d+", answer), answer


if __name__ == "__main__":
    main(*sys.argv[1:])
