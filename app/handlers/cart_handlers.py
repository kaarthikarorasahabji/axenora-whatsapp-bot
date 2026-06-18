"""
Cart flow handlers — add/remove/update/checkout link.

Safeguard #6: Shopify live price cache = source of truth for cart totals.
Safeguard #8: Suppress checkout reminders when complaint_locked.
Safeguard #2: Follow-ups only within 24h customer service window.
"""

import asyncio
import json as _json
import logging
import random
import time
from typing import Any, Callable, Dict, List, Optional

from app.config import settings
from app.handlers.deterministic import (
    is_complaint_locked,
    is_contextual_add_confirmation,
    is_order_tracking_message,
    normalize_user_text,
)
from app.handlers.message_quality import mask_pii
from app.services.cart_manager import (
    INTENT_ADD_MORE,
    INTENT_ADD_NO,
    INTENT_ADD_YES,
    INTENT_BULK_ADD,
    INTENT_CHECKOUT,
    INTENT_PRICE_OBJECTION,
    INTENT_PRODUCT_SEARCH,
    INTENT_REMOVE_ITEM,
    INTENT_SHOW_BENEFITS,
    INTENT_UPDATE_QUANTITY,
    cart_manager,
    is_explicit_cart_product_request,
    is_price_objection_text,
)
from app.state import (
    CHECKOUT_FOLLOWUP_DELAY_SECONDS,
    CONVERSATION_TTL,
    INACTIVITY_CLEAR_DELAY_SECONDS,
    INACTIVITY_FOLLOWUP_DELAY_SECONDS,
    WHATSAPP_24H_WINDOW,
    _checkout_followup_tasks,
    _last_customer_message_ts,
    conversation_memory,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Cart session helpers
# ---------------------------------------------------------------------------

def has_active_cart_session(user_id: str) -> bool:
    session = getattr(cart_manager, "_sessions", {}).get(user_id) or {}
    return session.get("status") in {
        "awaiting_add_confirmation",
        "upsell",
        "ready_to_checkout",
    }


def should_try_cart_flow(user_id: str, message: str) -> bool:
    if is_order_tracking_message(message):
        return False
    if is_generic_order_request(message):
        return True
    if is_exact_cart_replacement_request(message):
        return True
    intent = cart_manager.detect_intent(message, None)
    if is_product_advice_question(message):
        return False
    if intent in {INTENT_CHECKOUT, INTENT_REMOVE_ITEM, INTENT_UPDATE_QUANTITY, INTENT_BULK_ADD}:
        return True
    if has_active_cart_session(user_id) and intent in {
        INTENT_ADD_YES, INTENT_ADD_NO, INTENT_SHOW_BENEFITS, INTENT_ADD_MORE,
    }:
        return True
    if has_active_cart_session(user_id) and intent == INTENT_PRODUCT_SEARCH:
        session = getattr(cart_manager, "_sessions", {}).get(user_id) or {}
        if is_contextual_product_selection(session, message):
            return True
    if (
        intent == INTENT_PRODUCT_SEARCH
        and is_explicit_cart_product_request(message)
        and not is_broad_product_topic(message)
    ):
        return True
    return False


def is_product_advice_question(message: str) -> bool:
    text = normalize_user_text(message)
    advice_signals = (
        "which", "what should", "recommend", "suggest", "best for",
        "good for", "compare", "vs", "difference", "suitable",
        "skin type", "oily skin", "dry skin", "combination",
        "how to use", "how to apply", "when to use", "how often",
    )
    return any(signal in text for signal in advice_signals)


def is_broad_product_topic(message: str) -> bool:
    text = normalize_user_text(message)
    broad_terms = (
        "cream", "face", "skin", "hair", "body", "lip",
        "glow", "dark", "pimple", "acne", "tan", "sunburn",
        "oil", "lotion", "moisturizer", "serum", "cleanser",
    )
    words = text.split()
    return len(words) <= 3 and any(t in text for t in broad_terms) and not any(
        brand in text for brand in ("night repair", "magic cream", "brightening", "hydrogel")
    )


def is_generic_order_request(message: str) -> bool:
    text = normalize_user_text(message)
    return text in {
        "i want to order", "i want order", "order karna hai", "order chahiye",
        "order place", "place order", "i want to buy", "buy",
    }


def is_exact_cart_replacement_request(message: str) -> bool:
    text = normalize_user_text(message)
    return any(
        phrase in text
        for phrase in (
            "replace with", "change to", "swap to", "switch to",
            "instead of", "change my order to",
        )
    )


def is_contextual_product_selection(session: Dict, message: str) -> bool:
    if session.get("status") != "awaiting_add_confirmation":
        return False
    last_product = session.get("lastSuggestedProductTitle", "")
    if not last_product:
        return False
    text = normalize_user_text(message)
    return any(
        w in text for w in last_product.lower().split()
        if len(w) > 3
    )


def wants_checkout_link(message: str) -> bool:
    text = normalize_user_text(message)
    return any(
        phrase in text
        for phrase in (
            "checkout", "check out", "checkuot", "final link",
            "checkout link", "cart link", "payment link", "provide link", "send link",
        )
    )


# ---------------------------------------------------------------------------
# Cart logging (PII-safe, safeguard #4)
# ---------------------------------------------------------------------------

def log_final_cart_json(user_id: str, items: List[Dict], context: str) -> None:
    try:
        snapshot = [
            {
                "productId": item.get("productId"),
                "variantId": item.get("variantId"),
                "title": item.get("title"),
                "quantity": int(item.get("quantity", 1) or 1),
                "price": float(item.get("price") or 0),
            }
            for item in (items or [])
        ]
        subtotal = sum(s["price"] * s["quantity"] for s in snapshot)
        logger.info(
            "final_cart_snapshot context=%s user=%s items=%s payload=%s",
            context,
            mask_pii(user_id),
            len(snapshot),
            _json.dumps({"items": snapshot, "subtotal": subtotal}, ensure_ascii=False),
        )
    except Exception:
        logger.debug("Failed to log final cart snapshot for %s", mask_pii(user_id), exc_info=True)


# ---------------------------------------------------------------------------
# Checkout reply formatting
# ---------------------------------------------------------------------------

def format_cart_checkout_reply(
    link: str,
    language: Optional[str],
    items: Optional[List[Dict]] = None,
) -> str:
    breakdown = ""
    if items:
        try:
            breakdown = cart_manager.format_cart_summary(items) + "\n\n"
        except Exception:
            breakdown = ""
    lang = (language or "english").lower()
    messages = {
        "hindi": (
            f"Aapka cart taiyaar hai ✨ Yahaan se secure prepaid checkout complete kar dijiye:\n{link}\n"
            "Free delivery aur 30-day money-back guarantee. Results consistent use se 7 days mein dikhne lagte hain."
        ),
        "tamil": (
            f"Ungal cart ready ✨ Inge secure prepaid checkout complete pannunga:\n{link}\n"
            "Free delivery, 30-day money-back guarantee. Consistent use-la results 7 days-la dikhirum."
        ),
        "telugu": (
            f"Mee cart ready ✨ Ikkada nundi secure prepaid checkout complete cheyandi:\n{link}\n"
            "Free delivery, 30-day money-back guarantee. Consistent use tho results 7 days lo kanipistundi."
        ),
        "malayalam": (
            f"Ningalude cart ready ✨ Ivide ninnu secure prepaid checkout complete cheyyu:\n{link}\n"
            "Free delivery, 30-day money-back guarantee. Consistent use kondu results 7 days kondu kaanaam."
        ),
        "kannada": (
            f"Nimma cart ready ✨ Illinda secure prepaid checkout complete maadi:\n{link}\n"
            "Free delivery, 30-day money-back guarantee. Consistent use inda results 7 days alli kaanutte."
        ),
    }
    return breakdown + messages.get(
        lang,
        (
            f"Your cart is ready ✨ Complete your secure prepaid checkout here:\n{link}\n"
            "Free delivery and 30-day money-back guarantee. Results start showing in 7 days with consistent use."
        ),
    )


def get_empty_cart_prompt(language: Optional[str]) -> str:
    lang = (language or "english").lower()
    messages = {
        "hindi": "Sir/ma'am, abhi aapke cart mein kuch nahi hai. Bataiye kaunsa product chahiye — main yahin se cart mein add kar dungi aur checkout link bhej dungi ✨",
        "tamil": "Sir/ma'am, ungal cart-la ippo onnum illa. Yenna product venum-nu solunga — naan inge irundhe cart-la add panniduren, aprm checkout link share panniduren ✨",
        "telugu": "Sir/ma'am, mee cart lo ippudu emi ledu. Em product kavalo cheppandi — nenu ikkade cart lo add chesi, checkout link pamputaa ✨",
        "malayalam": "Sir/ma'am, ningalude cart-il ippol onnumilla. Ethu product venam-ennu paranjaa naan ivide cart-il add cheythu, checkout link ayachu tarum ✨",
        "kannada": "Sir/ma'am, nimma cart-alli eega enuu ilav. Yaava product beku-anta heli — naanu illi cart-ge add maadi, checkout link kalisutteene ✨",
    }
    return messages.get(
        lang,
        "Sir/ma'am, your cart is empty right now. Tell me which product you'd like — I'll add it for you and share the checkout link ✨",
    )


def get_price_objection_reply(language: Optional[str]) -> str:
    lang = (language or "english").lower()
    messages = {
        "hindi": (
            "Sir/ma'am, samajh sakti hoon — par ye offer price already MRP se kaafi kam hai, "
            "aur Night Repair Cream par 30 din ki money-back guarantee hai, toh zero risk. "
            "7 din mein results dikhne shuru hote hain. Cart mein add kar doon? 🛒"
        ),
        "tamil": (
            "Sir/ma'am, puriyuthu — aanaa idhu offer price already MRP ku kuraivu, "
            "30 naal money-back guarantee irukku, so zero risk. 7 naal la results varum. "
            "Cart la add panniduvenaa? 🛒"
        ),
        "telugu": (
            "Sir/ma'am, ardham aindi — kaani idi offer price already MRP kanna takkuva, "
            "30 rojula money-back guarantee undi, kaabatti zero risk. 7 rojullo results vastayi. "
            "Cart lo add cheyamantara? 🛒"
        ),
    }
    return messages.get(
        lang,
        "Sir/ma'am, I hear you — but the offer price is already much lower than MRP, "
        "and Night Repair Cream comes with a 30-day money-back guarantee, so there's zero risk. "
        "Results typically start showing in 7 days with consistent use. Shall I add it to your cart? 🛒",
    )


def get_order_redirect_message(language: Optional[str] = None) -> str:
    website_url = settings.WEBSITE_URL.rstrip("/")
    messages = {
        "hindi": (
            f"Bilkul, order yahin se place kar sakte hain: {website_url} ✨ "
            "Product choose karke secure prepaid checkout complete kar dijiye. "
            "Consistent use se results 7 days mein start dikhne lagte hain. "
            "Order place hone ke baad tracking ke liye order number ya phone number yahan share kar sakte hain."
        ),
        "malayalam": (
            f"Theerchayaayum, ivide ninnu order cheyyam: {website_url} ✨ "
            "Product select cheythu secure prepaid checkout complete cheyyoo. "
            "Consistent use kondu results 7 days-il start aakum. "
            "Order kazhinju tracking venamengil order number or phone number ivide share cheyyam."
        ),
    }
    return messages.get(
        (language or "english").lower(),
        (
            f"Sure, you can place your order here: {website_url} ✨ "
            "Choose your product and complete the secure prepaid checkout. "
            "Results typically start showing in 7 days with consistent use. "
            "After ordering, share your order number or phone number here for tracking."
        ),
    )


# ---------------------------------------------------------------------------
# Checkout followup (safeguard #2: 24h window, #8: complaint_locked check)
# ---------------------------------------------------------------------------

def _is_within_24h_window(user_id: str) -> bool:
    ts = _last_customer_message_ts.get(user_id)
    if not ts:
        return False
    return (time.time() - ts) < WHATSAPP_24H_WINDOW


def record_customer_message_time(user_id: str) -> None:
    _last_customer_message_ts[user_id] = time.time()


def cancel_checkout_followup(user_id: str) -> None:
    task = _checkout_followup_tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()


def schedule_checkout_followup(
    user_id: str,
    language: Optional[str],
    send_fn: Callable,
) -> None:
    if CHECKOUT_FOLLOWUP_DELAY_SECONDS <= 0:
        return
    if is_complaint_locked(user_id):
        return
    if not _is_within_24h_window(user_id):
        return
    cancel_checkout_followup(user_id)
    started_at = time.time()
    _checkout_followup_tasks[user_id] = asyncio.create_task(
        _send_checkout_followup_after_delay(user_id, language or "english", started_at, send_fn)
    )


async def _send_checkout_followup_after_delay(
    user_id: str,
    language: str,
    started_at: float,
    send_fn: Callable,
) -> None:
    try:
        await asyncio.sleep(INACTIVITY_FOLLOWUP_DELAY_SECONDS)
        if is_complaint_locked(user_id):
            return
        if not _is_within_24h_window(user_id):
            return
        entry = conversation_memory.get(user_id)
        if entry and entry.get("last_active", 0) > started_at + 5:
            return
        session = await cart_manager.get_or_create_cart_session(user_id)
        if session.get("inactivityFollowupSent"):
            return
        active_statuses = {"ready_to_checkout", "checked_out", "upsell", "upsell_benefits", "awaiting_add_confirmation"}
        if session.get("status") not in active_statuses:
            return
        if not session.get("items") and session.get("status") != "checked_out":
            return
        session["inactivityFollowupSent"] = True
        await cart_manager.save_session(session)
        message = get_checkout_followup_reply(language, user_id=user_id, session=session)
        await send_fn(user_id, message)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Checkout follow-up failed for %s: %s", mask_pii(user_id), exc)
    finally:
        _checkout_followup_tasks.pop(user_id, None)


def get_checkout_followup_reply(
    language: Optional[str],
    *,
    user_id: Optional[str] = None,
    session: Optional[Dict] = None,
) -> str:
    lang = (language or "english").lower()
    status = (session or {}).get("status") if session else None
    item_count = len((session or {}).get("items") or []) if session else 0
    items = (session or {}).get("items") or []
    top_title = items[0].get("title") if items else None

    def pick(*candidates: str) -> str:
        cleaned = [c for c in candidates if c]
        return random.choice(cleaned) if cleaned else ""

    if status == "checked_out":
        if lang == "malayalam":
            return pick(
                "Ningalude link open aayilla enkil onnu parayane 🙏 Njan ividundu.",
                "Payment page open aayo? Enthenkilum issue undengil parayu 😊",
            )
        if lang == "hindi":
            return pick(
                "Aapka payment page khula? Koi dikkat ho to bata dijiye 🙏",
                "Bas check kar rahi hoon — link kaam kiya na?",
            )
        return pick(
            "Did the payment page open ok? Tell me if anything is stuck 🙏",
            "Just checking — let me know if the link did not load for you.",
        )

    if status in {"ready_to_checkout", "upsell", "upsell_benefits"} and item_count:
        if lang == "malayalam":
            return pick(
                f"Cart{(' — ' + top_title) if top_title else ''} ready aanu 🙂 Checkout link venamengil parayu.",
                "Cart il item undu — order place cheyyan link venamo?",
            )
        if lang == "hindi":
            return pick(
                f"Aapka cart{(' — ' + top_title) if top_title else ''} ready hai 🙂 Checkout link bhej dun?",
                "Cart mein item hai — order place karne ke liye link chahiye?",
            )
        product_hint = f" ({top_title})" if top_title else ""
        return pick(
            f"Your cart{product_hint} is ready 🙂 Want me to share the checkout link?",
            "Cart's got your item — should I drop the secure checkout link?",
        )

    if status == "awaiting_add_confirmation":
        if lang == "malayalam":
            return pick("Athu add cheyyano venda? Ningalude reply nokunnu 🙂")
        if lang == "hindi":
            return pick("Use add karu kya? Aap bolo 🙂")
        return pick("Should I add that one? Just say the word 🙂")

    if lang == "malayalam":
        return "Enthenkilum venamengil parayane 😊"
    if lang == "hindi":
        return "Koi help chahiye to batao 😊"
    return "Here whenever you need me 😊"
