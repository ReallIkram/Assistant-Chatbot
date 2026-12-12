import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Contact, Profile, Settings
from app.main import create_app
from app.store import Store


@pytest.fixture
def chatbot(tmp_path):
    calls = {"openai": [], "meta": []}

    def provider(request):
        payload = json.loads(request.content)
        if request.url.host == "api.openai.com":
            context = json.loads(payload["input"])
            calls["openai"].append(context)
            return httpx.Response(200, json={
                "status": "completed",
                "output": [{"type": "message", "content": [{
                    "type": "output_text",
                    "text": json.dumps({"reply": "Salaam!", "sensitive": "loan" in context["incoming"]}),
                }]}],
            })
        assert request.url.host == "graph.facebook.com"
        assert request.url.path == "/v25.0/123/messages"
        calls["meta"].append(payload)
        return httpx.Response(200, json={"messages": [{"id": "wamid.reply"}]})

    settings = Settings(
        db=tmp_path / "messages.db",
        profile=Profile(owner_name="Ikram", tone="Friendly", contacts={
            "12345": Contact(label="friend", tone="Roman Urdu", auto_reply=True),
        }),
        mode="auto", admin_token="admin-test", verify_token="verify-test", app_secret="sign-test",
        whatsapp_token="whatsapp-test", phone_id="123", graph_version="v25.0",
        openai_key="openai-test", model="test",
    )
    return create_app(settings, transport=httpx.MockTransport(provider)), settings, calls


AUTH = {"Authorization": "Bearer admin-test"}


def webhook(id_, sender, body, *, phone="123", timestamp=None):
    payload = json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": phone},
            "messages": [{"id": id_, "type": "text", "from": sender, "text": {"body": body},
                          "timestamp": str(int(time.time()) if timestamp is None else timestamp)}],
        }}]}],
    }).encode()
    signature = hmac.new(b"sign-test", payload, hashlib.sha256).hexdigest()
    return {"content": payload, "headers": {"x-hub-signature-256": f"sha256={signature}"}}


def wait_for(get_value):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if value := get_value():
            return value
        time.sleep(0.03)
    pytest.fail("Expected worker result did not arrive")


def test_signed_webhook_memory_and_approval(chatbot):
    app, settings, calls = chatbot
    with TestClient(app) as client:
        verify = {"hub.mode": "subscribe", "hub.verify_token": "verify-test", "hub.challenge": "1234"}
        assert client.get("/webhook", params=verify).text == "1234"
        assert client.get("/webhook", params={**verify, "hub.verify_token": "wrong"}).status_code == 403
        assert client.post("/webhook", json={}).status_code == 403
        assert client.get("/inbox").status_code == 200
        assert client.get("/api/inbox").status_code == 401

        message = webhook("first", "12345", "Salaam")
        assert client.post("/webhook", **message).status_code == 200
        assert client.post("/webhook", **message).status_code == 200
        assert client.post("/webhook", **webhook("wrong", "12345", "Wrong line", phone="999")).status_code == 200
        assert client.post("/webhook", **webhook("second", "12345", "Can you loan me money?")).status_code == 200
        assert client.post("/webhook", **webhook("third", "55555", "Hello")).status_code == 200

        def inbox():
            records = client.get("/api/inbox", headers=AUTH).json()
            return records if len(records) == 2 else None

        records = {item["id"]: item for item in wait_for(inbox)}
        assert records["second"]["reason"] == "Sensitive topic or commitment."
        assert records["third"]["reason"] == "Automatic replies are disabled for this conversation."
        assert calls["openai"][0]["tone"] == "Roman Urdu"
        assert calls["openai"][1]["conversation"] == [{"body": "Salaam", "reply": "Salaam!"}]
        assert calls["openai"][2]["conversation"] == []
        assert len(calls["meta"]) == 1
        assert calls["meta"][0]["text"]["body"] == "AI assistant: Salaam!"

        approval = {"headers": AUTH, "json": {"reply": "Please ask Ikram directly."}}
        assert client.post("/api/inbox/second/approve", **approval).json()["state"] == "sent"
        assert client.post("/api/inbox/second/approve", **approval).status_code == 409
        assert client.post("/api/inbox/third/reject", headers=AUTH).json()["state"] == "rejected"
        assert client.get("/api/inbox", headers=AUTH).json() == []
        assert len(calls["openai"]) == 3
        assert len(calls["meta"]) == 2

    with TestClient(app), Store(settings.db).connect() as db:
        count = db.execute("SELECT count(*) FROM messages WHERE state = 'sent'").fetchone()[0]
        assert count == 2


def test_expired_and_interrupted_replies(chatbot):
    app, settings, calls = chatbot
    store = Store(settings.db)
    store.initialize()
    now = int(time.time())
    store.enqueue([("interrupted", "12345", "hello", now)])
    store.transition("interrupted", "queued", "sending", draft="Hi")
    with TestClient(app) as client:
        expired = webhook("old", "12345", "Hello", timestamp=now - 86401)
        assert client.post("/webhook", **expired).status_code == 200

        def inbox():
            records = client.get("/api/inbox", headers=AUTH).json()
            return records if len(records) == 2 else None

        records = {item["id"]: item for item in wait_for(inbox)}
        assert records["interrupted"]["state"] == "delivery_unknown"
        assert "24-hour" in records["old"]["reason"]
        assert client.post("/api/inbox/old/approve", headers=AUTH, json={"reply": "Hi"}).status_code == 409
        assert calls["meta"] == []
