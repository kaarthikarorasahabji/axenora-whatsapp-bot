"""
Configuration and Environment Variables
"""

from pydantic_settings import BaseSettings
from typing import Optional
import os


class Settings(BaseSettings):
    # App Settings
    APP_NAME: str = "Axenora WhatsApp Bot"
    DEBUG: bool = True
    VERSION: str = "1.0.0"
    PORT: int = 8011

    # WhatsApp Cloud API
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_VERIFY_TOKEN: str = "axenora_verify_token"
    WHATSAPP_API_URL: str = "https://graph.facebook.com/v21.0"

    # Chatbot FAQ API (shared with HF chatbot — live chatbot-v2 Space)
    SHARED_FAQ_API_BASE: str = "https://your-faq-api.example"

    # Meta Webhook Security
    APP_SECRET: str = ""  # Meta App Secret for X-Hub-Signature-256 verification

    # OpenAI LLM
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-5.4"
    OPENAI_FALLBACK_MODEL: str = "gpt-5.4-mini"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_VISION_MODEL: str = "gpt-5.5"

    # Shopify
    SHOP_DOMAIN: str = "https://example-store.com"
    SHOPIFY_STORE_DOMAIN: str = "your-store.myshopify.com"
    SHOPIFY_ACCESS_TOKEN: str = ""
    SHOPIFY_API_VERSION: str = "2025-01"

    # WhatsApp cart checkout links
    REDIS_URL: str = ""
    DATABASE_URL: str = ""
    PUBLIC_ORDER_DOMAIN: str = "https://your-bot.example"

    # Meta aliases used by some deploy docs
    META_PAGE_ACCESS_TOKEN: str = ""
    META_VERIFY_TOKEN: str = ""

    # Google Sheets
    GOOGLE_SHEETS_ID: str = ""
    GOOGLE_SERVICE_ACCOUNT_EMAIL: str = ""
    GOOGLE_PRIVATE_KEY: str = ""

    # Support
    SUPPORT_PHONE: str = "+919363037776"
    SUPPORT_EMAIL: str = "support@example-store.com"

    # Website
    WEBSITE_URL: str = "https://example-store.com"

    # Test Endpoint Authentication (optional)
    TEST_API_KEY: str = ""
    AUTOMATION_STATUS_API_KEY: str = ""
    AUTOMATION_EVENT_BUFFER_SIZE: int = 250
    AUTOMATION_CLEANUP_INTERVAL_SECONDS: int = 30

    # Human-like WhatsApp delivery pacing. Test endpoints are not delayed.
    HUMAN_REPLY_DELAY_ENABLED: bool = True
    HUMAN_REPLY_DELAY_MIN_SECONDS: int = 15
    HUMAN_REPLY_DELAY_MAX_SECONDS: int = 50
    HUMAN_REPLY_PART_DELAY_MIN_SECONDS: int = 10
    HUMAN_REPLY_PART_DELAY_MAX_SECONDS: int = 25
    HUMAN_REPLY_FAST_WINDOW_SECONDS: int = 15
    HUMAN_REPLY_FAST_MIN_SECONDS: int = 10
    HUMAN_REPLY_FAST_MAX_SECONDS: int = 25

    # Per-user message debounce — combine rapid-fire bubbles into one.
    DEBOUNCE_NORMAL_SECONDS: float = 12.0
    DEBOUNCE_CART_SECONDS: float = 8.0
    DEBOUNCE_URGENT_SECONDS: float = 4.0

    # Shiprocket API (for direct order creation from DMs)
    SHIPROCKET_API_BASE_URL: str = "https://apiv2.shiprocket.in/v1/external"
    SHIPROCKET_API_KEY: str = ""
    SHIPROCKET_API_TOKEN: str = ""
    SHIPROCKET_ENABLED: bool = False
    SHIPROCKET_MOCK_MODE: bool = False
    SHIPROCKET_WEBHOOK_SECRET: str = ""

    # Delhivery API
    DELHIVERY_API_BASE_URL: str = "https://track.delhivery.com"
    DELHIVERY_API_TOKEN: str = ""
    DELHIVERY_CLIENT_NAME: str = ""
    DELHIVERY_DEFAULT_PICKUP_NAME: str = "Axenora"
    DELHIVERY_PICKUP_NAME: str = "Axenora"
    DELHIVERY_ENABLED: bool = True
    DELHIVERY_MOCK_MODE: bool = False
    DELHIVERY_WEBHOOK_SECRET: str = ""
    DELHIVERY_GST: str = "33ARFPA1841B1ZP"

    # Preferred shipping provider (shiprocket or delhivery)
    SHIPPING_PROVIDER: str = "delhivery"

    class Config:
        env_file = ".env"
        case_sensitive = True


# Global settings instance
settings = Settings()
