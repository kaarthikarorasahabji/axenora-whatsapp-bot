"""
Axenora WhatsApp Bot - FastAPI Application

Modular dispatch chain:
  webhook → dedup → record_customer_message_time → debounce_enqueue
  → process_combined_message → (clear, post-checkout, scanner, complaint,
     cart, direct answer, LLM) → sanitize → humanize → send
     → schedule_checkout_followup

Safeguards (see plan file): 24h messaging window (#2), sender-phone
verification (#3), PII-safe logs (#4), modular handlers (#5),
Shopify live price = truth (#6), non-blocking debounce (#7),
complaint_locked state (#8), scanner-trust reassures first (#9).
"""

from contextlib import suppress
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import logging
import hmac
import hashlib
import json as _json
from typing import Optional, Dict, List
from datetime import datetime
from collections import defaultdict
import time
import asyncio

from app.config import settings
from app.models import TestMessage
from app.services.whatsapp import WhatsAppClient
from app.services.unified_llm import UnifiedOpenAILLM
from app.services.groq_vision import OpenAIVisionLLM
from app.services.shopify import ShopifyClient
from app.services.async_google_sheets import AsyncGoogleSheetsClient
from app.services.http_client import http_pool
from app.services.product_kb import get_product_info_text, get_faq_answer
from app.services.runtime_monitor import AutomationRuntimeMonitor
from app.services.cart_manager import (
    INTENT_ADD_YES,
    INTENT_BULK_ADD,
    INTENT_CHECKOUT,
    INTENT_PRODUCT_SEARCH,
    INTENT_REMOVE_ITEM,
    INTENT_UPDATE_QUANTITY,
    cart_manager,
    parse_quantity_request,
)

from app.state import (
    CONVERSATION_MAX_TURNS,
    CONVERSATION_TTL,
    _seen_messages,
    _DEDUP_MAX,
    conversation_memory,
    _user_processing_locks,
)
from app.handlers.deterministic import (
    bump_complaint_count,
    clear_complaint_locked,
    coerce_language_from_message,
    conversation_wants_order_lookup,
    extract_phone_candidate,
    get_clear_conversation_reply,
    get_complaint_handoff_reply,
    get_direct_answer,
    get_remembered_user_language,
    get_scanner_trust_reply,
    is_clear_conversation_message,
    is_complaint_locked,
    is_complaint_message,
    is_contextual_add_confirmation,
    is_negative_close_message,
    is_order_tracking_message,
    is_scanner_trust_message,
    normalize_user_text,
    remember_user_language,
    set_complaint_locked,
)
from app.handlers.message_quality import (
    debounce_enqueue,
    humanize_reply_text,
    mask_pii,
    sanitize_response_links,
    strip_bubble_markers,
)
from app.handlers.cart_handlers import (
    cancel_checkout_followup,
    format_cart_checkout_reply,
    get_empty_cart_prompt,
    get_order_redirect_message,
    has_active_cart_session,
    is_contextual_product_selection,
    log_final_cart_json,
    record_customer_message_time,
    schedule_checkout_followup,
    should_try_cart_flow,
    wants_checkout_link,
)
from app.handlers.order_handlers import (
    format_order_tracking_response,
    get_order_lookup_prompt,
    get_order_not_found_message,
    handle_order_cancellation,
)


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# App init
# ---------------------------------------------------------------------------

app = FastAPI(
    title=settings.APP_NAME,
    description="Axenora WhatsApp Bot — feature parity with Instagram DM bot",
    version="3.0.0",
)

_ALLOWED_ORIGINS = [
    "https://example-store.com",
    "https://www.example-store.com",
    "https://your-store.myshopify.com",
    "https://your-faq-api.example",
    "https://your-bot.example",
]
if settings.DEBUG:
    _ALLOWED_ORIGINS += ["http://localhost:3000", "http://localhost:8000", "http://127.0.0.1:8000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

rate_limit_store: Dict[str, list] = defaultdict(list)
RATE_LIMIT_WINDOW = 60
RATE_LIMIT_MAX_REQUESTS = 100


# ---------------------------------------------------------------------------
# Service init
# ---------------------------------------------------------------------------

whatsapp_client = WhatsAppClient()
openai_llm = UnifiedOpenAILLM()
openai_vision = OpenAIVisionLLM()
shopify_client = ShopifyClient()
sheets_client = AsyncGoogleSheetsClient()
runtime_monitor = AutomationRuntimeMonitor(
    service_name=settings.APP_NAME,
    channel_name="whatsapp",
    max_events=settings.AUTOMATION_EVENT_BUFFER_SIZE,
)
runtime_cleanup_task: Optional[asyncio.Task] = None
runtime_cleanup_stop = asyncio.Event()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def check_rate_limit(ip: str) -> bool:
    now = time.time()
    rate_limit_store[ip] = [t for t in rate_limit_store[ip] if now - t < RATE_LIMIT_WINDOW]
    if len(rate_limit_store[ip]) >= RATE_LIMIT_MAX_REQUESTS:
        return False
    rate_limit_store[ip].append(now)
    return True


async def verify_webhook_signature(request: Request) -> bytes:
    body = await request.body()
    if not settings.APP_SECRET:
        return body
    sig_header = request.headers.get("X-Hub-Signature-256", "")
    if not sig_header.startswith("sha256="):
        logger.warning("Missing or malformed X-Hub-Signature-256")
        raise HTTPException(status_code=403, detail="Invalid signature")
    expected = hmac.new(settings.APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig_header[7:], expected):
        logger.warning("Webhook signature mismatch")
        raise HTTPException(status_code=403, detail="Invalid signature")
    return body


def _is_duplicate(user_id: str, msg_id: str) -> bool:
    if not msg_id:
        return False
    if msg_id in _seen_messages[user_id]:
        return True
    _seen_messages[user_id].append(msg_id)
    if len(_seen_messages[user_id]) > _DEDUP_MAX:
        _seen_messages[user_id] = _seen_messages[user_id][-_DEDUP_MAX:]
    return False


def _get_conversation(user_id: str) -> list:
    entry = conversation_memory.get(user_id)
    if not entry:
        return []
    if time.time() - entry["last_active"] > CONVERSATION_TTL:
        conversation_memory.pop(user_id, None)
        return []
    return entry.get("messages", [])


def _update_conversation(user_id: str, message: str, reply: str, has_image: bool = False) -> None:
    if user_id not in conversation_memory:
        conversation_memory[user_id] = {"messages": [], "last_active": time.time()}
    entry = conversation_memory[user_id]
    entry["last_active"] = time.time()
    entry.setdefault("messages", []).append({
        "message": message,
        "reply": reply,
        "timestamp": datetime.utcnow().isoformat(),
        "has_image": has_image,
    })
    if len(entry["messages"]) > CONVERSATION_MAX_TURNS:
        entry["messages"] = entry["messages"][-CONVERSATION_MAX_TURNS:]


def _automation_api_key_guard(x_api_key: Optional[str]) -> None:
    if settings.AUTOMATION_STATUS_API_KEY and x_api_key != settings.AUTOMATION_STATUS_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


def _record_runtime_event(*, direction, event_type, actor_id, status, summary, metadata=None) -> None:
    runtime_monitor.record_event(
        direction=direction,
        event_type=event_type,
        actor_id=actor_id,
        status=status,
        summary=summary,
        metadata=metadata,
    )


async def _send_outbound(user_id: str, text: str) -> bool:
    """Post-process and send the final reply through WhatsApp."""
    if not text:
        return False
    cleaned = sanitize_response_links(text)
    cleaned = strip_bubble_markers(cleaned)
    cleaned = humanize_reply_text(cleaned)
    if not cleaned:
        return False
    return await whatsapp_client.send_message(user_id, cleaned)


# ---------------------------------------------------------------------------
# Cart flow — uses cart_manager methods directly
# ---------------------------------------------------------------------------

async def _handle_cart_message(user_id: str, message: str, language: str) -> Optional[str]:
    """Run the cart dispatch and return a reply string, or None to fall through."""
    session = await cart_manager.get_or_create_cart_session(user_id)
    intent = cart_manager.detect_intent(message, None)

    # Checkout
    if intent == INTENT_CHECKOUT or wants_checkout_link(message):
        if not session.get("items"):
            return get_empty_cart_prompt(language)
        session = await cart_manager.hydrate_cart_session_variants(session, shopify_client=shopify_client)
        log_final_cart_json(user_id, session.get("items", []), context="checkout_intent")
        link = await cart_manager.get_branded_short_cart_link(
            session.get("items", []), shopify_client=shopify_client
        )
        if not link:
            return "I have your cart, but I can't generate the checkout link right now. Please try again in a moment."
        session["status"] = "checked_out"
        session["lastSuggestedProductId"] = None
        await cart_manager.save_session(session)
        return format_cart_checkout_reply(link, language, session.get("items"))

    # Remove
    if intent == INTENT_REMOVE_ITEM and session.get("items"):
        text = normalize_user_text(message)
        target = None
        for item in session.get("items", []):
            title = (item.get("title") or "").lower()
            if any(token in text for token in title.split() if len(token) > 3):
                target = item
                break
        if not target and len(session.get("items", [])) == 1:
            target = session["items"][0]
        if not target:
            return "Which item should I remove? Tell me the product name."
        session = await cart_manager.remove_item_from_cart(user_id, str(target.get("variantId")))
        if not session.get("items"):
            return f"Removed {target.get('title')} from your cart. Your cart is empty now."
        summary = cart_manager.format_cart_summary(session.get("items", []))
        return f"Removed {target.get('title')}.\n\n{summary}\n\nAnything else, or should I prepare the checkout link?"

    # Bulk add — "3 of night repair"
    if intent == INTENT_BULK_ADD:
        parsed = parse_quantity_request(message)
        if parsed:
            qty, phrase = parsed
            product = await cart_manager.search_product(phrase, shopify_client=shopify_client)
            if product:
                session = await cart_manager.add_item_to_cart(user_id, product, quantity=qty)
                summary = cart_manager.format_cart_summary(session.get("items", []))
                return f"Added {qty} x {product.get('title')} to your cart.\n\n{summary}\n\nWant anything else, or should I share the checkout link?"
            return f"I couldn't find '{phrase}'. Could you give the exact product name (e.g. 'Night Repair Cream')?"

    # Add-yes / contextual confirmation
    if intent == INTENT_ADD_YES or is_contextual_add_confirmation(message):
        product = cart_manager.get_cached_product(session.get("lastSuggestedProductId"))
        if not product:
            fallback = await cart_manager.search_product(message, shopify_client=shopify_client)
            if fallback:
                session["lastSuggestedProductId"] = fallback["productId"]
                session["status"] = "awaiting_add_confirmation"
                await cart_manager.save_session(session)
                return cart_manager.format_product_prompt(fallback)
            return "Tell me which product you want first, then I can add it to your cart."
        session = await cart_manager.add_item_to_cart(user_id, product, quantity=1)
        summary = cart_manager.format_cart_summary(session.get("items", []))
        return f"Added {product.get('title')} to your cart 🛒\n\n{summary}\n\nWant me to share the checkout link?"

    # Contextual product selection ("add 35g")
    if intent == INTENT_PRODUCT_SEARCH and is_contextual_product_selection(session, message):
        product = cart_manager.get_cached_product(session.get("lastSuggestedProductId"))
        if product:
            session = await cart_manager.add_item_to_cart(user_id, product, quantity=1)
            summary = cart_manager.format_cart_summary(session.get("items", []))
            return f"Added {product.get('title')} to your cart 🛒\n\n{summary}\n\nWant me to share the checkout link?"

    # Product search → suggest one
    if intent == INTENT_PRODUCT_SEARCH:
        product = await cart_manager.search_product(message, shopify_client=shopify_client)
        if product:
            session["lastSuggestedProductId"] = product["productId"]
            session["status"] = "awaiting_add_confirmation"
            await cart_manager.save_session(session)
            return cart_manager.format_product_prompt(product)

    return None


# ---------------------------------------------------------------------------
# Main dispatch chain
# ---------------------------------------------------------------------------

async def process_whatsapp_message(
    from_number: str,
    message: str,
    timestamp: str,
    contact_name: str,
    image_url: Optional[str] = None,
    image_caption: str = "",
) -> None:
    """Dispatch chain — runs in background after debounce fires."""
    clean_phone = from_number.replace("+", "")
    text = (message or image_caption or "").strip()
    if not text and not image_url:
        return

    lock = _user_processing_locks[clean_phone]
    async with lock:
        try:
            logger.info("Processing message from %s: %s", mask_pii(clean_phone), text[:80])
            conversation_history = _get_conversation(clean_phone)
            stored_language = await sheets_client.get_user_language(clean_phone)
            language = coerce_language_from_message(
                text,
                stored_language or get_remembered_user_language(clean_phone) or "english",
            )
            remember_user_language(clean_phone, language)

            response_text: Optional[str] = None
            intent_tag = "general"

            # 1. Image-only branch
            if image_url:
                await _process_image_branch(
                    clean_phone, from_number, image_url, image_caption,
                    language, conversation_history, contact_name,
                )
                return

            # 2. Clear conversation
            if is_clear_conversation_message(text):
                clear_complaint_locked(clean_phone)
                cancel_checkout_followup(clean_phone)
                await cart_manager.clear_session(clean_phone)
                response_text = get_clear_conversation_reply(language)
                intent_tag = "clear"

            # 3. Scanner / trust — BEFORE complaint (because "fake" triggers both)
            elif is_scanner_trust_message(text):
                response_text = get_scanner_trust_reply(language)
                intent_tag = "scanner_trust"

            # 4. Complaint
            elif is_complaint_message(text):
                count = bump_complaint_count(clean_phone)
                set_complaint_locked(clean_phone)
                cancel_checkout_followup(clean_phone)
                response_text = get_complaint_handoff_reply(language, escalated=count >= 2)
                intent_tag = "complaint"

            # 5. If complaint_locked, only allow clear / explicit support — skip all cart/upsell
            elif is_complaint_locked(clean_phone):
                response_text = (
                    "Our team is on this. Please message support 👉 https://wa.me/919363037776 "
                    "with your order details — they'll sort it out shortly. 🙏"
                )
                intent_tag = "complaint_locked_passthrough"

            # 6. Post-checkout close
            elif is_negative_close_message(text):
                session = await cart_manager.get_or_create_cart_session(clean_phone)
                if session.get("status") == "checked_out":
                    response_text = get_clear_conversation_reply(language)
                    intent_tag = "post_checkout_close"

            # 7. Order tracking
            if response_text is None and (
                is_order_tracking_message(text)
                or conversation_wants_order_lookup(conversation_history)
            ):
                phone_candidate = extract_phone_candidate(text) or clean_phone[-10:]
                orders = []
                if phone_candidate and len(phone_candidate) == 10:
                    orders = await shopify_client.get_orders_by_phone(phone_candidate)
                if orders:
                    response_text = format_order_tracking_response(orders, language)
                    intent_tag = "order_tracking"
                else:
                    response_text = get_order_not_found_message(language)
                    intent_tag = "order_tracking_not_found"

            # 8. Cart flow
            if response_text is None and should_try_cart_flow(clean_phone, text):
                cart_reply = await _handle_cart_message(clean_phone, text, language)
                if cart_reply:
                    response_text = cart_reply
                    intent_tag = "cart"

            # 9. Direct deterministic answer
            if response_text is None:
                direct = get_direct_answer(text)
                if direct:
                    response_text = direct
                    intent_tag = "direct"

            # 10. LLM fallback
            if response_text is None:
                llm_context: Dict = {}
                faq = get_faq_answer(text)
                kb = get_product_info_text(text)
                if faq:
                    llm_context["faq_answer"] = faq
                if kb:
                    llm_context["local_answer"] = kb
                if not faq and not kb:
                    llm_context["products"] = await shopify_client.get_products(limit=10)
                llm_result = await openai_llm.process_message(
                    message=text,
                    language=language,
                    conversation_history=conversation_history or None,
                    context=llm_context,
                )
                response_text = llm_result.get("response", "")
                intent_tag = llm_result.get("intent", "llm_fallback")
                language = llm_result.get("language", language) or language

            # Send via WhatsApp (post-processing inside _send_outbound)
            sent = False
            if response_text:
                sent = await _send_outbound(from_number, response_text)
                _record_runtime_event(
                    direction="outbound",
                    event_type="message",
                    actor_id=from_number,
                    status="sent" if sent else "error",
                    summary=mask_pii(response_text)[:500],
                    metadata={"intent": intent_tag, "language": language},
                )

            # Schedule cart follow-up (safeguards #2, #8 — handled inside)
            if intent_tag == "cart" and not is_complaint_locked(clean_phone):
                schedule_checkout_followup(clean_phone, language, _send_outbound)

            # Log + update memory
            asyncio.create_task(
                sheets_client.log_conversation(
                    phone=clean_phone,
                    language=language,
                    contact_name=contact_name,
                    message=text,
                    intent=intent_tag,
                    reply=response_text or "",
                )
            )
            _update_conversation(clean_phone, text, response_text or "", has_image=image_url is not None)

        except Exception as exc:
            logger.error("Error processing message from %s: %s", mask_pii(clean_phone), exc, exc_info=True)
            _record_runtime_event(
                direction="runtime",
                event_type="processing_error",
                actor_id=from_number,
                status="error",
                summary="Error processing WhatsApp message",
                metadata={"error": str(exc)},
            )
            with suppress(Exception):
                await whatsapp_client.send_message(
                    from_number,
                    "Sorry, something went wrong on my end. Please message support 👉 https://wa.me/919363037776 — they'll help right away. 🙏",
                )


async def _process_image_branch(
    clean_phone: str,
    from_number: str,
    image_url: str,
    image_caption: str,
    language: str,
    conversation_history: list,
    contact_name: str,
) -> None:
    """Vision branch — analyse image, generate reply via LLM, send."""
    try:
        vision = await openai_vision.analyze_image(
            image_url=image_url,
            prompt=(
                f"Customer message: {image_caption or 'Please check my skin'}. "
                "Analyse this image. If it's a skin/face photo, identify concerns "
                "(pigmentation, acne, dark spots, tanning, dullness) and recommend "
                "the best Axenora product. If it's a product or order, identify it."
            ),
        )
        analysis = vision.get("analysis", "") if vision.get("success") else ""

        is_skin = any(w in analysis.lower() for w in (
            "skin", "face", "acne", "pigment", "dark", "pore", "tan", "pimple", "spot",
        )) if analysis else False

        llm_context: Dict = {}
        if is_skin:
            creams = get_product_info_text("cream") or ""
            face_wash = get_product_info_text("face wash") or ""
            sunscreen = get_product_info_text("sunscreen") or ""
            llm_context["local_answer"] = f"SKIN CARE:\n{creams}\n\nFACE WASH:\n{face_wash}\n\nSUNSCREEN:\n{sunscreen}"
        else:
            kb = get_product_info_text(image_caption or "")
            if kb:
                llm_context["local_answer"] = kb
            else:
                llm_context["products"] = await shopify_client.get_products(limit=10)
        if analysis:
            llm_context["image_analysis"] = analysis

        llm_result = await openai_llm.process_message(
            message=image_caption or "I'm sharing an image",
            language=language,
            conversation_history=conversation_history or None,
            context=llm_context,
        )
        reply = llm_result.get("response", "") or "Thanks for the photo — I'm taking a look."
        await _send_outbound(from_number, reply)
        _record_runtime_event(
            direction="outbound",
            event_type="image",
            actor_id=from_number,
            status="sent",
            summary=mask_pii(reply)[:500],
            metadata={"intent": llm_result.get("intent"), "language": language},
        )
        _update_conversation(clean_phone, f"[Image] {image_caption or ''}", reply, has_image=True)
    except Exception as exc:
        logger.error("Image processing error for %s: %s", mask_pii(clean_phone), exc, exc_info=True)
        with suppress(Exception):
            await whatsapp_client.send_message(
                from_number,
                "Thanks for the image — our team will take a look. For urgent help: https://wa.me/919363037776 🌿",
            )


# ---------------------------------------------------------------------------
# Webhook — returns 200 immediately, debounce + processing in background
# ---------------------------------------------------------------------------

@app.get("/webhook/whatsapp")
async def verify_webhook(request: Request):
    params = dict(request.query_params)
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == settings.WHATSAPP_VERIFY_TOKEN:
        logger.info("WhatsApp webhook verified")
        return params.get("hub.challenge")
    logger.warning("Webhook verification failed: %s", params)
    raise HTTPException(status_code=403, detail="Verification failed")


@app.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    client_ip = request.client.host if request.client else "unknown"
    if not check_rate_limit(client_ip):
        logger.warning("Rate limit exceeded for %s", client_ip)
        return JSONResponse(status_code=429, content={"status": "rate_limit_exceeded"})

    raw_body = await verify_webhook_signature(request)

    try:
        body = _json.loads(raw_body)
        _record_runtime_event(
            direction="inbound",
            event_type="webhook",
            actor_id=client_ip,
            status="received",
            summary="WhatsApp webhook payload received",
            metadata={"object": body.get("object"), "entry_count": len(body.get("entry", []))},
        )

        if body.get("object") != "whatsapp_business_account":
            return JSONResponse(status_code=200, content={"status": "ignored"})

        for entry in body.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                contacts = value.get("contacts", [{}]) or [{}]
                contact_name = contacts[0].get("profile", {}).get("name", "Customer") if contacts else "Customer"

                for msg in value.get("messages", []) or []:
                    msg_type = msg.get("type", "")
                    from_number = msg.get("from", "")
                    timestamp = msg.get("timestamp", "")
                    msg_id = msg.get("id", "")

                    if _is_duplicate(from_number, msg_id):
                        continue

                    clean_phone = from_number.replace("+", "")
                    # Safeguard #2: record customer message timestamp for 24h window check
                    record_customer_message_time(clean_phone)

                    if msg_type == "text":
                        text = msg.get("text", {}).get("body", "")
                        _record_runtime_event(
                            direction="inbound",
                            event_type="message",
                            actor_id=from_number,
                            status="received",
                            summary=mask_pii(text)[:200] or "Text message received",
                            metadata={"message_id": msg_id},
                        )
                        # Safeguard #7: debounce in background — don't block webhook
                        background_tasks.add_task(
                            debounce_enqueue,
                            user_id=from_number,
                            message_text=text,
                            timestamp=timestamp,
                            contact_name=contact_name,
                            image_url=None,
                            image_caption="",
                            process_callback=process_whatsapp_message,
                        )

                    elif msg_type == "interactive":
                        inter = msg.get("interactive", {})
                        if inter.get("type") == "button_reply":
                            text = inter.get("button_reply", {}).get("title", "")
                        elif inter.get("type") == "list_reply":
                            text = inter.get("list_reply", {}).get("title", "")
                        else:
                            text = ""
                        if text:
                            background_tasks.add_task(
                                debounce_enqueue,
                                user_id=from_number,
                                message_text=text,
                                timestamp=timestamp,
                                contact_name=contact_name,
                                image_url=None,
                                image_caption="",
                                process_callback=process_whatsapp_message,
                            )

                    elif msg_type == "image":
                        image_data = msg.get("image", {})
                        image_url = image_data.get("url", "")
                        image_caption = image_data.get("caption", "")
                        full_image_url = f"{image_url}&access_token={settings.WHATSAPP_ACCESS_TOKEN}" if image_url else ""
                        _record_runtime_event(
                            direction="inbound",
                            event_type="image",
                            actor_id=from_number,
                            status="received",
                            summary=mask_pii(image_caption)[:200] or "Image received",
                            metadata={"message_id": msg_id},
                        )
                        background_tasks.add_task(
                            process_whatsapp_message,
                            from_number=from_number,
                            message="",
                            timestamp=timestamp,
                            contact_name=contact_name,
                            image_url=full_image_url,
                            image_caption=image_caption,
                        )

        return JSONResponse(status_code=200, content={"status": "received"})

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Webhook processing error: %s", exc, exc_info=True)
        return JSONResponse(status_code=200, content={"status": "error"})


# ---------------------------------------------------------------------------
# Test endpoints
# ---------------------------------------------------------------------------

@app.post("/test/message")
async def test_message(test_data: TestMessage, x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    """Run a single message through the full dispatch chain (no WhatsApp send)."""
    if settings.TEST_API_KEY and x_api_key != settings.TEST_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")

    start = time.time()
    clean_phone = (test_data.from_number or "test_user").replace("+", "")
    text = test_data.message or ""

    # Run a simplified version of the dispatch — no actual WhatsApp send.
    conversation_history = _get_conversation(clean_phone)
    language = coerce_language_from_message(
        text, get_remembered_user_language(clean_phone) or "english"
    )
    remember_user_language(clean_phone, language)
    record_customer_message_time(clean_phone)

    response_text = None
    intent = "general"

    if is_clear_conversation_message(text):
        clear_complaint_locked(clean_phone)
        await cart_manager.clear_session(clean_phone)
        response_text, intent = get_clear_conversation_reply(language), "clear"
    elif is_scanner_trust_message(text):
        response_text, intent = get_scanner_trust_reply(language), "scanner_trust"
    elif is_complaint_message(text):
        bump_complaint_count(clean_phone)
        set_complaint_locked(clean_phone)
        response_text, intent = get_complaint_handoff_reply(language, escalated=False), "complaint"
    elif is_complaint_locked(clean_phone):
        response_text = "Our team is on this. Please message support 👉 https://wa.me/919363037776 with your order details. 🙏"
        intent = "complaint_locked_passthrough"

    if response_text is None and should_try_cart_flow(clean_phone, text):
        cart_reply = await _handle_cart_message(clean_phone, text, language)
        if cart_reply:
            response_text, intent = cart_reply, "cart"

    if response_text is None:
        direct = get_direct_answer(text)
        if direct:
            response_text, intent = direct, "direct"

    if response_text is None:
        llm_result = await openai_llm.process_message(
            message=text,
            language=language,
            conversation_history=conversation_history or None,
        )
        response_text = llm_result.get("response", "")
        intent = llm_result.get("intent", "llm_fallback")
        language = llm_result.get("language", language) or language

    if response_text:
        response_text = humanize_reply_text(sanitize_response_links(strip_bubble_markers(response_text)))

    _update_conversation(clean_phone, text, response_text or "")

    return {
        "success": True,
        "response": response_text or "",
        "intent": intent,
        "language": language,
        "execution_time_ms": int((time.time() - start) * 1000),
    }


@app.post("/test/batch")
async def test_batch(messages: List[TestMessage], x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    """Test debounce: send several rapid-fire messages from the same user."""
    if settings.TEST_API_KEY and x_api_key != settings.TEST_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if not messages:
        raise HTTPException(status_code=400, detail="No messages provided")

    results = []
    user = messages[0].from_number
    for m in messages:
        r = await test_message(m, x_api_key=x_api_key)
        results.append(r)
    return {"user": user, "count": len(results), "results": results}


# ---------------------------------------------------------------------------
# Automation / monitoring endpoints (unchanged)
# ---------------------------------------------------------------------------

@app.get("/automation/status")
async def automation_status(x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    _automation_api_key_guard(x_api_key)
    runtime_monitor.prune_runtime_state(
        conversation_memory=conversation_memory,
        conversation_ttl=CONVERSATION_TTL,
        rate_limit_store=rate_limit_store,
        rate_limit_window=RATE_LIMIT_WINDOW,
    )
    provider_config = {
        "whatsapp": bool(settings.WHATSAPP_ACCESS_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID),
        "llm": bool(settings.OPENAI_API_KEY),
        "sheets": bool(settings.GOOGLE_SHEETS_ID and settings.GOOGLE_PRIVATE_KEY),
        "shopify": bool(settings.SHOPIFY_ACCESS_TOKEN),
    }
    return runtime_monitor.build_status(
        provider_config=provider_config,
        conversation_memory=conversation_memory,
        rate_limit_store=rate_limit_store,
    )


@app.get("/automation/events")
async def automation_events(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    limit: int = 20,
):
    _automation_api_key_guard(x_api_key)
    return {"events": runtime_monitor.list_events(limit=max(1, min(limit, 100)))}


@app.get("/automation/conversations")
async def automation_conversations(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    limit: int = 20,
):
    _automation_api_key_guard(x_api_key)
    return {
        "conversations": runtime_monitor.list_conversations(
            conversation_memory,
            limit=max(1, min(limit, 100)),
        )
    }


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": settings.APP_NAME,
        "timestamp": datetime.utcnow().isoformat(),
        "version": "3.0.0",
    }


@app.get("/ready")
async def ready_check():
    return {"status": "ready", "service": settings.APP_NAME, "timestamp": datetime.utcnow().isoformat()}


@app.get("/")
async def root():
    return {
        "message": "Axenora WhatsApp Bot v3.0",
        "docs": "/docs",
        "health": "/health",
        "webhook": "/webhook/whatsapp",
        "test": "/test/message",
    }


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def startup_event():
    logger.info("Axenora WhatsApp Bot v3.0 starting up — feature parity build")
    _record_runtime_event(
        direction="runtime",
        event_type="startup",
        actor_id=None,
        status="ok",
        summary="WhatsApp service started",
    )

    async def _cleanup_loop():
        while not runtime_cleanup_stop.is_set():
            runtime_monitor.prune_runtime_state(
                conversation_memory=conversation_memory,
                conversation_ttl=CONVERSATION_TTL,
                rate_limit_store=rate_limit_store,
                rate_limit_window=RATE_LIMIT_WINDOW,
            )
            try:
                await asyncio.wait_for(
                    runtime_cleanup_stop.wait(),
                    timeout=max(5, settings.AUTOMATION_CLEANUP_INTERVAL_SECONDS),
                )
            except asyncio.TimeoutError:
                continue

    global runtime_cleanup_task
    if runtime_cleanup_task is None or runtime_cleanup_task.done():
        runtime_cleanup_stop.clear()
        runtime_cleanup_task = asyncio.create_task(_cleanup_loop())


@app.on_event("shutdown")
async def shutdown_event():
    logger.info("Shutting down...")
    _record_runtime_event(
        direction="runtime",
        event_type="shutdown",
        actor_id=None,
        status="ok",
        summary="WhatsApp service shutting down",
    )
    runtime_cleanup_stop.set()
    global runtime_cleanup_task
    if runtime_cleanup_task is not None:
        runtime_cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await runtime_cleanup_task
    await http_pool.close()
