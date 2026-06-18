"""
OpenAI Vision LLM Service
Analyzes images using GPT-4o-mini (supports vision)
Supports product recognition, OCR, and visual question answering
"""

import httpx
import base64
import logging
import json
from typing import Optional, Dict, List
from app.config import settings
from app.services.http_client import http_pool

logger = logging.getLogger(__name__)


class OpenAIVisionLLM:
    """
    Vision LLM service for image analysis using OpenAI GPT-4o-mini.

    Capabilities:
    - Product recognition from images
    - OCR (text extraction from images)
    - Visual question answering
    - Image content analysis
    """

    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        self.base_url = settings.OPENAI_BASE_URL
        self.model = settings.OPENAI_VISION_MODEL
        self.timeout = 30.0

    async def analyze_image(
        self,
        image_url: Optional[str] = None,
        image_base64: Optional[str] = None,
        prompt: str = "What's in this image?",
        context: Optional[Dict] = None
    ) -> Dict:
        """
        Analyze an image using OpenAI's vision model.

        Args:
            image_url: Public URL of the image
            image_base64: Base64 encoded image data
            prompt: Question/prompt about the image
            context: Additional context (products, etc.)

        Returns:
            Dict with analysis results
        """
        if not image_url and not image_base64:
            return {"error": "Either image_url or image_base64 is required"}

        system_prompt, user_prompt = self._build_vision_prompt(prompt, context)
        image_content = self._build_image_content(image_url, image_base64)

        try:
            client = http_pool.get_client(timeout=self.timeout)

            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": [
                                image_content,
                                {"type": "text", "text": user_prompt}
                            ]
                        }
                    ],
                    "temperature": 0.2,
                    "max_tokens": 500
                }
            )

            if response.status_code == 200:
                result = response.json()
                content = result["choices"][0]["message"]["content"]

                logger.info(f"Vision analysis completed: {content[:100]}...")

                return {
                    "success": True,
                    "analysis": content,
                    "model": self.model
                }
            else:
                logger.error(f"OpenAI vision error: {response.status_code} - {response.text[:200]}")
                return {
                    "success": False,
                    "error": f"Vision API error: {response.status_code}",
                    "fallback_analysis": await self._fallback_analysis(prompt)
                }

        except Exception as e:
            logger.error(f"OpenAI vision error: {e}")
            return {
                "success": False,
                "error": str(e),
                "fallback_analysis": await self._fallback_analysis(prompt)
            }

    def _build_vision_prompt(self, prompt: str, context: Optional[Dict] = None) -> tuple:
        """Build system and user prompts for vision analysis"""

        system_prompt = """You are a visual assistant for Axenora, an Ayurvedic/natural products brand.

Analyze images and provide helpful, accurate responses in a friendly, conversational tone.

CAPABILITIES:
1. Product Recognition: Identify Axenora products from images
2. Label Reading: Extract text from product labels, ingredients, prices
3. Quality Assessment: Comment on product condition, packaging
4. Context Understanding: Relate images to customer queries

RESPONSE GUIDELINES:
- Be specific and detailed about what you see
- If you recognize a Axenora product, mention it by name
- Extract any visible text (ingredients, prices, batch numbers)
- If unsure, be honest about limitations
- Keep responses concise but informative (2-4 sentences)
- Use emojis appropriately (🌿✨📸)

SPECIAL CASES:
- Product images: Identify product, mention benefits, provide purchase link
- Order/package images: Look for order numbers, tracking info
- Screenshot/images with text: Extract and summarize text
- Unclear images: Politely ask for clearer image"""

        user_prompt = prompt

        if context:
            if context.get("products"):
                user_prompt += f"\n\nContext: Customer is asking about our products. Here are some of our products:\n"
                for p in context["products"][:5]:
                    user_prompt += f"- {p.get('title', 'Unknown')}\n"

        return system_prompt, user_prompt

    def _build_image_content(self, image_url: Optional[str], image_base64: Optional[str]) -> Dict:
        """Build image content for API request"""

        if image_url:
            return {
                "type": "image_url",
                "image_url": {
                    "url": image_url
                }
            }
        elif image_base64:
            if image_base64.startswith("data:image/"):
                return {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{image_base64.split(',')[1] if ',' in image_base64 else image_base64}"
                    }
                }
            else:
                return {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{image_base64}"
                    }
                }

        return {"type": "text", "text": ""}

    async def _fallback_analysis(self, prompt: str) -> str:
        """Fallback analysis when vision model fails"""
        return "I received your image but couldn't analyze it properly. Please describe what you're showing or try sending a clearer photo. For immediate assistance, call +91 72001 62854 🌿"

    async def analyze_product_image(
        self,
        image_url: Optional[str] = None,
        image_base64: Optional[str] = None,
        customer_message: str = ""
    ) -> Dict:
        """
        Specialized analysis for product images.
        """
        prompt = f"""Analyze this product image. The customer says: "{customer_message}"

Please identify:
1. Is this a Axenora product? If yes, which product?
2. What does the label show? (ingredients, price, batch number)
3. What is the customer likely asking about?
4. Provide a helpful response with product details and purchase link if applicable.

Format your response as JSON:
{{
  "is_catalog_product": true/false,
  "product_name": "Product Name" or null,
  "visible_text": "Extracted text from image",
  "customer_intent": "What the customer wants to know",
  "response": "Your helpful response in customer's language",
  "suggested_action": "product_info|order_help|general_query"
}}"""

        result = await self.analyze_image(
            image_url=image_url,
            image_base64=image_base64,
            prompt=prompt
        )

        if result.get("success"):
            try:
                analysis_text = result.get("analysis", "")
                if "```json" in analysis_text:
                    json_str = analysis_text.split("```json")[1].split("```")[0]
                elif "{" in analysis_text:
                    json_str = analysis_text[analysis_text.find("{"):analysis_text.rfind("}")+1]
                else:
                    json_str = analysis_text

                parsed = json.loads(json_str)
                result["parsed_analysis"] = parsed
            except (json.JSONDecodeError, KeyError) as e:
                logger.warning(f"Failed to parse vision JSON: {e}")
                result["parsed_analysis"] = {
                    "response": result.get("analysis", ""),
                    "suggested_action": "general_query"
                }

        return result

    async def analyze_order_image(
        self,
        image_url: Optional[str] = None,
        image_base64: Optional[str] = None
    ) -> Dict:
        """
        Analyze order/invoice images to extract order information.
        """
        prompt = """Analyze this order/invoice image. Extract:
1. Order number (look for # followed by numbers)
2. Order date
3. Product names and quantities
4. Total amount
5. Shipping address (if visible)
6. Tracking number (if visible)

Format as JSON:
{
  "order_number": "#1234" or null,
  "order_date": "date" or null,
  "products": ["Product 1", "Product 2"],
  "total_amount": "Rs. XXX" or null,
  "tracking_number": "XXX" or null,
  "response": "Helpful response about their order"
}"""

        result = await self.analyze_image(
            image_url=image_url,
            image_base64=image_base64,
            prompt=prompt
        )

        if result.get("success"):
            try:
                analysis_text = result.get("analysis", "")
                if "{" in analysis_text:
                    json_str = analysis_text[analysis_text.find("{"):analysis_text.rfind("}")+1]
                    parsed = json.loads(json_str)
                    result["parsed_analysis"] = parsed
                else:
                    result["parsed_analysis"] = {
                        "response": analysis_text,
                        "order_number": None
                    }
            except (json.JSONDecodeError, KeyError) as e:
                logger.warning(f"Failed to parse order JSON: {e}")
                result["parsed_analysis"] = {
                    "response": result.get("analysis", ""),
                    "order_number": None
                }

        return result
