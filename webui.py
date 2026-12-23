"""Optional OpenAI-compatible text adapter for a trusted local Open WebUI."""
import json
import os
import secrets
import time

from flask import Response, abort, jsonify, request

from chat_local import respond


def install(app, slides, metrics, public):
    key = os.getenv("TITAN_WEBUI_KEY", "")
    if not key or public:
        return
    if len(key) < 32 or not key.isascii():
        raise ValueError("Use a random TITAN_WEBUI_KEY of at least 32 ASCII characters")
    # A stale chat must never silently switch to another slide after a restart.
    session = secrets.token_hex(6)
    models = {}
    for rec in slides:
        model = f"titan-{session}-{rec['id']}"
        rec["webui_model"] = model
        models[model] = rec

    def authorize():
        auth = request.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode(), ("Bearer " + key).encode()):
            abort(401)

    @app.get("/v1/models")
    def list_models():
        authorize()
        return jsonify(object="list", data=[
            dict(id=m, object="model", owned_by="local", created=0) for m in models
        ])

    @app.post("/v1/chat/completions")
    def complete():
        authorize()
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            abort(400)
        model = payload.get("model")
        if not isinstance(model, str) or model not in models:
            abort(404)
        messages = payload.get("messages")
        if not isinstance(messages, list):
            abort(400)
        turns = []
        for item in messages:
            if not isinstance(item, dict):
                abort(400)
            if item.get("role") == "system":
                continue
            content = item.get("content")
            if isinstance(content, list) and all(isinstance(p, dict) and p.get("type") == "text"
                                                  and isinstance(p.get("text"), str) for p in content):
                content = "\n".join(p["text"] for p in content)
            if not isinstance(content, str) or item.get("role") not in ("user", "assistant"):
                abort(400)
            turns.append(dict(role=item["role"], content=content))
        if not turns or turns[-1]["role"] != "user":
            abort(400)
        rec = models[model]
        try:
            result = respond({**rec, **metrics(rec)}, dict(message=turns[-1]["content"], history=turns[:-1]))
        except ValueError as exc:
            return jsonify(error={"message":str(exc)}), 400
        answer = result.get("warning", "") + "\n" + result["answer"]
        msg = dict(role="assistant", content=answer.strip())
        meta = dict(id="chatcmpl-" + secrets.token_hex(12), model=model, created=int(time.time()))
        if not payload.get("stream"):
            return jsonify(**meta, object="chat.completion",
                           choices=[dict(index=0, message=msg, finish_reason="stop")])

        def event(delta, stop):
            data = dict(**meta, object="chat.completion.chunk",
                        choices=[dict(index=0, delta=delta, finish_reason=stop)])
            return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"

        return Response(event(msg, None) + event({}, "stop") + "data: [DONE]\n\n",
                        mimetype="text/event-stream")
