import asyncio
import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from app.agent import build_graph
from app.config import Contact, Settings
from app.store import Store

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
assets = Path(__file__).parent
SESSION_SECONDS = 24 * 60 * 60
DISCLOSURE = "AI assistant: "


class Decision(BaseModel):
    reply: str = Field(min_length=1, max_length=3500)

    @field_validator("reply", mode="before")
    @classmethod
    def trim_reply(cls, value):
        return value.strip() if isinstance(value, str) else value


def extract_messages(payload, phone_id):
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if change.get("field") != "messages":
                continue
            if phone_id and value.get("metadata", {}).get("phone_number_id") != phone_id:
                continue
            for message in value.get("messages", []):
                if message.get("type") != "text":
                    continue
                sender = message.get("from", "")
                body = message.get("text", {}).get("body", "")
                message_id = message.get("id")
                timestamp = message.get("timestamp", "")
                if sender.isascii() and sender.isdecimal() and message_id and body and timestamp.isdecimal():
                    yield message_id, sender, body, int(timestamp)


def reply_window_open(message):
    return 0 <= time.time() - message["received_at"] < SESSION_SECONDS


def create_app(settings=None, *, transport=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.settings = settings or Settings.from_env()
        store = Store(app.state.settings.db)
        store.initialize()
        store.recover()
        app.state.store = store
        async with httpx.AsyncClient(timeout=20, transport=transport) as client:
            app.state.client = client
            graph = build_graph(app.state.settings, client)
            task = asyncio.create_task(worker(app, graph))
            app.state.worker = task
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    async def send(message):
        config = app.state.settings
        store = app.state.store
        status = "delivery_unknown"
        reason = "Delivery was not confirmed. Check WhatsApp before taking further action."
        sent_id = None
        try:
            response = await app.state.client.post(
                f"https://graph.facebook.com/{config.graph_version}/{config.phone_id}/messages",
                headers={"Authorization": f"Bearer {config.whatsapp_token}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": message["sender"],
                    "type": "text",
                    "text": {"body": DISCLOSURE + message["draft"]},
                },
            )
            if 400 <= response.status_code < 500:
                status = "review"
                reason = f"Meta rejected the reply (HTTP {response.status_code})."
            elif response.is_success:
                candidate = response.json()["messages"][0]["id"]
                if isinstance(candidate, str) and candidate:
                    sent_id = candidate
                    status = "sent"
                    reason = None
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            pass
        return store.transition(
            message["id"], "sending", status, reason=reason, sent_id=sent_id
        )

    async def worker(application, graph):
        config = application.state.settings
        store = application.state.store
        while True:
            message = store.next_message()
            if message is None:
                await asyncio.sleep(0.2)
                continue
            try:
                result = await graph.ainvoke({
                    "message": message,
                    "history": store.history(message["sender"], message["id"]),
                    "contact": config.profile.contacts.get(message["sender"], Contact()),
                    "draft": None,
                    "review_reason": None,
                })
            except Exception as error:
                logger.error("Draft processing failed (%s)", type(error).__name__)
                store.transition(message["id"], "drafting", "review", reason="Draft processing failed.")
                continue

            reason = result["review_reason"]
            if not reply_window_open(message):
                reason = "The 24-hour reply window is closed for this message."
            if reason or not result["draft"]:
                store.transition(message["id"], "drafting", "review", draft=result["draft"], reason=reason)
                continue
            outbound = store.transition(message["id"], "drafting", "sending", draft=result["draft"])
            if outbound:
                await send(outbound)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        token = app.state.settings.admin_token
        if not token or not credentials or not hmac.compare_digest(
            token.encode(), credentials.credentials.encode()
        ):
            raise HTTPException(401, "A valid admin token is required.")

    @app.get("/healthz")
    def health():
        if app.state.worker.done():
            raise HTTPException(503, "The message worker is unavailable.")
        with app.state.store.connect() as db:
            db.execute("SELECT 1 FROM messages LIMIT 1").fetchone()
        return {"status": "ok", "drafting": bool(app.state.settings.openai_key),
                "whatsapp_delivery": app.state.settings.can_send}

    @app.get("/webhook", response_class=PlainTextResponse)
    def verify(request: Request):
        config = app.state.settings
        params = request.query_params
        challenge = params.get("hub.challenge")
        token = params.get("hub.verify_token", "")
        if not (
            config.verify_token and challenge and params.get("hub.mode") == "subscribe"
            and hmac.compare_digest(token.encode(), config.verify_token.encode())
        ):
            raise HTTPException(403, "Webhook verification failed.")
        return challenge

    @app.post("/webhook")
    async def webhook(request: Request):
        config = app.state.settings
        if not config.app_secret:
            raise HTTPException(503, "Webhook signing is not configured.")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                raise HTTPException(413, "Webhook payload exceeds 1 MiB.")
        actual = request.headers.get("x-hub-signature-256", "").encode()
        expected = "sha256=" + hmac.new(config.app_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(actual, expected.encode()):
            raise HTTPException(403, "Invalid webhook signature.")
        try:
            messages = list(extract_messages(json.loads(body), config.phone_id))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(400, "Invalid webhook payload.") from None
        app.state.store.enqueue(messages)
        return {"status": "accepted"}

    @app.get("/inbox", include_in_schema=False)
    def dashboard():
        return FileResponse(assets / "inbox.html", headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'",
        })

    @app.get("/inbox.js", include_in_schema=False)
    def javascript():
        return FileResponse(assets / "inbox.js", media_type="application/javascript")

    @app.get("/api/inbox", dependencies=[Depends(authorize)])
    def inbox():
        return app.state.store.inbox()

    @app.post("/api/inbox/{message_id}/approve", dependencies=[Depends(authorize)])
    async def approve(message_id: str, decision: Decision):
        if not app.state.settings.can_send:
            raise HTTPException(503, "WhatsApp delivery is not configured.")
        with app.state.store.connect() as db:
            row = db.execute("SELECT received_at FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None or not reply_window_open(row):
            raise HTTPException(409, "The reply window for this message is closed.")
        message = app.state.store.transition(message_id, "review", "sending", draft=decision.reply)
        if message is None:
            raise HTTPException(409, "This message is no longer awaiting review.")
        return await send(message)

    @app.post("/api/inbox/{message_id}/reject", dependencies=[Depends(authorize)])
    def reject(message_id: str):
        message = app.state.store.transition(message_id, "review", "rejected")
        if message is None:
            raise HTTPException(409, "This message is no longer awaiting review.")
        return {"state": message["state"]}

    return app


app = create_app()
