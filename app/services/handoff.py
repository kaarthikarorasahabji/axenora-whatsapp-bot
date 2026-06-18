"""
Handoff Detection & Lead Scoring Service
Ported from the shared chatbot backend backend

Detects when a conversation should be handed off to human support
and scores leads based on purchase intent signals.
"""

import logging
import time
from typing import List, Dict, Tuple

logger = logging.getLogger(__name__)


# ─── HANDOFF KEYWORDS ───
# Messages containing these trigger immediate human handoff
HANDOFF_KEYWORDS = [
    "complaint", "issue", "problem", "wrong", "not working", 
    "doesn't work", "defective", "refund", "return", "exchange",
    "angry", "frustrated", "disappointed", "worst", "bad", "poor",
    "manager", "supervisor", "speak to human", "talk to person",
    "human agent", "customer care", "call me"
]

# ─── LEAD SCORING CATEGORIES ───
# High-intent buying signals (8-10 points each)
HIGH_INTENT_KEYWORDS = {
    "buy": 8, "buying": 8, "purchase": 8, "purchasing": 8,
    "order": 9, "ordering": 9, "place order": 10, "confirm order": 10,
    "add to cart": 9, "checkout": 10, "pay now": 10,
    "cod": 7, "cash on delivery": 7, "payment method": 7,
    "upi": 6, "gpay": 6, "phonepe": 6, "paytm": 6,
    "credit card": 6, "debit card": 6, "net banking": 6,
}

# Price sensitivity & negotiation (5-7 points)
PRICE_KEYWORDS = {
    "discount": 7, "offer": 7, "deal": 7, "best price": 8,
    "cheap": 5, "affordable": 5, "budget": 5,
    "bulk": 6, "wholesale": 7, "reseller": 7, "distributor": 8,
    "coupon": 6, "promo code": 6, "cashback": 6,
    "free shipping": 5, "delivery charge": 4,
    "combo": 5, "pack": 5, "set": 5, "bundle": 6,
    "buy 1 get 1": 7, "bogo": 7,
}

# Product interest (3-5 points)
PRODUCT_INTEREST = {
    "price": 4, "cost": 4, "how much": 4, "rate": 4, "rates": 4,
    "which": 3, "recommend": 3, "suggestion": 3, "suggest": 3,
    "best for": 4, "best product": 5, "which product": 4,
    "skin type": 3, "suitable": 3, "works for": 3,
    "ingredients": 2, "natural": 2, "chemical": 2, "side effects": 3,
    "how to use": 3, "usage": 3, "apply": 3, "routine": 3,
    "difference": 3, "compare": 3, "vs": 3, "versus": 3,
}

# Urgency signals (5-8 points)
URGENCY_KEYWORDS = {
    "urgent": 8, "asap": 8, "immediately": 8, "right now": 7,
    "today": 5, "tomorrow": 4, "soon": 4, "fast": 5, "quick": 5,
    "express": 6, "priority": 6, "rush": 7,
    "when will": 4, "how long": 4, "time": 3,
}

# Delivery & logistics (3-5 points)
DELIVERY_KEYWORDS = {
    "delivery": 4, "shipping": 4, "dispatch": 4, "courier": 4,
    "tracking": 5, "track": 5, "where is": 5, "status": 4,
    "pincode": 4, "zip": 4, "postcode": 4,
    "address": 3, "location": 3, "area": 3,
    "delivered": 5, "received": 5, "not received": 6,
    "lost": 6, "damaged": 7, "broken": 7,
}

# Problem/complaint signals (triggers handoff, 10 points)
PROBLEM_KEYWORDS = {
    "complaint": 10, "issue": 8, "problem": 8, "wrong": 8,
    "not working": 9, "doesn't work": 9, "defective": 9,
    "refund": 9, "return": 8, "exchange": 7,
    "angry": 8, "frustrated": 8, "disappointed": 7,
    "worst": 9, "bad": 7, "poor": 7,
    "manager": 8, "supervisor": 8, "speak to human": 9, "talk to person": 9,
}

# Intent labels with score thresholds
INTENT_THRESHOLDS = [
    (15, "hot_lead"),      # Ready to buy, needs immediate attention
    (10, "buying"),        # Strong purchase intent
    (6, "interested"),     # Considering purchase
    (3, "browsing"),       # Just exploring
    (0, "casual"),         # General inquiry
]


def detect_handoff(user_msg: str, llm_response: str) -> Tuple[bool, str]:
    """
    Dual-layer handoff detection
    
    Layer 1: Check user message for handoff trigger keywords
    Layer 2: Check LLM response for [HANDOFF] marker
    
    Returns:
        Tuple[bool, str]: (should_handoff, cleaned_response)
    """
    # Layer 1: Keyword detection
    msg_lower = user_msg.lower()
    if any(word in msg_lower for word in HANDOFF_KEYWORDS):
        return True, llm_response
    
    # Layer 2: Marker detection
    if "[HANDOFF]" in llm_response:
        cleaned = llm_response.replace("[HANDOFF]", "").strip()
        return True, cleaned
    
    return False, llm_response


def _score_phrase(phrase: str, keyword_dict: dict) -> int:
    """Score a phrase against a keyword dictionary with phrase matching."""
    phrase_lower = phrase.lower()
    score = 0
    for keyword, points in keyword_dict.items():
        if keyword in phrase_lower:
            score += points
    return score


def calculate_lead_score(messages: List[Dict]) -> Tuple[int, str]:
    """
    Enhanced lead scoring with granular categories.
    
    Args:
        messages: List of conversation messages with 'role' and 'content'
        
    Returns:
        Tuple[int, str]: (score 0-50+, intent_label)
    
    Intent labels:
    - hot_lead: Score >= 15 (immediate human attention needed)
    - buying: Score 10-14 (strong purchase intent)
    - interested: Score 6-9 (considering purchase)
    - browsing: Score 3-5 (exploring options)
    - casual: Score 0-2 (general inquiry)
    """
    score = 0
    full_text = " ".join(
        m["content"].lower() for m in messages if m.get("role") == "user"
    )

    # Get the latest user message for extra weight
    latest_msg = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            latest_msg = m["content"].lower()
            break

    # Score each category
    high_intent_score = _score_phrase(full_text, HIGH_INTENT_KEYWORDS)
    price_score = _score_phrase(full_text, PRICE_KEYWORDS)
    product_score = _score_phrase(full_text, PRODUCT_INTEREST)
    urgency_score = _score_phrase(full_text, URGENCY_KEYWORDS)
    delivery_score = _score_phrase(full_text, DELIVERY_KEYWORDS)
    problem_score = _score_phrase(full_text, PROBLEM_KEYWORDS)

    # Apply weights
    score += high_intent_score * 1.2      # Buying intent weighted higher
    score += price_score * 1.0
    score += product_score * 0.8
    score += urgency_score * 1.3          # Urgency weighted higher
    score += delivery_score * 0.9
    score += problem_score * 1.5          # Problems weighted highest (customer service)

    # Bonus: If latest message has strong signals, add bonus
    for keyword in ["buy now", "order now", "confirm order", "urgent", "asap"]:
        if keyword in latest_msg:
            score += 3

    # Bonus: Multiple product questions show serious interest
    product_questions = full_text.count("?")
    if product_questions >= 3:
        score += 2

    # Cap at 50 for display purposes (but can go higher internally)
    display_score = min(50, int(score))

    # Determine intent label based on thresholds
    intent = "casual"
    for threshold, label in INTENT_THRESHOLDS:
        if display_score >= threshold:
            intent = label
            break

    return display_score, intent


def get_lead_score_breakdown(messages: List[Dict]) -> Dict:
    """
    Get detailed breakdown of lead score by category.
    
    Returns dict with:
    - Scores per category
    - Weighted scores
    - Total score
    - Intent label
    """
    full_text = " ".join(
        m["content"].lower() for m in messages if m.get("role") == "user"
    )

    breakdown = {
        "high_intent": _score_phrase(full_text, HIGH_INTENT_KEYWORDS),
        "price_sensitivity": _score_phrase(full_text, PRICE_KEYWORDS),
        "product_interest": _score_phrase(full_text, PRODUCT_INTEREST),
        "urgency": _score_phrase(full_text, URGENCY_KEYWORDS),
        "delivery_logistics": _score_phrase(full_text, DELIVERY_KEYWORDS),
        "problem_complaint": _score_phrase(full_text, PROBLEM_KEYWORDS),
    }

    # Apply weights
    weighted = {
        "high_intent": int(breakdown["high_intent"] * 1.2),
        "price_sensitivity": breakdown["price_sensitivity"],
        "product_interest": int(breakdown["product_interest"] * 0.8),
        "urgency": int(breakdown["urgency"] * 1.3),
        "delivery_logistics": int(breakdown["delivery_logistics"] * 0.9),
        "problem_complaint": int(breakdown["problem_complaint"] * 1.5),
    }

    breakdown["weighted_scores"] = weighted
    breakdown["total"] = min(50, sum(weighted.values()))
    breakdown["intent"] = calculate_lead_score(messages)[1]

    return breakdown


def format_handoff_notification(
    session_id: str,
    user_msg: str,
    platform: str,
    lead_score: int,
    intent: str,
    recent_messages: List[Dict],
) -> str:
    """Build rich handoff notification text with enhanced lead scoring info."""
    
    breakdown = get_lead_score_breakdown(recent_messages)
    
    # Determine urgency emoji
    urgency_emoji = "🔥" if lead_score >= 15 else "⚡" if lead_score >= 10 else "💬"
    
    lines = [
        f"{urgency_emoji} HOT LEAD ALERT {urgency_emoji}",
        "",
        f"Platform: {platform.upper()}",
        f"Session: {session_id[:8]}...",
        f"Lead Score: {lead_score}/50 ({intent.replace('_', ' ').upper()})",
        "",
        f'Latest message: "{user_msg}"',
        "",
        "Score Breakdown:",
        f"  • Buying Intent: +{breakdown['weighted_scores']['high_intent']}",
        f"  • Urgency: +{breakdown['weighted_scores']['urgency']}",
        f"  • Price Discussion: +{breakdown['weighted_scores']['price_sensitivity']}",
        f"  • Delivery/Logistics: +{breakdown['weighted_scores']['delivery_logistics']}",
        f"  • Product Interest: +{breakdown['weighted_scores']['product_interest']}",
        f"  • Issues/Complaints: +{breakdown['weighted_scores']['problem_complaint']}",
        "",
        "Recent conversation:",
    ]
    
    for msg in recent_messages[-6:]:
        role = "Customer" if msg["role"] == "user" else "Bot"
        content = msg["content"][:100]
        lines.append(f"  {role}: {content}")
    
    lines.extend([
        "",
        "⚠️ Bot is paused for this customer.",
        f"⏰ Auto-resumes in 1 hour.",
        "",
        "💡 Recommended Action: " + _get_recommended_action(intent, breakdown),
    ])
    
    return "\n".join(lines)


def _get_recommended_action(intent: str, breakdown: Dict) -> str:
    """Get recommended action based on lead score breakdown."""
    if breakdown["weighted_scores"]["problem_complaint"] > 5:
        return "Priority: Address customer concern immediately. Consider refund/exchange if applicable."
    elif intent == "hot_lead":
        return "Close the sale! Offer personalized assistance and expedited shipping."
    elif intent == "buying":
        return "Help complete the purchase. Share payment options and delivery timeline."
    elif intent == "interested":
        return "Nurture with product recommendations and current offers."
    elif breakdown["weighted_scores"]["urgency"] > 5:
        return "Fast response needed! Customer wants quick delivery/resolution."
    else:
        return "Continue nurturing. Share educational content about products."


def get_intent_color(intent: str) -> str:
    """Get color code for intent label (for dashboard display)."""
    colors = {
        "hot_lead": "#dc2626",    # Red
        "buying": "#ea580c",      # Orange
        "interested": "#ca8a04",  # Yellow
        "browsing": "#2563eb",    # Blue
        "casual": "#6b7280",      # Gray
    }
    return colors.get(intent, "#6b7280")


def get_intent_priority(intent: str) -> int:
    """Get priority level for intent (1=highest, 5=lowest)."""
    priorities = {
        "hot_lead": 1,
        "buying": 2,
        "interested": 3,
        "browsing": 4,
        "casual": 5,
    }
    return priorities.get(intent, 5)


# Singleton instance for use in services
handoff_service = {
    "detect": detect_handoff,
    "calculate_score": calculate_lead_score,
    "get_breakdown": get_lead_score_breakdown,
    "format_notification": format_handoff_notification,
}
