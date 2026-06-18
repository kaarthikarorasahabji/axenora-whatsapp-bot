"""
Utility Functions
"""

from typing import Dict, Any
from app.config import settings


def format_product_with_url(product: Dict[str, Any]) -> str:
    """
    Format product with URL for LLM context
    
    Args:
        product: Shopify product dictionary
    
    Returns:
        Formatted string with product info and URL
    """
    title = product.get("title", "Unknown Product")
    handle = product.get("handle", "")
    variants = product.get("variants", [])
    
    # Get first variant price and availability
    if variants:
        variant = variants[0]
        price = variant.get("price", "N/A")
        available = variant.get("inventory_quantity", 0) > 0
        availability = "In Stock" if available else "Out of Stock"
    else:
        price = "N/A"
        availability = "Check availability"
    
    # Build product URL using settings
    product_url = f"{settings.WEBSITE_URL}/products/{handle}" if handle else settings.WEBSITE_URL
    
    return f"{title} - Rs.{price} ({availability}) - {product_url}"


def format_order_for_response(order: Dict[str, Any]) -> str:
    """
    Format order for LLM context
    
    Args:
        order: Shopify order dictionary
    
    Returns:
        Formatted string with order info
    """
    order_number = order.get("order_number", "N/A")
    financial_status = order.get("financial_status", "unknown")
    fulfillment_status = order.get("fulfillment_status", "Pending")
    total_price = order.get("total_price", "0")
    
    # Get tracking info if available
    fulfillments = order.get("fulfillments", [])
    tracking_number = ""
    tracking_url = ""
    
    if fulfillments:
        tracking = fulfillments[0].get("tracking_info", {})
        tracking_number = tracking.get("number", "")
        tracking_url = tracking.get("url", "")
    
    status_text = f"Order #{order_number} - {financial_status}, Fulfillment: {fulfillment_status}"
    
    if tracking_number:
        status_text += f", Tracking: {tracking_number}"
    
    if tracking_url:
        status_text += f" - {tracking_url}"
    
    return status_text


def clean_phone_number(phone: str) -> str:
    """
    Clean phone number for storage and lookup
    
    Args:
        phone: Phone number (may include +, spaces, dashes)
    
    Returns:
        Cleaned phone number (digits only, no +)
    """
    return phone.replace("+", "").replace(" ", "").replace("-", "").replace("(", "").replace(")", "")


def truncate_text(text: str, max_length: int = 500) -> str:
    """
    Truncate text to max length
    
    Args:
        text: Text to truncate
        max_length: Maximum length
    
    Returns:
        Truncated text
    """
    if len(text) <= max_length:
        return text
    return text[:max_length - 3] + "..."


