"""
WhatsApp Cloud API Client
Sends messages via WhatsApp Business API
Uses shared HTTP client pool for connection reuse

Supports:
- Text messages
- Interactive buttons (quick replies)
- Interactive CTA URL buttons
- Image messages
- Reaction messages
- Template messages
"""

import httpx
import logging
from app.config import settings
from app.services.http_client import http_pool

logger = logging.getLogger(__name__)


class WhatsAppClient:
    def __init__(self):
        if not settings.WHATSAPP_PHONE_NUMBER_ID or settings.WHATSAPP_PHONE_NUMBER_ID == "your_phone_number_id_here":
            logger.warning("WHATSAPP_PHONE_NUMBER_ID not configured. WhatsApp messaging will fail.")

        self.base_url = f"{settings.WHATSAPP_API_URL}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        self.headers = {
            "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        self.timeout = 10.0  # seconds

    async def send_message(self, to: str, text: str) -> bool:
        """
        Send text message via WhatsApp Cloud API

        Args:
            to: Recipient phone number (with country code, e.g., +919876543210)
            text: Message text to send

        Returns:
            True if sent successfully, False otherwise
        """
        try:
            clean_to = to.replace("+", "")

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "text",
                "text": {
                    "body": text
                }
            }

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                result = response.json()
                message_id = result.get("messages", [{}])[0].get("id", "")
                logger.info(f"WhatsApp sent to {to} (ID: {message_id})")
                return True
            else:
                logger.error(f"WhatsApp API error: {response.status_code} - {response.text[:200]}")
                return False

        except httpx.TimeoutException:
            logger.error(f"WhatsApp send timeout for {to}")
            return False
        except Exception as e:
            logger.error(f"WhatsApp send error: {e}")
            return False

    async def send_quick_reply(self, to: str, text: str, options: list) -> bool:
        """
        Send message with interactive quick reply buttons (max 3)

        Args:
            to: Recipient phone number
            text: Message body text
            options: List of button labels (max 3)

        Returns:
            True if sent successfully
        """
        try:
            clean_to = to.replace("+", "")

            buttons = [
                {
                    "type": "reply",
                    "reply": {
                        "id": f"btn_{i}_{opt.upper().replace(' ', '_')[:20]}",
                        "title": opt[:20]  # WhatsApp max button title: 20 chars
                    }
                }
                for i, opt in enumerate(options[:3])
            ]

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {
                        "text": text
                    },
                    "action": {
                        "buttons": buttons
                    }
                }
            }

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                logger.info(f"WhatsApp quick reply sent to {to}")
                return True
            else:
                logger.error(f"WhatsApp quick reply error: {response.status_code} - {response.text[:200]}")
                # Fallback to plain text with numbered options
                fallback = text + "\n\n" + "\n".join(f"{i+1}. {opt}" for i, opt in enumerate(options[:3]))
                return await self.send_message(to, fallback)

        except Exception as e:
            logger.error(f"WhatsApp quick reply error: {e}")
            return False

    async def send_cta_button(self, to: str, text: str, button_text: str, url: str) -> bool:
        """
        Send interactive CTA URL button message

        Args:
            to: Recipient phone number
            text: Message body text
            button_text: Button label
            url: URL to open when button is tapped

        Returns:
            True if sent successfully
        """
        try:
            clean_to = to.replace("+", "")

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "interactive",
                "interactive": {
                    "type": "cta_url",
                    "body": {
                        "text": text
                    },
                    "action": {
                        "name": "cta_url",
                        "parameters": {
                            "display_text": button_text[:20],
                            "url": url
                        }
                    }
                }
            }

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                logger.info(f"WhatsApp CTA button sent to {to}")
                return True
            else:
                logger.error(f"WhatsApp CTA button error: {response.status_code} - {response.text[:200]}")
                # Fallback to plain text with URL
                fallback = f"{text}\n\n{button_text}: {url}"
                return await self.send_message(to, fallback)

        except Exception as e:
            logger.error(f"WhatsApp CTA button error: {e}")
            return False

    async def send_image_message(self, to: str, image_url: str, caption: str = "") -> bool:
        """
        Send image message

        Args:
            to: Recipient phone number
            image_url: Public URL of image to send
            caption: Optional caption text

        Returns:
            True if sent successfully
        """
        try:
            clean_to = to.replace("+", "")

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "image",
                "image": {
                    "link": image_url
                }
            }
            if caption:
                payload["image"]["caption"] = caption

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                logger.info(f"WhatsApp image sent to {to}")
                return True
            else:
                logger.error(f"WhatsApp image error: {response.status_code} - {response.text[:200]}")
                return False

        except Exception as e:
            logger.error(f"WhatsApp image error: {e}")
            return False

    async def send_reaction(self, to: str, message_id: str, emoji: str) -> bool:
        """
        Send reaction to a message

        Args:
            to: Recipient phone number
            message_id: ID of the message to react to
            emoji: Emoji to react with

        Returns:
            True if sent successfully
        """
        try:
            clean_to = to.replace("+", "")

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "reaction",
                "reaction": {
                    "message_id": message_id,
                    "emoji": emoji
                }
            }

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                logger.info(f"WhatsApp reaction sent to {to}")
                return True
            else:
                logger.error(f"WhatsApp reaction error: {response.status_code}")
                return False

        except Exception as e:
            logger.error(f"WhatsApp reaction error: {e}")
            return False

    async def send_template_message(
        self,
        to: str,
        template_name: str,
        language: str = "en",
        components: list = None
    ) -> bool:
        """
        Send template message (for approved templates only)

        Args:
            to: Recipient phone number
            template_name: Name of approved template
            language: Language code (en, hi, te, ta, etc.)
            components: Template variables

        Returns:
            True if sent successfully
        """
        try:
            clean_to = to.replace("+", "")

            payload = {
                "messaging_product": "whatsapp",
                "to": clean_to,
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {
                        "code": language
                    }
                }
            }

            if components:
                payload["template"]["components"] = components

            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                self.base_url,
                headers=self.headers,
                json=payload
            )

            if response.status_code in [200, 201]:
                result = response.json()
                logger.info(f"WhatsApp template sent to {to}")
                return True
            else:
                logger.error(f"WhatsApp template error: {response.status_code}")
                return False

        except Exception as e:
            logger.error(f"WhatsApp template error: {e}")
            return False
