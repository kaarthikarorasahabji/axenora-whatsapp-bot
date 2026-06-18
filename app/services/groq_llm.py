"""
Groq LLM Service
Language detection, intent classification, and response generation
"""

import httpx
import logging
import json
from app.config import settings
from app.models import LanguageDetectionResult, IntentDetectionResult

logger = logging.getLogger(__name__)


class GroqLLM:
    def __init__(self):
        self.api_key = settings.GROQ_API_KEY
        self.base_url = settings.GROQ_BASE_URL
        self.model = settings.GROQ_MODEL
        self.timeout = 15.0  # seconds
    
    async def detect_language(self, message: str) -> dict:
        """
        Detect language from user message
        
        Args:
            message: User's message text
        
        Returns:
            dict with language, confidence, is_language_query
        """
        system_prompt = """You are a language detector for Axenora WhatsApp chatbot.

Analyze the user message and detect:
1. language: "english", "hindi", "tamil", "telugu", "kannada", "malayalam", "bengali", "marathi", "gujarati", "punjabi", "odia"
2. confidence: 0 to 1
3. is_language_query: true if user is asking about language preference

User messages can be in English, Hindi, Hinglish, or any Indian language (native script or transliterated).

Return ONLY valid JSON (no markdown):
{
  "language": "hindi",
  "confidence": 0.95,
  "is_language_query": false,
  "detected_script": "devanagari"
}

Examples:
- "नमस्ते, हेयर ऑयल का प्राइस क्या है?" → hindi
- "Hello, hair oil price?" → english
- "తెలుగులో మాట్లాడండి" → telugu
- "தமிழ் பேசுங்கள்" → tamil
- "Which language do you support?" → is_language_query: true"""

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                            {"role": "user", "content": message}
                        ],
                        "temperature": 0.1,
                        "max_tokens": 150,
                        "response_format": {"type": "json_object"}
                    }
                )
                
                if response.status_code == 200:
                    result = response.json()
                    content = result["choices"][0]["message"]["content"]
                    
                    # Parse JSON response
                    try:
                        parsed = json.loads(content)
                        logger.info(f"Language detected: {parsed.get('language')} (confidence: {parsed.get('confidence')})")
                        return parsed
                    except json.JSONDecodeError:
                        logger.warning(f"Failed to parse language detection JSON: {content[:100]}")
                        return {"language": "english", "confidence": 0.5, "is_language_query": False}
                else:
                    logger.error(f"Groq language detection error: {response.status_code}")
                    return {"language": "english", "confidence": 0.5, "is_language_query": False}
        
        except Exception as e:
            logger.error(f"Groq language detection error: {e}")
            return {"language": "english", "confidence": 0.5, "is_language_query": False}
    
    async def detect_intent(self, message: str, language: str = "english") -> dict:
        """
        Detect user intent from message
        
        Args:
            message: User's message text
            language: User's language (for context)
        
        Returns:
            dict with intent, confidence, and entities
        """
        system_prompt = f"""You are an intent classifier for Axenora WhatsApp chatbot.

Analyze the user message and detect:
1. intent: "product_inquiry", "order_tracking", "language_selection", or "general"
2. confidence: 0 to 1
3. entities: extract product_name, order_number, phone, email, selected_language if present

User messages can be in English, Hindi, Hinglish, or any Indian language.
Current user language: {language}

Return ONLY valid JSON (no markdown):
{{
  "intent": "product_inquiry|order_tracking|language_selection|general",
  "confidence": 0.95,
  "entities": {{
    "product_name": "Hair Oil" or null,
    "order_number": "#1234" or null,
    "selected_language": "hindi" or null,
    "phone": "+91..." or null,
    "email": "..." or null
  }}
}}

Examples:
- "Hair oil ka price kya hai?" → product_inquiry
- "Where is my order #1001?" → order_tracking
- "I prefer Hindi" or "తెలుగు" → language_selection
- "Hi, how are you?" → general"""

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                            {"role": "user", "content": message}
                        ],
                        "temperature": 0.1,
                        "max_tokens": 200,
                        "response_format": {"type": "json_object"}
                    }
                )
                
                if response.status_code == 200:
                    result = response.json()
                    content = result["choices"][0]["message"]["content"]
                    
                    try:
                        parsed = json.loads(content)
                        logger.info(f"Intent detected: {parsed.get('intent')} (confidence: {parsed.get('confidence')})")
                        return parsed
                    except json.JSONDecodeError:
                        logger.warning(f"Failed to parse intent JSON: {content[:100]}")
                        return {"intent": "general", "confidence": 0.5, "entities": {}}
                else:
                    logger.error(f"Groq intent detection error: {response.status_code}")
                    return {"intent": "general", "confidence": 0.5, "entities": {}}
        
        except Exception as e:
            logger.error(f"Groq intent detection error: {e}")
            return {"intent": "general", "confidence": 0.5, "entities": {}}
    
    async def generate_product_response(
        self,
        message: str,
        products: list,
        language: str = "english"
    ) -> str:
        """
        Generate product inquiry response with product URLs
        
        Args:
            message: User's message
            products: List of formatted products with URLs
            language: User's language
        
        Returns:
            Response text (under 160 characters)
        """
        system_prompt = f"""You are a friendly WhatsApp assistant for Axenora (example-store.com).

Generate a SHORT, conversational reply (1-2 lines max, under 160 characters) in the user's preferred language.

Tone: Warm, helpful, like a friend recommending products.

Rules:
- Use natural Hinglish/code-mixing for Hindi, pure script for South Indian languages
- Include product price if available
- ALWAYS include product URL when user wants to order: "Order: {{product_url}}"
- Add call-to-action: "Click to order" or "Reply YES to order via WhatsApp"
- Never make up product details - use only provided context
- Keep it conversational and friendly
- For order intent: Share product URL prominently

User Language: {language}

If user wants to buy/order:
- Share product URL first
- Mention price
- Add "COD available" or "UPI/Card online"
- Example: "Great choice! Hair Oil - Rs. 499. Order: https://example-store.com/products/hair-oil. COD available!"

Product Context:
{chr(10).join(products)}"""

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                            {"role": "user", "content": message}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 200
                    }
                )
                
                if response.status_code == 200:
                    result = response.json()
                    content = result["choices"][0]["message"]["content"]
                    logger.info(f"Product response generated ({len(content)} chars)")
                    return content.strip()
                else:
                    logger.error(f"Groq product response error: {response.status_code}")
                    return "Product details available at example-store.com or WhatsApp: +91 72001 62854"
        
        except Exception as e:
            logger.error(f"Groq product response error: {e}")
            return "Product details available at example-store.com"
    
    async def generate_order_response(
        self,
        message: str,
        orders: list,
        language: str = "english"
    ) -> str:
        """
        Generate order tracking response
        
        Args:
            message: User's message
            orders: List of order data
            language: User's language
        
        Returns:
            Response text
        """
        system_prompt = f"""You are a friendly WhatsApp assistant for Axenora.

Generate a SHORT order tracking reply (1-2 lines max, under 160 characters) in the user's preferred language.

Tone: Reassuring, helpful.

Rules:
- Include order status and expected delivery
- Add tracking link if available
- If order not found, say "Order nahi mila. WhatsApp pe contact karein: +91 72001 62854"
- Use user's language preference

User Language: {language}

Order Context:
{orders}"""

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                            {"role": "user", "content": message}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 150
                    }
                )
                
                if response.status_code == 200:
                    result = response.json()
                    content = result["choices"][0]["message"]["content"]
                    return content.strip()
                else:
                    return "Order status available at example-store.com or WhatsApp: +91 72001 62854"
        
        except Exception as e:
            logger.error(f"Groq order response error: {e}")
            return "Check order status at example-store.com"
    
    async def generate_general_response(
        self,
        message: str,
        language: str = "english"
    ) -> str:
        """
        Generate general query response
        
        Args:
            message: User's message
            language: User's language
        
        Returns:
            Response text
        """
        system_prompt = f"""You are a friendly WhatsApp assistant for Axenora.

Generate a SHORT, conversational reply (1-2 lines max, under 160 characters) in the user's preferred language.

Tone: Warm, friendly.

Rules:
- Answer general questions about skincare, products, brand
- If unsure, direct to WhatsApp: +91 72001 62854
- Add website: example-store.com
- Use user's language preference

User Language: {language}"""

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                            {"role": "user", "content": message}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 150
                    }
                )
                
                if response.status_code == 200:
                    result = response.json()
                    content = result["choices"][0]["message"]["content"]
                    return content.strip()
                else:
                    return "Thanks for messaging! Visit example-store.com or WhatsApp: +91 72001 62854"
        
        except Exception as e:
            logger.error(f"Groq general response error: {e}")
            return "Visit example-store.com for more info"
    
    async def generate_language_confirmation(self, language: str) -> str:
        """
        Generate language selection confirmation message
        
        Args:
            language: Selected language
        
        Returns:
            Confirmation message
        """
        confirmations = {
            "hindi": "Perfect! Hindi select kar lijiye. Bataiye, aaj main aapki kaise madad kar sakti hoon?",
            "telugu": "Perfect! Telugu select chesukunnaru. Eppudu sahayam cheyagalanu?",
            "tamil": "Perfect! Tamil select seythuttom. Eppadi udhavi seyyalam?",
            "kannada": "Perfect! Kannada select madikondu. Hege sahaya madali?",
            "malayalam": "Perfect! Malayalam select cheythu. Entha sahayam venam?",
            "english": "Perfect! English selected. How can I help you today?",
            "bengali": "Perfect! Bengali select kora hoyeche. Apnake kivabe sahajjo korte pari?",
            "marathi": "Perfect! Marathi select kela. Mi tumhala kashi madad karu shakte?",
            "gujarati": "Perfect! Gujarati select karyu. Hu tamne kem madad kari shaku?",
            "punjabi": "Perfect! Punjabi select kita. Main tuhadi ki madad kar sakdi haan?",
            "odia": "Perfect! Odia select hoigala. Mu apananku kemiti sahajya karibi?"
        }
        
        return confirmations.get(language.lower(), f"Great! {language.title()} selected. How can I help you?")
