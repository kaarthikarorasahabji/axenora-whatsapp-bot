"""
Deterministic message handlers — bypass LLM for known intents.

Complaint, scanner/trust, greeting, clear-conversation, post-checkout
close, contextual add confirmation, language tracking, and direct
answers. Ported from the Instagram bot with WhatsApp-specific adaptations.
"""

import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from app.config import settings
from app.state import (
    CONVERSATION_TTL,
    conversation_language_memory,
    conversation_memory,
)


# ---------------------------------------------------------------------------
# Text normalization
# ---------------------------------------------------------------------------

def normalize_user_text(message: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (message or "").lower())).strip()


# ---------------------------------------------------------------------------
# Language helpers
# ---------------------------------------------------------------------------

def language_from_script(message: str) -> Optional[str]:
    if not message:
        return None
    script_ranges = [
        ("malayalam", r"[ഀ-ൿ]"),
        ("tamil", r"[஀-௿]"),
        ("telugu", r"[ఀ-౿]"),
        ("kannada", r"[ಀ-೿]"),
        ("hindi", r"[ऀ-ॿ]"),
    ]
    for language, pattern in script_ranges:
        if re.search(pattern, message):
            return language
    return None


def coerce_language_from_message(message: str, detected_language: Optional[str]) -> str:
    return language_from_script(message) or detected_language or "english"


def remember_user_language(user_id: str, language: Optional[str]) -> None:
    if not language:
        return
    normalized = language.lower()
    if normalized in {"unknown", "general"}:
        return
    conversation_language_memory[user_id] = {
        "language": normalized,
        "last_active": time.time(),
    }


def get_remembered_user_language(user_id: str) -> Optional[str]:
    entry = conversation_language_memory.get(user_id)
    if not entry:
        return None
    if time.time() - entry["last_active"] > CONVERSATION_TTL:
        conversation_language_memory.pop(user_id, None)
        return None
    return entry.get("language")


# ---------------------------------------------------------------------------
# Complaint detection & handoff (safeguard #8: locks user into support mode)
# ---------------------------------------------------------------------------

_COMPLAINT_TRIGGERS = (
    "complaint", "complain", "complaining",
    "refund", "return", "exchange",
    "damaged", "broken", "leaked", "leaking", "spoiled", "expired",
    "fake", "duplicate", "wrong product", "wrong item", "wrong order",
    "not working", "doesn't work", "did not work", "didnt work", "no result", "no results",
    "side effect", "side effects", "rash", "allergy", "burning", "itching",
    "scam", "cheat", "cheated", "fraud",
    "talk to human", "talk to person", "talk to team", "human support", "real person", "customer care",
    "speak to someone", "speak to team",
    "issue with", "problem with", "concern", "grievance",
    "video proof", "send me video", "show me video", "share video",
    "send video", "send a video", "want video", "need video",
    "live video", "video call", "video evidence", "real video",
    "support", "support team", "need support", "want support",
    "call me", "call back", "callback",
    # Malayalam (manglish)
    "paraathi", "parathi", "praathi",
    "problem und", "kuzhappam", "kuzhappamundu", "kuzhappam und",
    "pana tirich", "panam tirich", "panam thirich", "money back",
    "result illa", "result kittiyilla", "kittiyilla", "fala illa",
    "thettu", "thetayi", "thettayi",
    "manushyan", "manushyane", "team aano", "team aaranu", "ai aano",
    # Malayalam native
    "പരാതി", "പ്രശ്നം", "പണം തിരികെ",
)


def is_complaint_message(message: str) -> bool:
    text = normalize_user_text(message)
    raw = (message or "").lower()
    return any(trigger in text or trigger in raw for trigger in _COMPLAINT_TRIGGERS)


def bump_complaint_count(user_id: str) -> int:
    entry = conversation_memory.get(user_id)
    if entry is None:
        conversation_memory[user_id] = {
            "messages": [],
            "last_active": time.time(),
            "ttl": CONVERSATION_TTL,
        }
        entry = conversation_memory[user_id]
    count = int(entry.get("complaint_count") or 0) + 1
    entry["complaint_count"] = count
    return count


def set_complaint_locked(user_id: str) -> None:
    entry = conversation_memory.get(user_id)
    if entry is None:
        conversation_memory[user_id] = {
            "messages": [],
            "last_active": time.time(),
            "ttl": CONVERSATION_TTL,
        }
        entry = conversation_memory[user_id]
    entry["complaint_locked"] = True


def is_complaint_locked(user_id: str) -> bool:
    entry = conversation_memory.get(user_id)
    return bool(entry and entry.get("complaint_locked"))


def clear_complaint_locked(user_id: str) -> None:
    entry = conversation_memory.get(user_id)
    if entry:
        entry.pop("complaint_locked", None)
        entry.pop("complaint_count", None)


def get_complaint_handoff_reply(language: Optional[str], escalated: bool) -> str:
    lang = (language or "english").lower()
    if escalated:
        replies = {
            "malayalam": (
                "Ennod kshama parayam — ee issue serious aanu 🙏\n\n"
                "Njan ippo thanne team-ne notify cheyyam. Daya cheythu ningalude "
                "orderum issue um WhatsApp-il ayachu tharu 👉 https://wa.me/919363037776 "
                "— team minutes inakam reply cheyyum."
            ),
            "hindi": (
                "Maaf kijiye, isse hum priority par dekhenge 🙏\n\n"
                "Main team ko abhi alert kar rahi hoon. Aap apna order number aur "
                "issue WhatsApp par bhej dijiye 👉 https://wa.me/919363037776 "
                "— team turant respond karegi."
            ),
        }
        return replies.get(lang, (
            "I'm really sorry — I'm flagging this for our team right now 🙏\n\n"
            "Please send your order details and issue to our support 👉 "
            "https://wa.me/919363037776 — the team will reply within minutes."
        ))

    replies = {
        "malayalam": (
            "Ee issue-nu njan ningale team-maayi connect cheyaam 🙏\n\n"
            "WhatsApp-il message cheyyu 👉 https://wa.me/919363037776 "
            "— team ningalude koode direct work cheyyum, problem urgent aayi solve cheyyum."
        ),
        "hindi": (
            "Is baat ke liye main aapko team se connect karwa deti hoon 🙏\n\n"
            "WhatsApp par message kar dijiye 👉 https://wa.me/919363037776 "
            "— team aapse direct baat karke jaldi solve karegi."
        ),
    }
    return replies.get(lang, (
        "Sorry to hear this — let me connect you with our team 🙏\n\n"
        "Please message our support 👉 https://wa.me/919363037776 with your "
        "order details. The team will sort this out shortly."
    ))


# ---------------------------------------------------------------------------
# Scanner / trust / UPI queries (safeguard #9: reassure first, website
# verification second, wa.me fallback third)
# ---------------------------------------------------------------------------

_SCANNER_TRUST_TRIGGERS = (
    "scanner", "qr code", "qr scan", "qr payment", "qr",
    "upi id", "upi address", "send upi", "upi link",
    "gpay", "google pay", "phonepe", "phone pe", "paytm",
    "is this real", "is this fake", "fake account", "real account",
    "official account", "are you official", "are you real", "real or fake",
    "i ordered before", "earlier i ordered", "last time i ordered",
    "bulk order", "previously ordered",
    "no website", "without website", "scanner only", "scanner aayi",
    "directly pay", "direct payment",
    # Hindi/Hinglish
    "scanner do", "qr do", "qr bhejo", "qr send karo",
    "upi de do", "upi bhejo", "upi number",
    "asli account", "nakli account", "fake hai kya",
    "pehle scanner se", "pehle scan kar",
    # Malayalam (manglish + native)
    "scanner tharu", "scanner ayachu", "scanner ayachu tharu",
    "qr tharu", "upi tharu", "upi number tharu",
    "ithu fake aano", "fake aano", "real aano", "official aano",
    "ye fake", "scanner illa", "scanner kittiyilla",
    "സ്കാനർ", "ക്യൂആർ",
)


def is_scanner_trust_message(message: str) -> bool:
    text = normalize_user_text(message)
    raw = (message or "").lower()
    return any(trigger in text for trigger in _SCANNER_TRUST_TRIGGERS) or \
           any(trigger in raw for trigger in _SCANNER_TRUST_TRIGGERS)


def get_scanner_trust_reply(language: Optional[str]) -> str:
    lang = (language or "english").lower()
    replies = {
        "malayalam": (
            "Yes 🙂 Ithu Axenora-inde official WhatsApp aanu — fake alla. "
            "Munpu njangalude koode order cheythittund engil thanks 🙏\n\n"
            "Ippol ella orderum systematic aayi store cheyyaan vendi njangal "
            "ella users-um website-il ninnu order cheyyaan request cheyyunnu "
            "(https://example-store.com). Athil UPI / GPay / PhonePe / Paytm / "
            "cards ellam prepaid aayi work cheyyum, order automatically record "
            "aakum, instant receipt undakum, 30-day money-back guarantee koodi "
            "undu — ningalkku full protection kittum.\n\n"
            "Enthenkilum doubt undengil support-il message cheyyu 👉 "
            "https://wa.me/919363037776 — team neraathe assist cheyyum. 🙏"
        ),
        "hindi": (
            "Haan ji 🙂 Yeh Axenora ka official WhatsApp hai — fake nahi. "
            "Pehle aap humse order kar chuke ho to shukriya 🙏\n\n"
            "Ab har order ko systematic tarike se record karne ke liye hum sab "
            "users se website (https://example-store.com) se hi order karne ka "
            "request kar rahe hain. Wahaan prepaid UPI / GPay / PhonePe / Paytm / "
            "cards sab chalti hai, order automatic record ho jaata hai, instant "
            "receipt milti hai, aur 30-day money-back guarantee bhi hai — aap "
            "fully protected ho.\n\n"
            "Koi bhi doubt ho to support par message kar dijiye 👉 "
            "https://wa.me/919363037776 — team direct assist karegi. 🙏"
        ),
    }
    return replies.get(lang, (
        "Yes 🙂 This is the official Axenora WhatsApp — not a fake account. "
        "Thanks for shopping with us earlier 🙏\n\n"
        "To keep every order recorded systematically, we now request all customers "
        "to place their order through our website (https://example-store.com). "
        "It accepts UPI, GPay, PhonePe, Paytm and cards as prepaid, the order is "
        "automatically logged, you get an instant receipt, and there's a 30-day "
        "money-back guarantee — so you're fully protected.\n\n"
        "If anything is unclear, message our support 👉 "
        "https://wa.me/919363037776 — the team will assist you. 🙏"
    ))


# ---------------------------------------------------------------------------
# Clear conversation
# ---------------------------------------------------------------------------

def is_clear_conversation_message(message: str) -> bool:
    text = normalize_user_text(message)
    return text in {
        "bye", "goodbye", "bye bye", "ok bye", "okay bye",
        "thanks", "thank", "thankyou", "thank you",
        "ok thanks", "okay thanks", "thanks a lot", "thank you so much",
        "thanks bye", "thank you bye",
        "i want nothing", "nothing", "nothing else",
        "no thanks bye", "stop", "clear", "clear cart", "clear my cart",
    }


def get_clear_conversation_reply(language: Optional[str]) -> str:
    messages = {
        "hindi": [
            "Aapka din shubh ho 😊 Kabhi bhi help chahiye ho toh message kar dijiye.",
            "Theek hai 😊 Have a great day. Help chahiye ho toh kabhi bhi message karna.",
        ],
        "tamil": [
            "Have a great day 😊 Edhavadhu help venumna anytime message pannunga.",
            "Seri 😊 Nalla day irukkattum. Help venumna message pannunga.",
        ],
        "malayalam": [
            "Nalla oru divasam aakatte 😊 Enth help venamengilum anytime message cheyyam.",
            "Sheri 😊 Have a great day. Help venamengil message cheyyane.",
        ],
        "telugu": [
            "Have a great day 😊 Edaina help kavali ante anytime message cheyyandi.",
            "Sare 😊 Nice day. Help kavali ante message cheyyandi.",
        ],
        "kannada": [
            "Have a great day 😊 Help beku andre anytime message madi.",
            "Sari 😊 Nalla day agali. Help beku andre message madi.",
        ],
    }
    english = [
        "Have a great day. Message me anytime if you need help again.",
        "Have a lovely day. Message me anytime if you need help again.",
        "Take care. Message me anytime if you need help again.",
    ]
    return random.choice(messages.get(language or "english", english))


# ---------------------------------------------------------------------------
# Post-checkout close
# ---------------------------------------------------------------------------

def is_negative_close_message(message: str) -> bool:
    text = normalize_user_text(message)
    return text in {
        "no", "no thanks", "no thank you",
        "nothing", "nothing else", "not now",
        "nahi", "nhi", "illa", "vendam", "venda", "venam",
    }


# ---------------------------------------------------------------------------
# Contextual add confirmation (Malayalam / Hindi / English)
# ---------------------------------------------------------------------------

def is_contextual_add_confirmation(message: str) -> bool:
    text = normalize_user_text(message)
    return bool(text) and (
        text in {
            "yes", "yeah", "yep", "haan", "haa", "ok", "okay",
            "add it", "add this", "add that",
            "aakam", "aakatte", "cheyyam", "cheyyaam",
            "venam", "venum", "vennam",
        }
        or any(phrase in text for phrase in (
            "yes add", "add this", "add that", "add it", "add to cart",
            "aakam", "cheyyam", "venam",
        ))
    )


# ---------------------------------------------------------------------------
# Direct answers — bypass LLM for trivial greetings/thanks/meta questions
# ---------------------------------------------------------------------------

def _time_based_greeting() -> str:
    now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    if 5 <= now.hour < 12:
        return "Good morning"
    if 12 <= now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def get_direct_answer(message: str) -> Optional[str]:
    text = normalize_user_text(message)
    if text in {"hi", "hii", "hello", "hey", "hey there", "hello there"}:
        greeting = _time_based_greeting()
        return (
            f"{greeting}. I am Aria from Axenora, your skincare consultant.\n\n"
            "I can help with skincare, haircare, product details, cart links, and order tracking. "
            "Tell me what you need help with today."
        )
    if text in {"thanks", "thank you", "ok thanks", "okay thanks", "thankyou"}:
        return "You're welcome 😊 Message me anytime if you need product, order, or usage help."
    if text in {"who are you", "who r u", "who are u"}:
        return (
            "I'm Aria from Axenora 😊\n\n"
            "I help with product suggestions, usage guidance, cart links, and order tracking."
        )
    if text in {"how are you", "how r u", "how are u", "hey how r u"}:
        return (
            "I'm good, thank you 😊 Hope you're doing well too.\n\n"
            "Tell me what you need help with — skincare, haircare, or order tracking?"
        )
    shipping_terms = (
        "delivery time", "shipping time", "how long delivery",
        "how many days delivery", "kitne din delivery", "kitne din me delivery",
        "kab deliver", "kab milega", "shipping kab",
    )
    if any(term in text for term in shipping_terms) or (
        any(term in text for term in ("delivery", "shipping", "deliver"))
        and any(term in text for term in ("time", "days", "din", "kab", "long"))
        and not any(term in text for term in ("track", "tracking", "status", "order status", "where is my order"))
    ):
        if any(term in text for term in ("kitne", "din", "kab")):
            return (
                "Delivery usually 3-5 days mein ho jaati hai after dispatch 😊\n\n"
                "Dispatch normally 1-2 business days mein hota hai. Order ship hote hi tracking details mil jaayengi."
            )
        if any(term in text for term in ("evalo", "eppo", "epdi", "ethana")):
            return (
                "Delivery usually dispatch aana piragu 3-5 days aagum 😊\n\n"
                "Dispatch normally 1-2 business days-la nadakkum. Ship aana udane tracking details varum."
            )
        if any(term in text for term in ("ethra", "eppo", "divasam", "kittum")):
            return (
                "Delivery usually dispatch kazhinju 3-5 days-il kittum 😊\n\n"
                "Dispatch normally 1-2 business days-il aakum. Ship aayal tracking details kittum."
            )
        return (
            "Delivery usually takes 3-5 days after dispatch 😊\n\n"
            "Dispatch normally happens within 1-2 business days. Once shipped, you'll receive tracking details."
        )

    if any(term in text for term in ("cod", "cash on delivery", "pay on delivery", "delivery pe payment")):
        return (
            "COD is not available right now 😊\n\n"
            "You can place a secure prepaid order using UPI, card, or net banking. Prepaid delivery is free."
        )

    if any(word in text for word in ("result", "results")):
        return None

    if "price list" in text or "rate list" in text:
        return (
            "Popular prices 😊\n"
            "Night Repair Cream: 35g Rs. 1990, 50g Rs. 2990\n"
            "Brightening Face Wash Rs. 340, Sunscreen Body Lotion Rs. 1190, Hair Oil Rs. 399\n"
            "Tell me your concern and I'll suggest the right one."
        )
    return None


# ---------------------------------------------------------------------------
# Phone candidate extraction (for order tracking via sender number)
# ---------------------------------------------------------------------------

def extract_phone_candidate(message: str) -> Optional[str]:
    digits = re.sub(r"\D", "", message or "")
    if len(digits) >= 10:
        return digits[-10:]
    return None


# ---------------------------------------------------------------------------
# Conversation context helpers
# ---------------------------------------------------------------------------

def conversation_wants_order_lookup(conversation_history: Optional[List[Dict]]) -> bool:
    if not conversation_history:
        return False
    recent = " ".join(
        f"{turn.get('message', '')} {turn.get('reply', '')}"
        for turn in conversation_history[-3:]
    ).lower()
    return any(
        phrase in recent
        for phrase in (
            "track my order", "order status", "phone number or order number",
            "registered phone", "order number", "tracking", "parcel",
        )
    )


def is_order_tracking_message(message: str) -> bool:
    text = normalize_user_text(message)
    tracking_signals = (
        "track", "tracking", "order status", "where is my order",
        "my order", "order kahan", "order kab", "parcel",
        "delivery status", "shipping status", "where my order",
        "order track", "mera order",
    )
    return any(signal in text for signal in tracking_signals)
