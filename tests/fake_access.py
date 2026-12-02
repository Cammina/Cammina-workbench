"""A stand-in for Cloudflare Access: a team that publishes its signing keys and issues tokens.

Real RSA keys and real JWTs, served over HTTP the way Access serves them
(`<team>/cdn-cgi/access/certs`), so the console's verifier runs unchanged against it.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

AUD = "test-aud-0123456789abcdef"


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeAccess:
    def __init__(self, kid: str = "test-key-1"):
        self.kid = kid
        self.key = new_key()
        self.team = ""                                     # set by serve()

    def jwks(self) -> dict:
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": self.kid, "alg": "RS256", "use": "sig"}]}

    def token(self, email: str | None = "reviewer@example.com", *, aud: str = AUD, iss: str | None = None,
              expires_in: int = 3600, key=None, kid: str | None = None, extra: dict | None = None) -> str:
        now = int(time.time())
        claims = {"aud": [aud], "iss": iss or self.team, "iat": now, "nbf": now, "exp": now + expires_in,
                  "sub": "user-1", **(extra or {})}
        if email is not None:
            claims["email"] = email
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid or self.kid})

    def serve(self) -> ThreadingHTTPServer:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/cdn-cgi/access/certs":
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(fake.jwks()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.team = f"http://127.0.0.1:{server.server_address[1]}"
        return server
