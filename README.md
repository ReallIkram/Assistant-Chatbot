# Assistant Chatbot

A personal WhatsApp assistant using FastAPI, LangGraph, OpenAI, and SQLite. It accepts incoming text messages through the official Meta WhatsApp Business Cloud API. It drafts replies using configured tone, shareable facts and examples, and recent history from the same sender. The approval inbox lets you edit, send, or reject a draft. Outbound messages identify the AI assistant.

## Run locally

Install Python 3.12 and [uv](https://docs.astral.sh/uv/), then run from the repository root:

```sh
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 3000 --no-access-log
```

At `/healthz`, the two capability flags indicate whether configuration is present. `/inbox` loads the approval page. To exercise signed webhooks and approvals without external services, use the test suite, which simulates both providers.

To run with credentials locally, copy `.env.example` to `.env` and fill it in before starting Uvicorn.

```sh
uv run --env-file .env --locked uvicorn app.main:app --host 127.0.0.1 --port 3000 --no-access-log
```

## Connect a WhatsApp test number

1. Create or open a Meta app with the WhatsApp product. For a first test, use the test phone number and add your own WhatsApp number as an allowed test recipient in Meta. An existing production number needs a supported WhatsApp Business onboarding path.
2. On your host, set the variables below in its secret and environment settings. Choose separate long random strings for the verifier and inbox token. Put your personal configuration in a private copy of `assistant.example.json`. The examples and facts in that file can be sent to the model provider, so include only content you have permission to use and intend to share.
3. Deploy using the Docker image below or start Uvicorn directly on the host. Confirm `GET /healthz` responds on your public HTTPS domain.
4. In Meta, set the callback URL to `https://YOUR_HOST/webhook`, use the same `WHATSAPP_VERIFY_TOKEN`, and subscribe to the account's `messages` webhook field.
5. From your approved recipient phone, send a text to the Meta test number. Open `/inbox`, load it using `ASSISTANT_ADMIN_TOKEN`, and edit or approve the draft. Confirm the reply arrives on your phone. The inbox reports when Meta accepts a message, while the phone confirms delivery.

| Variable | Purpose |
| --- | --- |
| `META_APP_SECRET` | Meta app secret used locally to verify webhook signatures |
| `WHATSAPP_VERIFY_TOKEN` | String you choose for Meta's callback verification |
| `WHATSAPP_ACCESS_TOKEN` | Token with access to send from the configured Meta number |
| `WHATSAPP_PHONE_NUMBER_ID` | Numeric phone number ID in Meta's dashboard |
| `WHATSAPP_GRAPH_VERSION` | Graph API version for your Meta app, including the initial `v` |
| `OPENAI_API_KEY` | OpenAI access for drafting |
| `OPENAI_MODEL` | Model that supports structured output in the Responses API |
| `ASSISTANT_ADMIN_TOKEN` | Token required to read messages and make decisions |
| `ASSISTANT_PROFILE` | Optional profile path. Defaults to `assistant.local.json` with the example as a fallback |
| `ASSISTANT_DB` | SQLite database path. Defaults to `data/assistant.sqlite3` |
| `ASSISTANT_MODE` | Defaults to `review`. Set to `auto` only to enable automatic replies for opted-in contacts |

The `contacts` object in your profile is keyed by WhatsApp sender ID, written as international digits without a plus sign. Each entry can have `label`, `tone`, and `auto_reply`. Keep `review` mode for your first live test. In `auto` mode, unknown contacts and messages flagged as sensitive still go to the inbox. Classification is model-based, so use review mode wherever an incorrect automatic reply would have consequences.

## Deploy with Docker

```sh
docker build -t assistant-chatbot .
docker volume create assistant-chatbot-data
docker run -d --name assistant-chatbot --restart unless-stopped \
  --env-file .env -p 127.0.0.1:3000:3000 \
  --mount type=volume,src=assistant-chatbot-data,dst=/app/data \
  assistant-chatbot
```

Terminate HTTPS at your reverse proxy and forward requests to port 3000. Configure the proxy to omit the webhook verification query string from access logs. A container hosting service can route to port 3000 directly and should mount persistent, writable storage at `/app/data`. With a private profile, mount it read-only at the path in `ASSISTANT_PROFILE` and make it readable by container UID 10001. Keep a single replica and one Uvicorn worker with this SQLite design. Back up the SQLite database securely because it contains messages and sender IDs.

Replies to inbound messages use the 24-hour WhatsApp session window. The app does not send outbound templates. If a send is interrupted or ambiguous, check your phone or Meta before responding manually. Voice, calendar and reminders, email, chat imports, and retrieval over a larger knowledge base are future extensions.

- [Meta WhatsApp Cloud API documentation](https://developers.facebook.com/docs/whatsapp/cloud-api/)
- [OpenAI Responses API documentation](https://platform.openai.com/docs/api-reference/responses)
