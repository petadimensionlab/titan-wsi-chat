"""Private feedback inbox with optional queued Telegram notifications."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import fcntl
import http.client
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time

from flask import jsonify, request


TELEGRAM_HOST = "api.telegram.org"
CATEGORIES = {"feature": "機能の改善・追加", "bug": "不具合", "other": "その他"}


def _inbox():
    inbox = Path.home() / "Library" / "Application Support" / "TITAN Viewer" / "feedback"
    inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    if inbox.is_symlink() or inbox.stat().st_uid != os.getuid():
        raise OSError("Unsafe inbox")
    inbox.chmod(0o700)
    return inbox


def _write(record, path):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".feedback-", mode="w",
                                         encoding="utf-8", delete=False) as out:
            temp = Path(out.name)
            json.dump(record, out, ensure_ascii=False)
            out.write("\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _store(record):
    _write(record, _inbox() / (record["id"] + ".json"))


def _telegram_settings():
    secret = os.getenv("TITAN_TELEGRAM_BOT_TOKEN_FILE")
    hermes_env = os.getenv("TITAN_TELEGRAM_HERMES_ENV_FILE")
    chat = os.getenv("TITAN_TELEGRAM_CHAT_ID", "")
    if (secret or hermes_env) and re.fullmatch(r"-?[1-9][0-9]{0,18}", chat):
        return Path(secret or hermes_env).expanduser(), chat, not secret
    return None


def _send_telegram(settings, record):
    secret, chat, from_hermes = settings
    connection = None
    try:
        token = secret.read_text(encoding="utf-8").strip()
        if from_hermes:
            values = re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?TELEGRAM_BOT_TOKEN[ \t]*=([^\r\n]*)$", token)
            if len(values) != 1:
                return False
            token = values[0].strip()
            if len(token) >= 2 and token[0] in ("'", '"') and token[-1] == token[0]:
                token = token[1:-1]
        if not re.fullmatch(r"[0-9]{4,20}:[A-Za-z0-9_-]{20,100}", token):
            return False
        message = (f"TITAN Viewer 改善リクエスト\n受付番号 {record['id']}\n"
                   f"分類 {CATEGORIES[record['category']]}\n\n{record['message']}")
        body = json.dumps({"chat_id": chat, "text": message,
                           "link_preview_options": {"is_disabled": True}}).encode()
        connection = http.client.HTTPSConnection(TELEGRAM_HOST, timeout=10)
        connection.request("POST", f"/bot{token}/sendMessage", body,
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(32768)).get("ok") is True
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
        return False
    finally:
        if connection is not None:
            connection.close()


def _deliver_pending():
    settings = _telegram_settings()
    if settings is None:
        return
    inbox = _inbox()
    # The local and Cloudflare processes may share this inbox.
    with (inbox / ".telegram.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        records = []
        for path in inbox.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("telegram") == "pending":
                    records.append((record["created_at"], path, record))
            except (OSError, ValueError, AttributeError, KeyError):
                continue
        for _, path, record in sorted(records)[:5]:
            if not _send_telegram(settings, record):
                break
            record["telegram"] = "sent"
            _write(record, path)


def start_telegram_worker():
    if _telegram_settings() is None:
        return

    def run():
        while True:
            try:
                _deliver_pending()
            except OSError:
                pass  # Keep queued records for the next attempt.
            time.sleep(30)

    threading.Thread(target=run, name="feedback-telegram", daemon=True).start()


def install(app, access):
    # Public JWTs are already verified by the app's global before_request guard.
    # Keep a digest in memory only. Cap the whole process as well as each session.
    recent = deque()
    lock = threading.Lock()

    @app.get("/api/feedback")
    def feedback_settings():
        return jsonify(telegram=_telegram_settings() is not None)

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
        legacy_form = "notify" in data
        if legacy_form and not isinstance(data["notify"], bool):
            return jsonify(error="入力項目を確認してください。"), 400
        category = data.get("category")
        text = data.get("message")
        if not isinstance(category, str) or category not in CATEGORIES:
            return jsonify(error="分類を確認してください。"), 400
        if (not isinstance(text, str) or not text.strip() or len(text) > 2000
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", text)
                or len(text.encode("utf-16-le")) > 7800):
            return jsonify(error="本文は1〜2000文字で入力してください。絵文字が多い場合は短くしてください。"), 400
        token = request.headers.get("Cf-Access-Jwt-Assertion", "") if access.host else "local"
        actor = hashlib.sha256(token.encode()).digest()
        with lock:
            now = time.monotonic()
            while recent and recent[0][0] <= now - 600:
                recent.popleft()
            if len(recent) >= 30 or sum(key == actor for _, key in recent) >= 5:
                return jsonify(error="送信回数の上限です。10分後に再度お試しください。"), 429, {"Retry-After": "600"}
            recent.append((now, actor))

        # The retired form only disclosed email. Accept it without forwarding its text to Telegram.
        if legacy_form:
            status = "legacy_form"
        else:
            status = "pending" if _telegram_settings() is not None else "unconfigured"
        record = dict(id=secrets.token_hex(16), created_at=datetime.now(timezone.utc).isoformat(),
                      category=category, message=text.strip(), telegram=status)
        try:
            _store(record)
        except OSError:
            return jsonify(error="リクエストを受け付けられませんでした。管理者にご連絡ください。"), 500
        return jsonify(saved=True, id=record["id"], notification=status), 201
