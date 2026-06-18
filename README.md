# Axenora WhatsApp Bot

An AI-powered WhatsApp Cloud API automation engine for conversational
commerce — built by **Kaarthik Arora** ([Axenora AI](https://axenoraai.in)).

It runs a WhatsApp business number as an autonomous sales + support agent:
multilingual intent understanding, live-catalog answers, a conversational
cart, real order placement, and human handoff — wrapped in a modular dispatch
chain with deterministic safeguards around the LLM.

It is the WhatsApp counterpart to the
[Axenora Instagram DM Bot](https://github.com/kaarthikarorasahabji/axenora-instagram-bot)
and shares the same commerce/LLM core.

> This repository is a **portfolio / reference implementation**. Brand names,
> product lines, prices, and credentials have been genericized. Bring your own
> Meta app, store, and LLM keys via `.env` (see `.env.example`).

---

## Why it's interesting (engineering highlights)

- **Modular dispatch chain.** Every inbound message flows through an explicit
  pipeline rather than a single prompt:

  ```
  webhook → dedup → record message time → debounce-enqueue
        → process combined message
        → [ clear · post-checkout · scanner/trust · complaint
            · cart · direct answer · LLM ]
        → sanitize → humanize → send → schedule follow-up
  ```

- **Debounce / message batching.** Rapid-fire messages from one user are
  buffered and processed as a single combined turn — non-blocking — so the
  bot replies to the *whole* thought, not each fragment.
- **Deterministic handlers before the LLM.** Known intents (greeting,
  complaint, scanner-trust reassurance, clear-conversation, post-checkout
  close, contextual add-to-cart confirmation) are answered without a model
  call. The LLM is the fallback, not the front door.
- **Stateful memory.** Per-user conversation memory and language memory with
  TTL, rolling turn limits, a `complaint_locked` state, and scheduled
  inactivity follow-up / auto-clear timers.
- **Anti-AI "humanizer".** A post-processing pass (`message_quality`) rewrites
  model output to sound human — varied phrasing, natural length, no
  robotic boilerplate.
- **Multi-provider LLM layer.** `unified_llm` speaks the OpenAI-compatible
  API (Groq / OpenAI) with a primary + fallback model chain.
- **Vision understanding.** Inbound images are routed to a vision model for
  product identification and contextual replies.
- **Live commerce.** Prices and availability are read from the Shopify Admin
  API at request time — the live catalog is the source of truth.
- **Cart + order lifecycle.** `cart_manager` and `order_manager` carry a
  session from browsing → cart → confirmed order, with COD / online options.
- **Production safeguards.** 24-hour messaging-window compliance, inbound
  webhook signature + sender-phone verification, PII-safe logging, and a
  runtime monitor for automation health.

---

## Architecture

### Project layout

```
app/
├── main.py                 # FastAPI app, webhook, dispatch chain
├── config.py               # Pydantic settings (env-driven)
├── models.py               # Pydantic models
├── state.py                # Shared conversation / debounce / lock state
├── handlers/
│   ├── deterministic.py    # Non-LLM intent handlers (greeting, complaint…)
│   ├── cart_handlers.py     # Cart add / remove / view flows
│   ├── order_handlers.py    # Checkout + order placement flows
│   └── message_quality.py   # Anti-AI humanizer / sanitizer
├── services/
│   ├── whatsapp.py         # WhatsApp Cloud API client
│   ├── unified_llm.py      # OpenAI-compatible LLM wrapper (Groq/OpenAI)
│   ├── groq_llm.py         # LLM prompt builders
│   ├── groq_vision.py      # Vision model for inbound images
│   ├── shopify.py          # Shopify Admin API (catalog, orders)
│   ├── cart_manager.py     # Per-session cart (Redis-backed)
│   ├── order_manager.py    # Cart → order placement
│   ├── product_kb.py       # Product knowledge base
│   ├── knowledge.py        # Shared FAQ / KB loader
│   ├── shiprocket.py       # Shipping adapter
│   ├── handoff.py          # Human-agent escalation
│   ├── runtime_monitor.py  # Automation health / status
│   ├── http_client.py      # Pooled async HTTP
│   └── google_sheets.py    # Lead / order logging
└── utils/helpers.py
```

---

## Tech stack

- **Framework**: FastAPI (Python 3.11+), Uvicorn
- **Channel**: WhatsApp Cloud API (Meta Graph API)
- **LLM**: OpenAI-compatible (Groq / OpenAI) with primary + fallback models
- **Vision**: multimodal LLM for image understanding
- **Commerce**: Shopify Admin API
- **State / cache**: Redis (graceful in-memory fallback)
- **Shipping**: Shiprocket, Delhivery adapters
- **Logging**: Google Sheets (optional)
- **Deploy**: Docker (`app_port` 7860 / 8000)

---

## Running locally

```bash
# 1. Configure
cp .env.example .env          # fill in your Meta, Shopify, and LLM keys

# 2. Install
pip install -r requirements.txt

# 3. Run
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 4. Explore the API
open http://localhost:8000/docs
```

### Webhook

Point your Meta app's WhatsApp webhook at:

```
GET/POST  https://<your-host>/webhook/whatsapp
```

Use the `WHATSAPP_VERIFY_TOKEN` from your `.env` during webhook verification.

```bash
curl -X POST http://localhost:8000/webhook/whatsapp \
  -H "Content-Type: application/json" \
  -d '{"object":"whatsapp_business_account","entry":[{"id":"WA_ID",
       "changes":[{"value":{"messages":[{"from":"910000000000",
       "text":{"body":"Do you have hair oil?"},"type":"text"}]}}]}]}'
```

> Note: the bot loads its product knowledge base and FAQ content from a local
> `data/` directory, which is intentionally **not** included in this public
> repo. Provide your own catalog/KB files (or wire up the Shopify catalog and
> FAQ API) before running against real traffic.

See `.env.example` for the full configuration surface.

---

Built by **Kaarthik Arora** · **Axenora AI** · https://axenoraai.in
