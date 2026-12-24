"""Optional Cloudflare Access verification. No external calls in local mode."""
import os
import re
from pathlib import Path

import jwt


class Access:
    def __init__(self):
        self.host = os.getenv("TITAN_PUBLIC_HOST")
        email_file = os.getenv("TITAN_ACCESS_EMAILS_FILE")
        self.email_file = Path(email_file) if email_file else None
        self.locked = os.getenv("TITAN_ACCESS_LOCKED") == "1"
        if self.locked:
            if not self.host:
                raise RuntimeError("A locked origin requires TITAN_PUBLIC_HOST")
            return
        team = os.getenv("TITAN_ACCESS_TEAM")
        self.aud = os.getenv("TITAN_ACCESS_AUD")
        if not any((self.host, team, self.aud)):
            return
        if not (re.fullmatch(r"[a-z0-9.-]+", self.host or "") and
                re.fullmatch(r"[a-z0-9-]+", team or "") and self.aud):
            raise RuntimeError("Set TITAN_PUBLIC_HOST, TITAN_ACCESS_TEAM and TITAN_ACCESS_AUD together")
        self.issuer = f"https://{team}.cloudflareaccess.com"
        self.keys = jwt.PyJWKClient(self.issuer + "/cdn-cgi/access/certs", timeout=5)

    def accepts(self, token):
        import sys
        if self.locked or not token:
            if not token and not self.locked:
                print("access: rejected request without Cf-Access-Jwt-Assertion", file=sys.stderr)
            return False
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=self.aud,
                                issuer=self.issuer, options={"require": ["exp", "aud", "iss"]})
            if self.email_file is None:
                return True
            email = claims.get("email")
            allowed = {line.strip().casefold()
                       for line in self.email_file.read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.lstrip().startswith("#")}
            ok = isinstance(email, str) and email.casefold() in allowed
            if not ok:
                print(f"access: email not allowed: {email!r}", file=sys.stderr)
            return ok
        except (jwt.PyJWTError, ValueError, TypeError, OSError) as err:
            print(f"access: token rejected: {err!r}", file=sys.stderr)
            return False
