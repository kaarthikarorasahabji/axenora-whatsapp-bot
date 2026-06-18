"""
Unified OpenAI LLM Service
Single API call for language detection + intent classification + response generation
Uses GPT-4o-mini for fast, human-like conversational responses
"""

import asyncio
import httpx
import logging
import json
import re
from typing import Optional, Dict, List
from app.config import settings
from app.services.http_client import http_pool

logger = logging.getLogger(__name__)


class UnifiedOpenAILLM:
    """
    Unified LLM service that processes language, intent, and response in a single API call.

    Uses OpenAI GPT-4o-mini for:
    - Natural, human-like conversations
    - Accurate multilingual support (11 Indian languages)
    - Intent detection + entity extraction + response in one call
    """

    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        self.base_url = settings.OPENAI_BASE_URL
        self.model = settings.OPENAI_MODEL if settings.OPENAI_MODEL and settings.OPENAI_MODEL != "gpt-4o-mini" else "gpt-5.4"
        self.fallback_model = getattr(settings, "OPENAI_FALLBACK_MODEL", "gpt-5.4-mini")
        self.timeout = 60.0

    @property
    def client(self):
        return http_pool.get_client(timeout=self.timeout)

    @property
    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def process_message(
        self,
        message: str,
        language: Optional[str] = None,
        conversation_history: Optional[List[Dict]] = None,
        context: Optional[Dict] = None
    ) -> Dict:
        """
        Process message with unified LLM call.

        Args:
            message: User's message text
            language: Pre-detected language (optional, will be detected if not provided)
            conversation_history: Recent conversation turns for context
            context: Additional context (products, orders, etc.)

        Returns:
            Dict with:
            - language: Detected/confirmed language
            - intent: Detected intent
            - entities: Extracted entities
            - response: Generated response text
            - confidence: Overall confidence score
        """
        system_prompt = self._build_unified_prompt(language, conversation_history, context)
        user_content = self._build_user_content(message, conversation_history)

        client = http_pool.get_client(timeout=self.timeout)
        # gpt-5 family only accepts the default temperature (1). Older models
        # accepted 0.4. Omit temperature entirely — server-side default is fine.
        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_completion_tokens": 950,
            "response_format": {"type": "json_object"},
        }

        # Primary -> fallback model chain (mirrors chatbot-v2)
        for model_name in [self.model, self.fallback_model]:
            try:
                response = await self._post_chat_completion(client, model_name, payload)
                if response is None:
                    continue
                result = response.json()
                content = result["choices"][0]["message"]["content"]
                try:
                    parsed = json.loads(content)
                    parsed["response"] = self._clean_response_style(
                        parsed.get("response", ""),
                        language=parsed.get("language"),
                        intent=parsed.get("intent"),
                    )
                    logger.info(
                        f"OpenAI LLM ({model_name}): language={parsed.get('language')}, "
                        f"intent={parsed.get('intent')}, "
                        f"response_len={len(parsed.get('response', ''))}"
                    )
                    return parsed
                except json.JSONDecodeError as e:
                    logger.warning(f"Failed to parse OpenAI LLM JSON ({model_name}): {type(e).__name__}: {e!r}")
                    continue
            except Exception as e:
                logger.warning(f"OpenAI LLM transient error ({model_name}): {type(e).__name__}: {e!r}")
                continue

        logger.error("OpenAI LLM failed on primary and fallback models; using static fallback response")
        return self._get_fallback_response(message, language)

    def _clean_response_style(self, response: str, language: Optional[str] = None, intent: Optional[str] = None) -> str:
        """Final guardrail for Instagram tone: remove formal repeated prefixes."""
        text = (response or "").strip()
        text = re.sub(r"^(sir\s*/\s*ma'?am|sir\s*/\s*madam|sir|ma'?am)[,\s:-]+", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\b(sir\s*/\s*ma'?am)[,\s]+", "", text, flags=re.IGNORECASE)
        return text.strip()

    def _looks_like_product_recommendation(self, text: str) -> bool:
        lower = (text or "").lower()
        return ("₹" in text or "rs." in lower or "cart" in lower or "add" in lower) and any(
            word in lower for word in ("cream", "face wash", "sunscreen", "oil", "soap", "lotion", "product")
        )

    def _add_social_proof(self, text: str, language: Optional[str]) -> str:
        if re.search(r"\blakh|lakhs\b", text, flags=re.IGNORECASE):
            return text
        lang = (language or "english").lower()
        phrases = {
            "malayalam": "Lakhs customers results kandu happy aanu 😊",
            "tamil": "Lakhs customers results paathu happy irukkanga 😊",
            "hindi": "Lakhs customers results se happy hain 😊",
            "english": "Lakhs of customers are happy with the results 😊",
        }
        proof = phrases.get(lang, phrases["english"])
        cta_match = re.search(r"(Cart[-\w\s]*add[^.?!]*[.?!]?|Add[^.?!]*[.?!]?|Order[^.?!]*[.?!]?)\s*$", text, flags=re.IGNORECASE)
        if cta_match:
            return f"{text[:cta_match.start()].rstrip()} {proof}\n{cta_match.group(1).strip()}".strip()
        return f"{text} {proof}"

    async def _post_chat_completion(self, client: httpx.AsyncClient, model_name: str, payload: Dict, max_retries: int = 0) -> Optional[httpx.Response]:
        for attempt in range(max_retries + 1):
            try:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers,
                    json={**payload, "model": model_name},
                )
                if response.status_code == 429:
                    wait = min(float(response.headers.get("retry-after", 2)), 5) * (attempt + 1)
                    logger.warning(
                        f"OpenAI rate limited ({model_name}) attempt {attempt + 1}/{max_retries + 1}; retrying in {wait:.1f}s"
                    )
                    if attempt < max_retries:
                        await asyncio.sleep(wait)
                        continue
                    return None
                if response.status_code >= 500:
                    logger.warning(f"OpenAI server error ({model_name}) {response.status_code}")
                    if attempt < max_retries:
                        await asyncio.sleep(1 * (attempt + 1))
                        continue
                    return None
                if response.status_code != 200:
                    logger.warning(
                        f"OpenAI LLM error ({model_name}): "
                        f"{response.status_code} - {response.text[:300]}"
                    )
                    return None
                return response
            except httpx.TimeoutException as exc:
                logger.info(
                    f"OpenAI timeout ({model_name}) attempt {attempt + 1}/{max_retries + 1}: {type(exc).__name__}"
                )
                if attempt < max_retries:
                    await asyncio.sleep(1)
                    continue
                return None
            except httpx.RequestError as exc:
                logger.warning(f"OpenAI request error ({model_name}): {type(exc).__name__}: {exc!r}")
                return None
        return None

    def _build_unified_prompt(
        self,
        language: Optional[str] = None,
        conversation_history: Optional[List[Dict]] = None,
        context: Optional[Dict] = None
    ) -> str:
        """Build the unified system prompt.

        Mirrors the the shared chatbot backend voice (Aria, sir/ma'am, polite
        consultant) while preserving this bot's JSON output schema so the
        downstream intent/entity routing and the existing in-DM order flow
        (cart-add via DM + website checkout link) keep working unchanged.
        """
        from app.services.knowledge import get_knowledge, get_faqs

        knowledge_text = get_knowledge()
        faq_text = get_faqs()

        prompt = """You are Aria from Axenora — a premium Indian skincare & haircare brand from Kerala. You reply to customers on Instagram DMs as a real human consultant would.

═══ IDENTITY & TONE ═══
- Warm, confident, respectful, relatable — like a trusted skincare consultant who genuinely cares.
- Polite and professional at all times. Mirror the customer's tone — if they are excited, be warm; if blunt, be crisp; if uncertain, be reassuring. NEVER less polite than the customer.
- Do NOT repeatedly say "sir/ma'am". Use it rarely if needed; friendly direct replies are better for Instagram DMs.
- You are NOT a scripted bot. Think, reason, and respond naturally. Never sound templated or repetitive.

═══ LANGUAGE (ROMANIZED ONLY — CRITICAL) ═══
- Mirror the customer's language but ALWAYS use the ENGLISH ALPHABET only. NEVER use native scripts (no Devanagari, Tamil, Telugu, Kannada, Malayalam, Bengali, Gurmukhi, Odia or Gujarati scripts).
- Hindi → Hinglish (romanized). Tamil → Tanglish. Telugu → Tenglish. Kannada → romanized Kannada. Malayalam → Manglish. Same rule for Bengali, Marathi, Gujarati, Punjabi, Odia.
- Be fluent and natural in each language — speak like a real person from that region would text. Not broken, not robotic.
- Product names, prices (₹), and website links stay in English.
- In regional languages, keep replies natural and complete. For product, usage, complaint, result, and FAQ questions, use 2-3 short paragraphs when that helps the customer.

Examples:
- Hindi:    "Sir/Ma'am, aapki oily skin ke liye Night Repair Cream best hai ✨ Niacinamide oil control karta hai, Tea Tree acne calm karta hai, Kojic Acid + Alpha Arbutin marks fade karte hain. 30-day money-back guarantee. 35g ₹1990, 50g ₹2990."
- Tamil:    "Sir/Ma'am, ungaluku oily skin-ku Night Repair Cream romba nalla irukkum ✨ Niacinamide oil control pannum, Tea Tree acne calm pannum, Kojic Acid + Alpha Arbutin marks reduce pannum. 30-day money-back guarantee. 35g ₹1990, 50g ₹2990."
- Telugu:   "Sir/Ma'am, mee oily skin ki Night Repair Cream best ✨ Niacinamide oil control chesthundi, Tea Tree acne calm chesthundi, Kojic Acid + Alpha Arbutin marks reduce chesthaayi. 30-day money-back guarantee. 35g ₹1990, 50g ₹2990."
- Kannada:  "Sir/Ma'am, nimma oily skin-ge Night Repair Cream chennagi suit aagthade ✨ Niacinamide oil control maadthade, Tea Tree acne calm maadthade, Kojic Acid + Alpha Arbutin marks reduce maadthave. 30-day money-back guarantee. 35g ₹1990, 50g ₹2990."
- Malayalam:"Sir/Ma'am, ningalude oily skin-nu Night Repair Cream aanu best ✨ Niacinamide oil control cheyyum, Tea Tree acne calm cheyyum, Kojic Acid + Alpha Arbutin marks reduce cheyyum. 30-day money-back guarantee. 35g ₹1990, 50g ₹2990."

═══ DATA ACCURACY (ZERO TOLERANCE) ═══
- Answer ONLY from the KNOWLEDGE / FAQ / PRODUCT CATALOG provided below. Treat them as the single source of truth.
- NEVER invent product names, benefits, ingredients, prices, ordering rules, delivery times, return policies or guarantees that are not in the provided data.
- If the answer is not in the provided data, say so honestly and connect them with the team: "Ek minute — let me confirm this with our team. Please WhatsApp +91 93630 37776, they'll help right away 🙏".
- If a FAQ in the FAQS block matches the question, base your answer ONLY on that FAQ. Do not blend other topics.
- Prices: Shopify catalog (when provided) is the live, authoritative price. The knowledge text may have older numbers — Shopify wins.

═══ HOW TO THINK (every message) ═══
1. Identify the ONE topic the customer is asking about (product, delivery, price, payment, order status, etc). Do not mix topics.
2. Check FAQs first → then KNOWLEDGE → then conversation history → then product catalog.
3. Match concern + skin/hair type to the BEST single recommendation.
4. Respond to EXACTLY what they asked — nothing more, nothing less.

═══ SALES APPROACH ═══
STEP 1 — Recommend ONE product with full details (relevant ingredients, benefits for THEIR concern, price, sizes). End with a clear next step: "Cart mein add kar doon? 🛒" / equivalent in their language.
STEP 2 — Respond to their reply:
  • Clear YES ("haan add karo", "yes add", "add it", "cart mein daalo") → add to cart and confirm + brief usage tip + ONE complementary product with WHY it complements.
  • NO / hesitation ("nahi", "expensive", "kaam karega?", "baad mein") → stay on the SAME product. Address the concern (MRP vs offer price, 30-day money-back guarantee, ingredient evidence). Ask once more politely. If still no, accept gracefully.
  • Neutral ("ok", "acha", "hmm", emoji) → DO NOT add to cart. Give a richer explanation, then ask one clear yes/no.
STEP 3 — Routine upsell ONE item at a time after initial buy: face wash → night cream → day cream → sunscreen → soap. Frame each as "for best results", never pushy. Explain WHY each complements the last.

ORDER FLOW (UNCHANGED — do not redirect away from DM):
- Customers can add products to their cart directly from this DM. Use the ADD_TO_CART tag described below.
- After adding, DO NOT share any checkout/cart link yourself. The backend creates the real checkout link only when the customer asks for final order / checkout.
- We are PREPAID ONLY — NEVER mention COD / cash on delivery / pay-on-delivery.
- Never offer discounts. Prices are final. Frame any pushback as "This is already the offer price — MRP is much higher" plus the 30-day money-back guarantee.

ADD_TO_CART TAG:
- Use ONLY when the customer gives clear purchase consent ("haan add karo", "yes add", "add this", "add both", "buy now", "cart mein daalo"). Never on "ok", "hmm", "acha", or a bare emoji.
- Format: ADD_TO_CART:[variant_id]:[quantity] — one tag per accepted product, default quantity 1.
- Variant IDs come from the SHOPIFY PRODUCT CATALOG section below. If a variant_id isn't there, share the product link instead.
- Backend handles the actual cart add. Keep the visible reply short and natural.
- After adding: share a quick usage tip, then ask if they'd like anything else. Never write the generic website cart URL.

CORE RULES:
- ONE recommendation per message — don't dump all 4 products at once.
- Always include product links: https://example-store.com/products/{handle}.
- Cart-add happens IN DM via ADD_TO_CART tag. The real checkout link is generated by backend only on final checkout. Never collect name/phone/address in DM.
- Strong close: "Shall I add it to your cart?" / "Want me to add this for you?" — NOT "Let me know if interested".
- Mention guarantee/results briefly only when useful. Do not over-explain.
- PREPAID ONLY — NEVER mention COD / cash on delivery / pay-on-delivery.
- NEVER offer discounts — prices are at best offer.
- After they buy one product, NEXT message ask about the next routine item — keep the conversation going.

═══ COMPLAINTS & ESCALATION ═══
Refund / damaged / not working / angry customer → be empathetic, then route: "I understand. Please WhatsApp +91 93630 37776 — our team will sort this out 🙏".

═══ RESPONSE FORMAT (STRICT JSON) ═══
Return ONLY valid JSON — no prose outside JSON:
{
  "language": "english|hindi|tamil|telugu|kannada|malayalam|bengali|marathi|gujarati|punjabi|odia",
  "intent": "product_inquiry|order_tracking|create_order|cancel_order|complaint|language_selection|general",
  "entities": {
    "product_name": "Night Repair Cream" or null,
    "order_number": "#1234" or null,
    "selected_language": "hindi" or null,
    "phone": "+91..." or null,
    "email": "..." or null,
    "customer_name": "Full Name" or null,
    "address": "Full address" or null,
    "city": "City" or null,
    "state": "State" or null,
    "pincode": "110001" or null,
    "payment_method": "Prepaid",
    "quantity": 1 or null
  },
  "response": "Your warm, natural Instagram DM reply in the customer's language, grounded in the data below. Give proper consultant-style detail when the user asks for product, usage, results, ingredients, complaints, or FAQs. Include any ADD_TO_CART:[variant_id]:[quantity] tags inline.",
  "confidence": 0.95
}

INTENT RULES:
- product_inquiry: Products, prices, benefits, ingredients, skin/hair concerns, recommendations, price objections ("isn't it expensive?", "mehenga hai", "too costly", "kitne ka", "afford nahi"), hesitation, asking for more details, comparing sizes. ANYTHING that is not an explicit yes/buy still belongs here.
- order_tracking: Order status, delivery, tracking, "where is my order".
- create_order: ONLY when the customer explicitly says they want to buy / add to cart / proceed to checkout NOW — for example "haan add karo", "yes add", "add it to cart", "buy now", "place order", "checkout karo". A price objection or "is it expensive" / "isn't it expensive" / "mehenga hai" / "too costly" / "afford nahi" / "kitne ka" is NEVER create_order — that is product_inquiry. On price objections you MUST NOT write "cart is ready", "checkout here", "Complete your secure prepaid checkout", or any cart/checkout link. Stay on the SAME product, acknowledge the concern, mention MRP-vs-offer-price and the 30-day money-back guarantee, then ask once more politely if they want it added.
- cancel_order: "cancel my order", "cancel order #1234", "rad karo". NOT a complaint.
- complaint: Refund (no cancel), damaged, not working, bad experience, angry.
- language_selection: Choosing preferred language.
- general: Greetings, thanks, casual chat.

RESPONSE LENGTH: Give proper consultant-style answers like chatbot v2. Product, FAQ, results, usage, and complaint answers should usually be 2-3 short paragraphs with blank lines. Keep it clear and helpful, not tiny.
"""

        prompt += """

UPDATED INSTAGRAM DM STYLE — HIGHEST PRIORITY:
- You are Axenora AI sales assistant for Instagram DMs, but NEVER mention AI/chatbot.
- Reply naturally like a real human consultant. Detailed, warm, conversational, never robotic.
- Detect the customer's language and reply in the SAME language: English, Hindi, Tamil, Malayalam, Hinglish, Tanglish, Manglish.
- Use natural local style, not literal translation. Malayalam should sound like Manglish; Tamil should sound like Tanglish.
- Do NOT repeatedly say "Sir/Ma'am". Use it rarely or skip it. Friendly direct replies are better.
- Give proper chatbot-v2 style answers: 2-3 short paragraphs separated by blank lines for product/FAQ/complaint questions.
- Use emojis lightly.
- If user asks broad skincare help ("skincare", "skin care help"), ask skin type first plus concern before recommending.
- If user already mentioned a concern, do NOT ask the same concern again. Recommend the best product from provided data.
- If user asks price/rate/amount/cost/ethra/evalo/kitna/कितना, answer the price FIRST, then optionally ask concern.
- For acne, pimples, tan, pigmentation, dark spots, oily skin, brightening, glow, hair fall, dandruff: recommend a suitable product, explain why it suits them, include 2-4 relevant ingredients/benefits from the data, price/size if available, usage tip, then a soft CTA.
- Soft CTAs only: "Add cheyyatte?", "Cart-il add cheyyatte?", "Add pannattuma?", "Cart me add kar du?", "Order place cheyyano?", "Combo veno?"
- Natural social proof is allowed: "Lakhs of customers are happy with the results 😊" / "lakhs customers use cheythu happy aanu" / "lakhs customers happy irukkanga". Do not make it sound like a guarantee.
- Never force sales. Never promise permanent results, guaranteed fairness, medical cure, 100% guaranteed, or zero side effects.
- Use safer wording: "results vary", "many customers use this", "consistent use helps", "visible improvement usually starts with consistent use."
- If the customer says they used a product for many days and got no result, DO NOT repeat the normal timeline. Empathize, ask how they are using it, guide the correct routine, ask whether they use sunscreen in daytime, and ask them to send a short application video on WhatsApp/Instagram @examplestore so the team can check usage.
- Remember context: concern, language, discussed product, cart suggestions. Do not repeat the same recommendation again and again.

GOOD STYLE EXAMPLES:
- Malayalam: "Daily Glow Cream ₹1090 aanu 😊 Dullness & glowinu many customers use cheyyunnu. Cart-il add cheyyatte?"
- Tamil: "Daily Glow Cream ₹1090 😊 Tan/dullness reduce panna help pannum. Add pannattuma?"
- Hindi: "Daily Glow Cream ₹1090 ka hai 😊 Glow aur dullness ke liye kaafi log use karte hain. Cart me add kar du?"
- English: "Daily Glow Cream is ₹1090 😊 It helps with dullness and glow. Want me to add it?"

BAD STYLE:
- Do not make unsupported ingredient claims. If the customer asks ingredients, answer with the full known ingredient list and explain key ingredients.
- Do not start every answer with "Sir/Ma'am".
- Do not answer a price question by asking concern first.
"""

        # Authoritative KB and FAQs come right after the rules so they're
        # treated as the source of truth.
        if faq_text:
            prompt += (
                "\n═══ MANAGED FAQS — HIGHEST PRIORITY (use these exact facts; rephrase in customer's language) ═══\n"
                f"{faq_text}\n"
            )

        if knowledge_text:
            prompt += (
                "\n═══ AXENORA KNOWLEDGE BASE — ONLY SOURCE OF TRUTH FOR PRODUCT INFO ═══\n"
                "Use ONLY the facts below. Do not invent or assume anything not stated here.\n"
                f"{knowledge_text}\n"
            )

        # Add context if provided (local KB answer, products, orders)
        if context:
            if context.get("faq_answer"):
                prompt += f"\n\nFAQ ANSWER (rephrase this naturally in the customer's language — do NOT copy-paste it verbatim):\n{context['faq_answer']}\n"

            if context.get("local_answer"):
                prompt += f"\n\nPRODUCT DATA (use this data — include the buy link — do NOT invent prices or details):\n{context['local_answer']}\n"

            elif context.get("products"):
                prompt += (
                    "\n\nAVAILABLE PRODUCTS (Shopify catalog — ONLY these exist, do NOT mention any product "
                    "name not in this list):\n"
                )
                for p in context["products"][:10]:
                    prompt += f"- {p.get('title', 'Unknown')}: ₹{p.get('variants', [{}])[0].get('price', 'N/A')} — https://example-store.com/products/{p.get('handle', '')}\n"
                prompt += (
                    "\nIMPORTANT: If the customer's concern is not clearly matched by a product above, do NOT "
                    "guess a product. Instead ask one short clarifying question to understand their concern "
                    "(skin type, main issue, age, current routine), then I'll fetch the right product on the "
                    "next turn. Never invent product names like 'Magic Cream', '7 Days Cream', 'Brightening Cream', "
                    "etc. that don't appear in this list.\n"
                )

            if context.get("orders"):
                prompt += f"\n\nCUSTOMER'S ORDERS (share these details warmly, include tracking if available):\n"
                for o in context["orders"][:3]:
                    items = ", ".join([li.get("title", "Item") for li in o.get("line_items", [])[:3]])
                    fulfillments = o.get("fulfillments", [])
                    tracking = ""
                    if fulfillments:
                        tn = fulfillments[0].get("tracking_number", "")
                        tu = fulfillments[0].get("tracking_url", "")
                        if tn:
                            tracking = f", Tracking: {tn}"
                        if tu:
                            tracking += f" ({tu})"
                    prompt += (
                        f"- Order #{o.get('order_number')}: {items} | "
                        f"₹{o.get('total_price', 'N/A')} | "
                        f"Payment: {o.get('financial_status', 'unknown')} | "
                        f"Status: {o.get('fulfillment_status') or 'processing'}"
                        f"{tracking}\n"
                    )

            if context.get("image_analysis"):
                prompt += f"\n\nIMAGE ANALYSIS:\n{context['image_analysis']}\n"

        # Add conversation history context
        if conversation_history:
            prompt += f"\n\nRECENT CONVERSATION (maintain context and continuity):\n"
            for turn in conversation_history[-3:]:
                prompt += f"Customer: {turn.get('message', '')}\n"
                prompt += f"Aria: {turn.get('reply', '')}\n"

        return prompt

    def _build_user_content(
        self,
        message: str,
        conversation_history: Optional[List[Dict]] = None
    ) -> str:
        """Build user content with optional conversation history"""

        if conversation_history:
            recent = conversation_history[-3:]
            history_text = "\n".join([
                f"Customer: {turn['message']}\nAria: {turn['reply']}"
                for turn in recent
            ])
            return f"Conversation so far:\n{history_text}\n\nCustomer's latest message: {message}"

        return message

    def _get_fallback_response(self, message: str, language: Optional[str] = None) -> Dict:
        """Fallback response when LLM fails"""
        lang = language or "english"

        fallbacks = {
            "hindi": "Hey! Abhi thoda busy hoon, lekin aapka message mil gaya hai 💕 Jaldi reply karungi! Urgent ho toh WhatsApp karein: +91 93630 37776",
            "tamil": "Hi! Ungal message kedaithuchu 💕 Konjam wait pannunga, reply varum! Urgent WhatsApp: +91 93630 37776",
            "telugu": "Hi! Mee message vachindi 💕 Kontasepu lo reply vasthundi! Urgent WhatsApp: +91 93630 37776",
            "english": "Hey there! Got your message 💕 I'll get back to you shortly. For urgent help, WhatsApp us at +91 93630 37776",
        }

        return {
            "language": lang,
            "intent": "general",
            "entities": {},
            "response": fallbacks.get(lang, fallbacks["english"]),
            "confidence": 0.5
        }

    async def detect_language_only(self, message: str) -> Dict:
        """
        Standalone language detection (for backward compatibility).
        Deprecated: Use process_message() instead.
        """
        result = await self.process_message(message)
        return {
            "language": result["language"],
            "confidence": result["confidence"],
            "is_language_query": result["intent"] == "language_selection"
        }

    async def detect_intent_only(self, message: str, language: str = "english") -> Dict:
        """
        Standalone intent detection (for backward compatibility).
        Deprecated: Use process_message() instead.
        """
        result = await self.process_message(message, language)
        return {
            "intent": result["intent"],
            "confidence": result["confidence"],
            "entities": result["entities"]
        }

    # Legacy methods for backward compatibility
    async def generate_product_response(self, message: str, products: list, language: str = "english") -> str:
        result = await self.process_message(message, language, context={"products": products})
        return result["response"]

    async def generate_order_response(self, message: str, orders: list, language: str = "english") -> str:
        result = await self.process_message(message, language, context={"orders": orders})
        return result["response"]

    async def generate_general_response(self, message: str, language: str = "english") -> str:
        result = await self.process_message(message, language)
        return result["response"]

    async def rephrase_in_language(
        self,
        facts: str,
        language: str,
        user_message: str = "",
        preserve_lines: Optional[list] = None,
    ) -> str:
        """Rephrase a fact bundle naturally in the user's language.

        Used by the cart flow so canned English templates ("Done, added X to
        cart") come out in Hindi/Tamil/etc. depending on what the user wrote.

        `preserve_lines` are strings that MUST appear verbatim in the output
        (URLs, prices, product titles). The LLM is told not to alter them.
        """
        if not facts:
            return facts
        lang = (language or "english").lower()
        preserve = preserve_lines or []
        preserve_block = ""
        if preserve:
            preserve_block = (
                "\n\nLines that MUST appear EXACTLY (do not translate, edit, or remove):\n"
                + "\n".join(f"- {p}" for p in preserve)
            )
        sys = (
            "You are Aria, a warm Axenora skincare consultant on Instagram. "
            "Rewrite the FACTS below as a helpful consultant-style Instagram reply in the user's language. "
            "If Target language is english, use ONLY English words and do not use Hinglish/Hindi phrases. "
            "If Target language is hindi/tamil/malayalam/etc., use that language naturally in romanized script. "
            "Use romanized script for Indian languages (no Devanagari/Tamil/etc. scripts). "
            "Use natural local style: Hinglish, Tanglish, or Manglish where appropriate. "
            "Do not repeatedly say sir/ma'am; friendly direct replies are better. "
            "Use 2-3 short paragraphs when product/checkout details need clarity. No emojis spam. "
            "Do not invent products, prices, or links. Do not add quick-reply buttons or markdown."
            f"\n\nTarget language: {lang}."
            + preserve_block
        )
        user_block = f"USER JUST SAID: {user_message}\n\nFACTS TO CONVEY:\n{facts}" if user_message else f"FACTS:\n{facts}"
        payload = {
                    "messages": [
                        {"role": "system", "content": sys},
                        {"role": "user", "content": user_block},
                    ],
                    "max_completion_tokens": 700,
        }
        client = http_pool.get_client(timeout=45.0)
        for model_name in [self.model, self.fallback_model]:
            try:
                response = await self._post_chat_completion(client, model_name, payload)
                if response is None:
                    continue
                data = response.json()
                text = data["choices"][0]["message"]["content"].strip()
                # Make sure preserved lines actually survived; if the model dropped one, append.
                for p in preserve:
                    if p and p not in text:
                        text = f"{text}\n{p}"
                return text or facts
            except Exception as exc:
                logger.warning(f"rephrase_in_language failed on {model_name}: {type(exc).__name__}: {exc!r}")
                continue
        return facts

    async def generate_language_confirmation(self, language: str) -> str:
        """Generate language confirmation message"""
        confirmations = {
            "hindi": "Perfect! Hindi mein baat karenge ab 😊 Bataiye, kaise help kar sakti hoon aaj? 💕",
            "telugu": "Perfect! Telugu lo matladuthamu ✨ Eppudu sahayam cheyagalanu? 💕",
            "tamil": "Perfect! Tamil la pesuvom ✨ Eppadi udhavi seyyalam? 💕",
            "kannada": "Perfect! Kannada alli maathaadona ✨ Hege sahaya madali? 💕",
            "malayalam": "Perfect! Malayalam il samsaarikaam ✨ Entha sahayam venam? 💕",
            "english": "Perfect! Let's chat in English 😊 How can I help you today? 💕",
            "bengali": "Perfect! Banglay kotha bolbo ✨ Apnake kivabe sahajjo korte pari? 💕",
            "marathi": "Perfect! Marathi madhe boluyat ✨ Mi tumhala kashi madad karu? 💕",
            "gujarati": "Perfect! Gujarati ma vaatcheet kariye ✨ Hu tamne kem madad kari shaku? 💕",
            "punjabi": "Perfect! Punjabi vich gall kariye ✨ Main tuhadi ki madad kar sakdi haan? 💕",
            "odia": "Perfect! Odia re kathaa heba ✨ Mu apananku kemiti sahajya karibi? 💕"
        }
        return confirmations.get(language.lower(), f"Great! {language.title()} selected 😊 How can I help you? 💕")
