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
        if self.locked or not token:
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
            return isinstance(email, str) and email.casefold() in allowed
        except (jwt.PyJWTError, ValueError, TypeError, OSError):
            return False
