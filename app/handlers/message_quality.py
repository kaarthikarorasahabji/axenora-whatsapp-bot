"""
Message quality post-processing — humanizer, link sanitizer, debounce.

Operates on the final outbound text so the LLM system prompt stays untouched.
Ported from the Instagram bot with WhatsApp-specific adaptations.
"""

import asyncio
import logging
import random
import re
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.state import (
    _debounce_buffers,
    _debounce_generation_ids,
    _debounce_tasks,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Anti-AI humanizer — swaps overused LLM phrases
# ---------------------------------------------------------------------------

_AI_PHRASE_VARIANTS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("Should I prepare your order?", ("Want me to set this up?", "Shall I lock it in?", "Should I go ahead?")),
    ("Should I prepare your cart?", ("Should I drop the checkout link?", "Want me to share the link?")),
    ("Let me know if you have any questions.", ("Tell me if anything's unclear.", "Ping me if you want details.")),
    ("Feel free to ask", ("Just ask", "Tell me")),
    ("How can I assist you today?", ("What do you need help with?", "Tell me what you're looking for.")),
    ("I hope this helps!", ("Hope that clears it up.", "")),
    ("As an AI", ("",)),
    ("I'm an AI", ("",)),
    ("Please feel free to", ("Just", "Go ahead and")),
    ("Kindly", ("Please",)),
)


def humanize_reply_text(text: str) -> str:
    if not text:
        return text
    out = text

    for phrase, alternatives in _AI_PHRASE_VARIANTS:
        if phrase in out and alternatives:
            replacement = random.choice(alternatives)
            out = out.replace(phrase, replacement)

    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = re.sub(r"([,.;:])\s*[,.;:]+", r"\1", out)
    out = re.sub(r"^[,.;:!?\s]+", "", out)
    out = re.sub(r"\s{2,}", " ", out)

    out = re.sub(r"([\U0001F300-\U0001FAFF\U00002600-\U000027BF])\1{2,}", r"\1", out)
    out = re.sub(r"([!?])\1{2,}", r"\1\1", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = "\n".join(line.rstrip() for line in out.splitlines()).strip()
    return out


# ---------------------------------------------------------------------------
# Link sanitizer — fix known product URLs the LLM may shorten incorrectly
# ---------------------------------------------------------------------------

def sanitize_response_links(text: str) -> str:
    if not text:
        return text
    text = re.sub(
        r"(?im)^.*(?:checkout|cart|complete).*https://examplestore\.in/cart/?\s*$",
        "",
        text,
    )
    text = re.sub(r"https://examplestore\.in/cart/?(?=\s|$)", "", text)
    pro_magic_url = "https://example-store.com/products/pro-magic-50gms-and-30gms"
    text = text.replace(f"{pro_magic_url}-50gms-and-30gms", pro_magic_url)
    text = re.sub(
        r"https://examplestore\.in/products/pro-magic-cream\b",
        pro_magic_url,
        text,
    )
    text = re.sub(
        r"https://examplestore\.in/products/pro-magic(?![-\w])",
        pro_magic_url,
        text,
    )
    text = text.replace(
        "https://example-store.com/products/hydrogel-sunscreen-spf-50",
        "https://example-store.com/products/hydrogel-sunscreen-with-spf-50",
    )
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def strip_bubble_markers(text: str) -> str:
    return re.sub(r"\s*\[\[BUBBLE\]\]\s*", "\n\n", text or "").strip()


# ---------------------------------------------------------------------------
# PII masking for logs (safeguard #4)
# ---------------------------------------------------------------------------

def mask_pii(text: str) -> str:
    out = re.sub(r"\b\d{10}\b", "****", text)
    out = re.sub(r"\+91\s*\d{10}", "+91****", out)
    out = re.sub(r"\b\d{6}\b", "***", out)
    out = re.sub(r"\b[\w.+-]+@[\w.-]+\.\w+\b", "***@***.com", out)
    return out


# ---------------------------------------------------------------------------
# Human-like reply delays (shorter for WhatsApp — no "seen" indicator)
# ---------------------------------------------------------------------------

def random_delay_seconds(min_seconds: int, max_seconds: int) -> int:
    low = max(0, int(min_seconds))
    high = max(low, int(max_seconds))
    return random.randint(low, high)


def reply_delay_for_text(text: str, part_count: int = 1, *, fast_mode: bool = False) -> int:
    if fast_mode:
        return random_delay_seconds(
            settings.HUMAN_REPLY_FAST_MIN_SECONDS,
            settings.HUMAN_REPLY_FAST_MAX_SECONDS,
        )

    min_delay = settings.HUMAN_REPLY_DELAY_MIN_SECONDS
    max_delay = settings.HUMAN_REPLY_DELAY_MAX_SECONDS
    length = len((text or "").strip())
    if max_delay <= min_delay:
        return max(0, int(min_delay))

    length_ratio = min(1.0, length / 900)
    part_ratio = min(1.0, max(0, part_count - 1) / 2)
    ratio = max(length_ratio, part_ratio)
    base = min_delay + round((max_delay - min_delay) * ratio)
    jitter = random.randint(-5, 5)
    return max(min_delay, min(max_delay, base + jitter))


# ---------------------------------------------------------------------------
# Debounce — combine rapid-fire bubbles into one message
# (safeguard #7: webhook returns 200 immediately, processing in background)
# ---------------------------------------------------------------------------

def classify_debounce_delay(message_text: str) -> float:
    from app.handlers.deterministic import is_complaint_message, is_scanner_trust_message, normalize_user_text
    text = normalize_user_text(message_text)
    if is_complaint_message(message_text):
        return settings.DEBOUNCE_URGENT_SECONDS
    if is_scanner_trust_message(message_text):
        return settings.DEBOUNCE_URGENT_SECONDS
    cart_signals = (
        "add", "cart", "checkout", "buy", "order", "remove",
        "payment", "pay", "upi",
    )
    if any(w in text for w in cart_signals):
        return settings.DEBOUNCE_CART_SECONDS
    return settings.DEBOUNCE_NORMAL_SECONDS


async def debounce_enqueue(
    user_id: str,
    message_text: str,
    timestamp: str,
    contact_name: str,
    image_url: Optional[str],
    image_caption: str,
    process_callback,
):
    _debounce_buffers[user_id].append({
        "message": message_text,
        "timestamp": timestamp,
        "contact_name": contact_name,
        "image_url": image_url,
        "image_caption": image_caption,
    })

    old_task = _debounce_tasks.get(user_id)
    if old_task and not old_task.done():
        old_task.cancel()

    delay = min(
        classify_debounce_delay(m["message"])
        for m in _debounce_buffers[user_id]
    )

    _debounce_generation_ids[user_id] += 1
    gen_id = _debounce_generation_ids[user_id]

    async def _fire():
        await asyncio.sleep(delay)
        if _debounce_generation_ids[user_id] != gen_id:
            return
        msgs = _debounce_buffers.pop(user_id, [])
        if not msgs:
            return
        combined_text = "\n".join(m["message"] for m in msgs if m["message"])
        last = msgs[-1]
        any_image = next((m["image_url"] for m in msgs if m.get("image_url")), None)
        any_caption = next((m["image_caption"] for m in msgs if m.get("image_caption")), "")
        logger.info(
            "Debounce fire for %s: %d msgs combined (delay=%.1fs)",
            user_id, len(msgs), delay,
        )
        await process_callback(
            from_number=user_id,
            message=combined_text,
            timestamp=last["timestamp"],
            contact_name=last["contact_name"],
            image_url=any_image,
            image_caption=any_caption,
        )

    _debounce_tasks[user_id] = asyncio.create_task(_fire())
