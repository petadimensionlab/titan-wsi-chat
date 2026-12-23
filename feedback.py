"""Private feedback inbox. Delivery is optional and requires explicit consent."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from email.message import EmailMessage
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import ssl
import threading
import time

from flask import jsonify, request


def _store(record):
    inbox = Path.home() / "Library" / "Application Support" / "TITAN Viewer" / "feedback"
    inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    if inbox.is_symlink() or inbox.stat().st_uid != os.getuid():
        raise OSError("Unsafe inbox")
    inbox.chmod(0o700)
    with (inbox / (record["id"] + ".json")).open("x", encoding="utf-8") as out:
        # The enclosing directory is private even before chmod.
        os.fchmod(out.fileno(), 0o600)
        json.dump(record, out, ensure_ascii=False)
        out.write("\n")


def _address(name):
    value = os.getenv(name, "")
    return value if re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", value) else None


def _config():
    host = os.getenv("TITAN_SMTP_HOST")
    sender = _address("TITAN_SMTP_FROM")
    recipient = _address("TITAN_FEEDBACK_TO")
    user = os.getenv("TITAN_SMTP_USER")
    password = os.getenv("TITAN_SMTP_PASSWORD")
    port = os.getenv("TITAN_SMTP_PORT", "465")
    if not (host and sender and recipient) or port not in ("465", "587"):
        return None
    secret = os.getenv("TITAN_SMTP_PASSWORD_FILE")
    if secret:
        try:
            password = Path(secret).expanduser().read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return None
        if not password:
            return None
    if bool(user) != bool(password):
        return None
    return host, port, sender, recipient, user, password


def _notify(record):
    config = _config()
    if not config:
        return "unconfigured"
    host, port, sender, recipient, user, password = config
    try:
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = recipient
        msg["Subject"] = f"TITAN Viewer feedback [{record['category']}] {record['id']}"
        msg.set_content(record["message"])
        context = ssl.create_default_context()
        smtp = (smtplib.SMTP_SSL(host, 465, timeout=10, context=context) if port == "465"
                else smtplib.SMTP(host, 587, timeout=10))
        with smtp:
            if port == "587":
                smtp.starttls(context=context)
            if user:
                smtp.login(user, password)
            smtp.send_message(msg, from_addr=sender, to_addrs=[recipient])
        return "sent"
    except (OSError, ValueError, smtplib.SMTPException):
        return "failed"


def install(app, access):
    # Public JWTs are already verified by the app's global before_request guard.
    # Keep a digest in memory only. Cap the whole process as well as each session.
    recent = deque()
    lock = threading.Lock()

    @app.get("/api/feedback")
    def feedback_settings():
        return jsonify(recipient=_address("TITAN_FEEDBACK_TO"), smtp=bool(_config()))

    @app.post("/api/feedback")
    def feedback():
        expected = f"https://{access.host}" if access.host else request.host_url.rstrip("/")
        if request.headers.get("Origin") != expected:
            return jsonify(error="送信元を確認できません。"), 403
        if request.content_length is None or request.content_length > 16384:
            return jsonify(error="送信サイズが大きすぎます。"), 413
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - {"category", "message", "notify"}:
            return jsonify(error="入力項目を確認してください。"), 400
        category = data.get("category")
        text = data.get("message")
        notify = data.get("notify", False)
        if category not in ("feature", "bug", "other") or not isinstance(notify, bool):
            return jsonify(error="分類とメール送信の設定を確認してください。"), 400
        if (not isinstance(text, str) or not text.strip() or len(text) > 2000
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", text)):
            return jsonify(error="本文は1〜2000文字で入力してください。"), 400
        token = request.headers.get("Cf-Access-Jwt-Assertion", "") if access.host else "local"
        actor = hashlib.sha256(token.encode()).digest()
        with lock:
            now = time.monotonic()
            while recent and recent[0][0] <= now - 600:
                recent.popleft()
            if len(recent) >= 30 or sum(key == actor for _, key in recent) >= 5:
                return jsonify(error="送信回数の上限です。10分後に再度お試しください。"), 429, {"Retry-After": "600"}
            recent.append((now, actor))

        record = dict(id=secrets.token_hex(16), created_at=datetime.now(timezone.utc).isoformat(),
                      category=category, message=text.strip(), notify=notify)
        try:
            _store(record)
        except OSError:
            return jsonify(error="保存できませんでした。管理者にご連絡ください。"), 500
        status = _notify(record) if notify else "not_requested"
        return jsonify(saved=True, id=record["id"], notified=status == "sent", notification=status), 201
