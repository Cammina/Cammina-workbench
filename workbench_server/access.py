"""Who is using the workbench, checked on every request.

Behind Cloudflare Access, every request carries a signed token (`Cf-Access-Jwt-Assertion`).
The server trusts no header on its own: it checks the token's signature against the team's
published keys, its audience (this application), its issuer (this team) and its expiry.
Only then is the token's email used, as the person on everything they save.

A request that reaches the server without a valid token (someone on the host's network, a
misrouted proxy) is refused, so the check does not rely on Cloudflare alone.

Adapted from Peter Clarke's Vault Store (`camminia-model/V2/01-Vault-Store/vaultstore/access.py`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import jwt

ACCESS_HEADER = "cf-access-jwt-assertion"
LEEWAY_SECONDS = 30


class AccessDenied(Exception):
    """No verified identity. The message says why, never the token."""


@dataclass(frozen=True)
class Identity:
    email: str


class AccessVerifier:
    """Checks Access tokens against one team and one application."""

    def __init__(self, team: str, aud: str):
        if not team or not aud:
            raise ValueError("Cloudflare Access sign-in needs WORKBENCH_ACCESS_TEAM and WORKBENCH_ACCESS_AUD")
        self.issuer = team.rstrip("/")
        self.aud = aud
        self._keys = jwt.PyJWKClient(f"{self.issuer}/cdn-cgi/access/certs", cache_keys=True, lifespan=3600)

    def verify(self, token: str | None) -> Identity:
        if not token:
            raise AccessDenied("not signed in")
        try:
            key = self._keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=self.aud, issuer=self.issuer,
                                leeway=LEEWAY_SECONDS, options={"require": ["exp", "iat", "aud", "iss"]})
        except jwt.ExpiredSignatureError as exc:
            raise AccessDenied("the sign-in has expired; reload the page") from exc
        except (jwt.InvalidTokenError, jwt.PyJWKClientError) as exc:
            raise AccessDenied(f"the sign-in was not accepted ({type(exc).__name__})") from exc
        email = (claims.get("email") or "").strip().lower()
        if not email:
            raise AccessDenied("the sign-in names no person (a service token cannot save)")
        return Identity(email)


def identity_from_headers(headers: Mapping[str, str], verifier: AccessVerifier) -> Identity:
    token = next((v for k, v in headers.items() if k.lower() == ACCESS_HEADER), None)
    return verifier.verify(token)
