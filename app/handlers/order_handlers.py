"""
Order tracking & cancellation handlers.

Safeguard #3: Uses the WhatsApp sender phone number directly from the
webhook for verification — no need to ask the user for their phone.
"""

import json as _json
import logging
import re
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)


def format_order_tracking_response(orders: List[Dict], language: str = "english") -> str:
    if not orders:
        return ""
    status_labels = {
        "fulfilled": "delivered/fulfilled",
        "partial": "partially shipped",
        "restocked": "processing",
        "unfulfilled": "processing",
        None: "processing",
    }
    rows = []
    for order in orders[:3]:
        order_no = order.get("name") or f"#{order.get('order_number')}"
        items = ", ".join(item.get("title", "Item") for item in (order.get("line_items") or [])[:2])
        if len(order.get("line_items") or []) > 2:
            items += " + more"
        paid = order.get("financial_status") or "unknown"
        raw_fulfillment = order.get("fulfillment_status")
        fulfillment = status_labels.get(raw_fulfillment, raw_fulfillment or "processing")
        total = order.get("total_price") or "N/A"
        tracking = ""
        for fulfillment_data in order.get("fulfillments") or []:
            tracking_no = fulfillment_data.get("tracking_number")
            tracking_url = fulfillment_data.get("tracking_url")
            if tracking_no or tracking_url:
                tracking = f"\nTracking: {tracking_no or tracking_url}"
                if tracking_no and tracking_url:
                    tracking += f"\n{tracking_url}"
                break
        rows.append(
            f"{order_no}: {items or 'Axenora order'}\n"
            f"Payment: {paid} | Delivery: {fulfillment} | Total: Rs. {total}{tracking}"
        )
    intro = "I found your order details 😊"
    if language == "hindi":
        intro = "Aapke order details mil gaye 😊"
    elif language == "tamil":
        intro = "Unga order details kidaichiduchu 😊"
    elif language == "malayalam":
        intro = "Ningalude order details kitti 😊"
    return f"{intro}\n\n" + "\n\n".join(rows)


def get_order_lookup_prompt(language: Optional[str]) -> str:
    messages = {
        "hindi": "Zaroor 😊 Apna phone number ya order number bhej dijiye, main abhi check kar deti hoon 📦",
        "tamil": "Sure 😊 Unga phone number illa order number anuppunga, naan check pannuren 📦",
        "malayalam": "Sure 😊 Ningalude phone number allenkil order number ayakkamo? Njan ippo check cheyyam 📦",
        "telugu": "Sure 😊 Mee phone number leda order number pampandi, nenu check chestanu 📦",
        "kannada": "Sure 😊 Nimma phone number athava order number kalisi, nanu check madtini 📦",
    }
    return messages.get(language or "english", "Sure! Could you share your phone number or order number? I'll look it up right away 📦")


def get_order_not_found_message(language: Optional[str]) -> str:
    messages = {
        "hindi": "Is info se order nahi mila. Ek baar phone/order number check karke bhej dijiye, ya support ko WhatsApp 👉 https://wa.me/919363037776 par message kar sakte hain 📦",
        "tamil": "Indha details-la order kidaikkala. Phone/order number once check panni anuppunga, illa support-ku WhatsApp 👉 https://wa.me/919363037776 message pannunga 📦",
        "malayalam": "Ee details vechu order kandethan pattiyilla. Phone/order number onnu check cheythu ayakkamo? Allenkil support WhatsApp 👉 https://wa.me/919363037776-il message cheyyam 📦",
        "telugu": "Ee details tho order dorakaledu. Phone/order number okasari check chesi pampandi, leda support WhatsApp 👉 https://wa.me/919363037776 ki message cheyyandi 📦",
        "kannada": "Ee details inda order sigalilla. Phone/order number check madi kalisi, athava support WhatsApp 👉 https://wa.me/919363037776 ge message madi 📦",
    }
    return messages.get(language or "english", "I couldn't find any orders with that info. Could you double-check? Or WhatsApp support 👉 https://wa.me/919363037776 — they'll sort it out for you 📦")


async def handle_order_cancellation(
    user_id: str,
    message: str,
    entities: Dict,
    sender_phone: str,
    shopify_client,
    delhivery_client,
    record_event_fn=None,
) -> str:
    """Cancel an order — uses WhatsApp sender phone for verification (safeguard #3)."""
    try:
        order_number = entities.get("order_number")
        if not order_number:
            m = re.search(r"#?(\d{4,})", message)
            if m:
                order_number = m.group(1)

        # Use sender phone from webhook — no need to ask
        phone = sender_phone.lstrip("+").lstrip("91") if sender_phone else None
        if phone and len(phone) == 10:
            pass
        elif phone and len(phone) > 10:
            phone = phone[-10:]
        else:
            phone = None

        if not phone:
            return (
                "To cancel an order, I need to verify your identity. "
                "Please share the 10-digit phone number you used at checkout. 🔒"
            )

        orders = []
        if order_number:
            orders = await shopify_client.get_order_by_name(order_number)
        if not orders:
            orders = await shopify_client.get_orders_by_phone(phone)

        if not orders:
            return "I couldn't find that order. Please double-check the order number, or WhatsApp support 👉 https://wa.me/919363037776. 🙏"

        from app.services.shopify import ShopifyClient as _ShopifyClient
        claimed_phone = _ShopifyClient.normalize_phone(phone)
        order = None
        for candidate in orders:
            cand_phones = {
                _ShopifyClient.normalize_phone(candidate.get("shipping_address", {}).get("phone", "") or ""),
                _ShopifyClient.normalize_phone(candidate.get("billing_address", {}).get("phone", "") or ""),
                _ShopifyClient.normalize_phone(
                    (candidate.get("customer", {}) or {}).get("phone", "")
                    or ((candidate.get("customer", {}) or {}).get("default_address", {}) or {}).get("phone", "")
                ),
            }
            if claimed_phone and claimed_phone in cand_phones:
                order = candidate
                break

        if not order:
            if record_event_fn:
                record_event_fn(
                    direction="outbound",
                    event_type="order_cancel_denied",
                    actor_id=user_id,
                    status="error",
                    summary=f"Phone {claimed_phone} did not match any matched order owner",
                    metadata={"claimed_phone": claimed_phone, "order_number": order_number},
                )
            return (
                "🔒 The phone number on this WhatsApp doesn't match the order. "
                "For your security, only the phone used at checkout can cancel an order. "
                "If this is your order, please message from the correct number, "
                "or WhatsApp 👉 https://wa.me/919363037776 for help."
            )

        shopify_id = order.get("id")
        shopify_name = order.get("name")

        awb = None
        for attr in order.get("note_attributes", []) or []:
            if attr.get("name") == "awb" and attr.get("value"):
                awb = attr.get("value")
                break

        shopify_cancel = await shopify_client.cancel_order(shopify_id, reason="customer")
        delhivery_cancel = {"success": False, "skipped": True}
        if awb:
            delhivery_cancel = await delhivery_client.cancel_order(awb)

        if record_event_fn:
            record_event_fn(
                direction="outbound",
                event_type="order_cancelled",
                actor_id=user_id,
                status="success" if shopify_cancel.get("success") else "error",
                summary=f"Cancel requested for {shopify_name} (AWB {awb})",
                metadata={"shopify": shopify_cancel, "delhivery": delhivery_cancel, "awb": awb},
            )

        if shopify_cancel.get("success"):
            awb_line = f"\nDelhivery AWB {awb}: {'cancelled' if delhivery_cancel.get('success') else 'pending — courier may still scan, will auto-RTO'}" if awb else ""
            return (
                f"✅ Order {shopify_name} cancelled.{awb_line}\n\n"
                "If you've already paid, our team will refund within 3–5 business days. "
                "Need help? WhatsApp 👉 https://wa.me/919363037776. 🙏"
            )
        return f"Sorry, I couldn't cancel order {shopify_name} right now. Please WhatsApp support 👉 https://wa.me/919363037776. 🙏"

    except Exception as e:
        logger.error(f"Cancel flow error: {e}", exc_info=True)
        return "Sorry, there was an issue cancelling your order. Please WhatsApp support 👉 https://wa.me/919363037776. 🙏"
