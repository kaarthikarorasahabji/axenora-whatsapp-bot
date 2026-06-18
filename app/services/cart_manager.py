"""
Instagram DM cart session manager.

Keeps one cart per Instagram sender id and only creates a checkout link when
the customer is ready.
"""

import json
import logging
import re
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.services.product_kb import PRODUCTS

logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS = (60 * 60) + (10 * 60) + (60 * 60)
CHECKED_OUT_SESSION_TTL_SECONDS = SESSION_TTL_SECONDS


CartItem = Dict[str, Any]
CartSession = Dict[str, Any]


INTENT_PRODUCT_SEARCH = "product_search"
INTENT_ADD_YES = "add_confirmation_yes"
INTENT_ADD_NO = "add_confirmation_no"
INTENT_SHOW_BENEFITS = "show_benefits"
INTENT_CHECKOUT = "checkout"
INTENT_ADD_MORE = "add_more"
INTENT_REMOVE_ITEM = "remove_item"
INTENT_UPDATE_QUANTITY = "update_quantity"
INTENT_PRICE_OBJECTION = "price_objection"
INTENT_BULK_ADD = "bulk_add"
INTENT_UNKNOWN = "unknown"


# Number words → integer. Lowercase only.
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "ek": 1, "do": 2, "dho": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
    "ondu": 1, "eradu": 2, "muru": 3,
    "oru": 1, "rendu": 2, "moonu": 3,
    "okati": 1, "rendu_te": 2,
}


def parse_quantity_request(message: str) -> Optional[Tuple[int, str]]:
    """Extract quantity + product phrase from a free-form 'add N of X' message.

    Returns (qty, product_phrase) or None. Caps qty at 20 to avoid abuse.

    Matches phrases like:
      "3 packets of daily glow cream"
      "i want 2 night repair cream"
      "add 5 face wash to my cart"
      "do tin night cream"  (Hindi: 2)
      "3x sunscreen"
      "three soaps"
    """
    if not message:
        return None
    text = message.strip().lower()

    # Strip leading filler so the number lands at the start of the residue.
    text = re.sub(
        r"^(please\s+|kindly\s+|i\s+want\s+to\s+order\s+|i\s+need\s+to\s+order\s+|want\s+to\s+order\s+|need\s+to\s+order\s+|i\s+want\s+|i\s+need\s+|i\s+would\s+like\s+|i'?d\s+like\s+|add\s+|give\s+me\s+|gimme\s+|mujhe\s+|chahiye\s+|order\s+|send\s+me\s+|send\s+|ship\s+me\s+|deliver\s+me\s+|book\s+|buy\s+|get\s+me\s+|bhejo\s+|bhej\s+do\s+|de\s+do\s+|chahiye\s+)+",
        "",
        text,
    )

    qty = None
    # Digit form: "3", "3x", "3 packets of X", "3 pcs X"
    # Note the unit token and the trailing "of" are both optional and can stack.
    unit_re = r"(?:x|pcs?|pieces?|packets?|packs?|bottles?|tubes?|jars?|nos?\.?)"
    m = re.match(
        rf"^(\d{{1,3}})\s*(?:{unit_re}\s+)?(?:of\s+)?(.+)$",
        text,
    )
    if m:
        qty = int(m.group(1))
        rest = m.group(2)
        # "35 g Night Repair Cream" / "200 ml hair oil" is a size selection,
        # not a request for 35 or 200 units.
        if re.match(r"^(?:g|gm|gms|ml)\b", rest.strip()):
            return None
    else:
        # Word form: "three packets of ..."
        for word, n in _NUMBER_WORDS.items():
            wm = re.match(
                rf"^{re.escape(word)}\s+(?:{unit_re}\s+)?(?:of\s+)?(.+)$",
                text,
            )
            if wm:
                rest_candidate = wm.group(1)
                # If the rest starts with a digit, the leading "word" was just
                # a stray verb (e.g. "do 5 sunscreens" — "do" is Hindi 2 but
                # the real qty is the digit 5 that follows). Defer to the
                # digit form by stripping the verb and re-running.
                if re.match(r"^\d", rest_candidate):
                    digit_m = re.match(
                        rf"^(\d{{1,3}})\s*(?:{unit_re}\s+)?(?:of\s+)?(.+)$",
                        rest_candidate,
                    )
                    if digit_m:
                        qty = int(digit_m.group(1))
                        rest = digit_m.group(2)
                        break
                qty = n
                rest = rest_candidate
                break

    if qty is None or qty < 1:
        return None
    if qty > 20:
        qty = 20

    # Strip trailing "to my cart" / "in cart" noise.
    rest = re.sub(r"\s+(to\s+(?:my\s+)?cart|in\s+(?:my\s+)?cart|please|now)\s*$", "", rest).strip()
    rest = re.sub(r"[?.!,;:]+$", "", rest).strip()
    if not rest or len(rest) < 3:
        return None
    return qty, rest


# Multilingual price-objection triggers shared with app.main._is_price_objection.
# Used to short-circuit cart-flow intent detection so we never accidentally
# treat "isn't it expensive?" as an add-to-cart confirmation.
PRICE_OBJECTION_TRIGGERS = (
    # English
    "expensive", "costly", "too much", "too costly", "too expensive",
    "isnt it", "isn't it", "is it expensive", "is it costly",
    "afford", "out of budget", "over budget", "budget nahi",
    "discount", "offer kuch",
    # Hindi / Hinglish
    "mehenga", "mehnga", "mehngi", "mahanga", "kitne ka", "kitna",
    "daam", "daami", "keemat", "mongha", "mahangi",
    # Tamil
    "viladhi", "vilai athigam", "vilai jasthi", "vilai kooduthal",
    "vela kooduthal", "expensive aanu", "vilai athikam",
    # Telugu
    "ekkuva", "ekuva", "khareeda", "vilavu ekkuva", "khareedu",
    # Kannada
    "jaasti", "jaastee", "tumba", "bele jaasti", "bele heccu",
    # Malayalam
    "vila kooduthal", "vela kooduthal mlm", "mooly", "mooly kooduthal",
    # Marathi
    "mahag", "mahagacha", "khoop mahag",
    # Bengali
    "khub beshi", "daam beshi", "bhishon daam",
    # Gujarati
    "ghani mongha", "bahu mongha",
    # Punjabi
    "mehnga hai punjabi", "bahut mehnga",
    # Odia
    "bahut daam", "anek daam",
)


def is_price_objection_text(message: str) -> bool:
    """Multilingual price-objection detector. Single source of truth.

    Mirrors app.main._is_price_objection — kept in cart_manager so
    detect_intent can short-circuit deterministically before any
    fuzzy keyword matching kicks in.
    """
    if not message:
        return False
    text = message.lower()
    return any(trigger in text for trigger in PRICE_OBJECTION_TRIGGERS)


def is_explicit_cart_product_request(message: str) -> bool:
    """True only when a product-search message is clearly asking to add/buy/order."""
    normalized = re.sub(r"[^a-z0-9\s]", " ", (message or "").lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return any(
        re.search(rf"\b{re.escape(phrase)}\b", normalized)
        for phrase in (
            "add", "add this", "add it", "cart", "order", "buy", "purchase",
            "checkout", "book", "send me", "give me", "i want to order",
            "cart mein", "cart la", "cart lo",
        )
    )


class CartManager:
    def __init__(self):
        self._sessions: Dict[str, CartSession] = {}
        self._tokens: Dict[str, str] = {}
        self._product_cache: Dict[str, CartItem] = {}
        self._redis = None
        # Live Shopify pricing cache: { "night repair 35": "1990", "night repair 50": "2990" }
        # Refreshed every _PRICE_CACHE_TTL_SECONDS to stay in sync with the store.
        self._price_cache: Dict[str, str] = {}
        self._price_cache_loaded_at: Optional[datetime] = None
        self._PRICE_CACHE_TTL_SECONDS = 86400  # one worker-day; refreshed on Space restart

    async def refresh_live_prices(self, shopify_client) -> None:
        """Refresh the live-price cache from Shopify products.json. Idempotent."""
        if not shopify_client:
            return
        now = datetime.utcnow()
        if (self._price_cache_loaded_at
                and (now - self._price_cache_loaded_at).total_seconds() < self._PRICE_CACHE_TTL_SECONDS
                and self._price_cache):
            return
        try:
            products = await shopify_client.get_products(limit=100)
        except Exception as exc:
            logger.warning("Could not refresh live prices from Shopify: %s", exc)
            return
        fresh: Dict[str, str] = {}
        for product in products or []:
            title = (product.get("title") or "").lower()
            for variant in product.get("variants", []) or []:
                variant_title = (variant.get("title") or "").lower()
                price = variant.get("price")
                if price is None:
                    continue
                # Normalize float-style prices to plain integer rupees when possible.
                try:
                    fnum = float(price)
                    price_str = f"{int(fnum)}" if fnum.is_integer() else f"{fnum:.2f}"
                except Exception:
                    price_str = str(price)
                # Key by full title and by (title, variant) so format_product_prompt
                # can grab Night Repair 35g vs 50g distinctly.
                fresh[title] = price_str
                fresh[f"{title}|{variant_title}"] = price_str
        if fresh:
            self._price_cache = fresh
            self._price_cache_loaded_at = now
            logger.info("Refreshed live Shopify price cache (%d entries)", len(fresh))

    def get_live_price(self, product_title: str, variant_title: str = "") -> Optional[str]:
        """Return cached live Shopify price for a product/variant, or None.

        For variant lookups we accept partial matches against the variant title:
        Shopify often labels variants as "35 gms" / "50 gms" rather than the
        bare "35g" / "50g" tokens we look up with. Match on the numeric size
        token if present, otherwise on full substring.
        """
        if not self._price_cache:
            return None
        title = (product_title or "").lower()
        variant = (variant_title or "").lower()

        # Extract size digits (e.g. "35g" -> "35") for fuzzy variant matching.
        size_digits = re.search(r"\d+", variant)
        size_token = size_digits.group(0) if size_digits else ""

        if variant:
            # Exact key first
            key = f"{title}|{variant}"
            if key in self._price_cache:
                return self._price_cache[key]
            # Fuzzy: scan all variant-scoped keys for this product title,
            # match on the size digit token (e.g. "35").
            for key, price in self._price_cache.items():
                if "|" not in key:
                    continue
                k_title, _, k_variant = key.partition("|")
                if title not in k_title and k_title not in title:
                    continue
                if size_token and size_token in k_variant:
                    return price

        # Title-only fallback: try title contains-match (non-variant keys)
        for key, price in self._price_cache.items():
            if "|" in key:
                continue
            if title in key or key in title:
                return price
        return None

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        if not settings.REDIS_URL:
            return None
        try:
            from redis.asyncio import from_url

            self._redis = from_url(settings.REDIS_URL, decode_responses=True)
            await self._redis.ping()
            return self._redis
        except Exception as exc:
            logger.warning("Redis unavailable for cart sessions, using memory: %s", exc)
            self._redis = False
            return None

    def _new_session(self, ig_user_id: str) -> CartSession:
        now = datetime.utcnow().isoformat()
        return {
            "igUserId": ig_user_id,
            "items": [],
            "rejectedUpsells": [],
            "lastSuggestedProductId": None,
            "status": "browsing",
            "createdAt": now,
            "updatedAt": now,
            "cartTouched": False,
        }

    async def get_or_create_cart_session(self, ig_user_id: str) -> CartSession:
        redis = await self._get_redis()
        key = f"ig_cart:{ig_user_id}"
        if redis:
            raw = await redis.get(key)
            if raw:
                session = json.loads(raw)
                self._sessions[ig_user_id] = session
                return session

        session = self._sessions.get(ig_user_id)
        if session:
            try:
                updated = datetime.fromisoformat(session.get("updatedAt", session.get("createdAt", "")))
                if (datetime.utcnow() - updated).total_seconds() > self._ttl_for_session(session):
                    self._sessions.pop(ig_user_id, None)
                    session = None
            except Exception:
                self._sessions.pop(ig_user_id, None)
                session = None
        if not session:
            session = self._new_session(ig_user_id)
            await self.save_session(session)
        return session

    async def save_session(self, session: CartSession) -> None:
        session["updatedAt"] = datetime.utcnow().isoformat()
        redis = await self._get_redis()
        if redis:
            await redis.set(
                f"ig_cart:{session['igUserId']}",
                json.dumps(session),
                ex=self._ttl_for_session(session),
            )
        self._sessions[session["igUserId"]] = session

    async def clear_session(self, ig_user_id: str) -> None:
        redis = await self._get_redis()
        if redis:
            await redis.delete(f"ig_cart:{ig_user_id}")
        self._sessions.pop(ig_user_id, None)

    def _ttl_for_session(self, session: CartSession) -> int:
        if session.get("status") == "checked_out":
            return CHECKED_OUT_SESSION_TTL_SECONDS
        return SESSION_TTL_SECONDS

    def detect_intent(self, message: str, payload: Optional[str] = None) -> str:
        text = (payload or message or "").strip().lower()
        normalized = re.sub(r"[^a-z0-9\s_]", " ", text)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        tokens = set(normalized.split())

        quick_reply_map = {
            "cart_add_yes": INTENT_ADD_YES,
            "cart_add_no": INTENT_ADD_NO,
            "cart_show_benefits": INTENT_SHOW_BENEFITS,
            "cart_checkout": INTENT_CHECKOUT,
            "cart_skip": INTENT_ADD_NO,
            "cart_add_more": INTENT_ADD_MORE,
        }
        if normalized in quick_reply_map:
            return quick_reply_map[normalized]

        # Price-objection short-circuit. Must run BEFORE checkout/add
        # keyword matching because messages like "ok but is it expensive?"
        # contain an affirmative word but are actually objections.
        if is_price_objection_text(text):
            return INTENT_PRICE_OBJECTION

        # Bulk-add: "3 packets of daily glow cream", "i want 2 night repair"
        # Only fire when the parsed product phrase actually contains a
        # product hint — otherwise "2 minutes" or "3 weeks" misfires.
        bulk = parse_quantity_request(text)
        if bulk:
            _qty, phrase = bulk
            if any(kw in phrase for kw in (
                "cream", "wash", "sunscreen", "oil", "soap", "lip", "lotion",
                "serum", "scrub", "moisturizer", "toner", "balm",
                "glow", "magic", "brightening", "botanical", "hydrogel",
                "brightening", "night", "day", "strawberry", "axenora",
            )):
                return INTENT_BULK_ADD

        checkout_phrases = [
            "checkout", "order now", "no more", "final", "place order",
            "send link", "buy now", "share the cart", "share cart link",
            "cart link", "payment link", "link to pay", "pay now",
            "cart la share", "share panniduren", "link bhejo", "link share",
            "checkuot", "check out",
        ]
        add_reference_phrases = [
            "add this", "add that", "add it", "add this one", "add that one",
            "yes add this", "yes add that", "haan add this", "haan add that",
        ]
        checkout_requested = any(word in normalized for word in checkout_phrases)
        if (
            any(re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in add_reference_phrases)
            and checkout_requested
        ):
            return INTENT_ADD_YES

        product_add_checkout_hints = (
            "cream", "face wash", "sunscreen", "oil", "soap", "lip", "lotion",
            "serum", "scrub", "moisturizer", "toner", "glow", "magic",
            "brightening", "hydrogel", "night repair", "day cream", "night cream",
        )
        if checkout_requested and "add" in tokens and any(hint in normalized for hint in product_add_checkout_hints):
            return INTENT_PRODUCT_SEARCH

        if checkout_requested:
            return INTENT_CHECKOUT

        no_phrases = [
            "skip", "not now", "don't add", "dont add", "do not add",
            "don t add", "don t add that",
            "don't add that", "dont add that", "do not add that",
            "i didnt ask you to add", "i didn't ask you to add",
            "i did not ask you to add", "i didnt ask to add",
            "i didn't ask to add", "i did not ask to add",
            "i dont want to add", "i don't want to add",
            "nahi chahiye", "venda", "vendam", "vedda", "beda", "matram",
            "no thanks", "no thank", "leave it", "rehne do",
            "undo", "undo it", "undo that", "undo cheyyu", "undo pannu",
        ]
        if any(word in normalized for word in no_phrases) or normalized in {"no", "nope", "na"}:
            return INTENT_ADD_NO

        # Romanized affirmatives across hindi/tamil/telugu/kannada/malayalam
        add_phrases = [
            "yes", "yeah", "yep", "yup",
            "add it", "add this", "add to cart", "add karo", "add kar do",
            "add kardo", "add krdo", "add karna", "cart me add",
            "cart mein add", "cart me daal", "cart mein daal",
            "okay add", "ok add", "sure add", "add panniduren", "add pannu",
            "add cheyyu", "add maadu", "add kar dena",
            "haan", "haa", "han", "ji haan", "bilkul", "theek hai", "thik hai",
            "sari", "seri", "aamam", "aam",
            "sare", "sariga", "ayithe", "ayyithe",
            "agbahudu", "sari add", "ok karo",
            "aakam", "aakatte", "cheyyam", "cheyyaam", "cheyam",
            "venam", "venum", "vennam", "want venam",
        ]
        if any(re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in add_phrases):
            return INTENT_ADD_YES

        if any(word in normalized for word in ["benefit", "details", "tell me", "show benefits", "kya hai", "epdi work"]):
            return INTENT_SHOW_BENEFITS

        if any(word in normalized for word in ["remove", "delete", "hata do", "nikal", "edukku"]):
            return INTENT_REMOVE_ITEM
        if any(word in normalized for word in ["quantity", "qty", "make it", "increase", "decrease"]):
            return INTENT_UPDATE_QUANTITY

        product_keywords = [
            "add", "need", "want", "show", "chahiye", "venum", "kavali",
            "cream", "face wash", "sunscreen", "oil", "soap", "lip", "lotion",
            "serum", "scrub", "moisturizer", "toner",
            "acne", "pimple", "spots", "scar", "dark", "karuppu", "kale",
            "tan", "tanning", "glow", "bright", "fair", "brightening",
            "oily", "dry skin", "skincare", "skin", "routine",
            "night cream", "day cream", "brightening",
        ]
        if any(word in normalized for word in product_keywords):
            return INTENT_PRODUCT_SEARCH
        return INTENT_UNKNOWN

    async def search_product(self, query: str, shopify_client=None) -> Optional[CartItem]:
        local_hint = self._best_local_match(query)
        products = []
        if shopify_client:
            try:
                products = await shopify_client.get_products(limit=50)
            except Exception as exc:
                logger.warning("Shopify product search failed, using local catalog: %s", exc)

        if products:
            match = self._best_shopify_match(query, products, preferred_title=(local_hint or {}).get("title"))
            if match:
                return match

        return local_hint

    async def get_variant_options_for_query(self, query: str, shopify_client=None) -> Optional[Dict[str, Any]]:
        """Return variant choices when a product match has multiple size variants."""
        if not shopify_client:
            return None
        try:
            products = await shopify_client.get_products(limit=50)
        except Exception as exc:
            logger.warning("Shopify variant lookup failed: %s", exc)
            return None

        query_terms = set(self._terms(query))
        best: Tuple[int, Optional[Dict]] = (0, None)
        for product in products:
            title_terms = set(self._terms(product.get("title", "")))
            handle_terms = set(self._terms(product.get("handle", "")))
            score = len(query_terms.intersection(title_terms)) * 5 + len(query_terms.intersection(handle_terms)) * 3
            if score > best[0]:
                best = (score, product)
        product = best[1]
        if not product or best[0] <= 0:
            return None
        variants = [
            variant for variant in (product.get("variants") or [])
            if (variant.get("title") or "").lower() != "default title"
        ]
        if len(variants) <= 1:
            return None
        return {
            "title": product.get("title") or "this product",
            "variants": variants,
        }

    def _best_shopify_match(self, query: str, products: List[Dict], preferred_title: Optional[str] = None) -> Optional[CartItem]:
        query_terms = set(self._terms(query))
        preferred_terms = set(self._terms(preferred_title or ""))
        best: Tuple[int, Optional[Dict]] = (0, None)
        for product in products:
            title_terms = set(self._terms(product.get("title", "")))
            handle_terms = set(self._terms(product.get("handle", "")))
            body_terms = set(self._terms(re.sub("<[^<]+?>", " ", product.get("body_html") or "")))
            score = (
                len(query_terms.intersection(title_terms)) * 5
                + len(query_terms.intersection(handle_terms)) * 3
                + len(query_terms.intersection(body_terms))
                + len(preferred_terms.intersection(title_terms)) * 4
                + len(preferred_terms.intersection(handle_terms)) * 2
            )
            if "glow" in query_terms and "fresh" in title_terms:
                score += 10
            if "pro" in preferred_terms and "magic" in preferred_terms and {"pro", "magic"}.issubset(title_terms):
                score += 10
            if score > best[0]:
                best = (score, product)

        if not best[1]:
            return None

        product = best[1]
        variant = self._select_shopify_variant(product, query=query, preferred_title=preferred_title)
        image = (product.get("image") or {}).get("src") or ""
        title = product.get("title") or "Axenora Product"
        variant_title = variant.get("title") or ""
        if len(product.get("variants") or []) > 1 and variant_title and variant_title.lower() != "default title":
            # Shopify product titles sometimes say "100ml and 200ml"; the DM/cart
            # must show the exact selected variant so one "yes add that" cannot
            # look like both variants were added.
            title = re.sub(r"\b\d+\s*(?:ml|gms?|gm|g)\b", "", title, flags=re.IGNORECASE)
            title = re.sub(r"\s+", " ", title).strip(" -|")
            if variant_title.lower() not in title.lower():
                title = f"{title} {variant_title}".strip()
        elif variant_title and variant_title.lower() != "default title" and variant_title.lower() not in title.lower():
            title = f"{title} {variant_title}"
        cache_key = f"{product.get('id') or product.get('handle') or product.get('title')}:{variant.get('id') or variant_title}"
        item = {
            "productId": str(cache_key),
            "variantId": str(variant.get("id") or ""),
            "title": title,
            "quantity": 1,
            "price": float(variant.get("price") or 0),
            "imageUrl": image,
            "benefits": self._short_benefits(product.get("body_html") or ""),
        }
        if item["variantId"]:
            self._product_cache[item["productId"]] = item
            return item
        return None

    def _select_shopify_variant(self, product: Dict, query: str = "", preferred_title: Optional[str] = None) -> Dict:
        variants = product.get("variants") or [{}]
        if len(variants) <= 1:
            return variants[0]

        text = f"{query or ''} {preferred_title or ''}".lower()
        size_digits = re.findall(r"\d+", text)
        for size in size_digits:
            for variant in variants:
                variant_title = (variant.get("title") or "").lower()
                if size in variant_title:
                    return variant

        # Prefer an available variant when Shopify returns one first.
        for variant in variants:
            if variant.get("available", True):
                return variant
        return variants[0]

    def _best_local_match(self, query: str) -> Optional[CartItem]:
        query_terms = set(self._terms(query))
        normalized = " ".join(query_terms)
        raw_query = (query or "").lower()
        requested_sizes = re.findall(r"\b(\d{2,3})\s*(ml|gms?|gm|g)\b", (query or "").lower())

        exact_product_hints = (
            ("day bright cream", "Brightening Day Cream 20 gms"),
            ("bright booster brightening face wash", "Bright Booster Brightening Face Wash 70 ml"),
            ("brightening face wash", "Bright Booster Brightening Face Wash 70 ml"),
            ("hydrogel sunscreen", "Hydrogel Sunscreen SPF 50+++ 20 gms"),
        )
        for phrase, target_name in exact_product_hints:
            if phrase in raw_query:
                for product in PRODUCTS:
                    if product.get("name", "").lower() == target_name.lower():
                        return self._product_to_cart_item(product)

        if requested_sizes:
            for product in PRODUCTS:
                product_name = product.get("name", "")
                product_terms = set(self._terms(product_name))
                if not query_terms.intersection(product_terms):
                    continue
                product_size_text = f"{product_name} {product.get('size', '')}".lower()
                for amount, unit in requested_sizes:
                    if re.search(rf"\b{re.escape(amount)}\s*{unit}", product_size_text, flags=re.IGNORECASE):
                        return self._product_to_cart_item(product)

        # Night Repair Cream 50g is our hero recommendation for the broad "I have
        # a skin concern" intent. Night Repair Cream 35g is the cheaper alternate
        # we surface when the user asks for "smaller", "cheaper" or "35".
        wants_smaller = any(
            kw in f"{normalized} {raw_query}" for kw in {
                "smaller", "small", "less", "cheaper", "cheap", "lower",
                "budget", "35", "thirty five", "alternative", "other option",
                "another option", "different size", "smaller size",
            }
        )
        wants_larger = any(kw in f"{normalized} {raw_query}" for kw in {"bigger", "larger", "50", "fifty"})
        hero_concerns = {
            "cream", "acne", "pimple", "spots", "spot", "scar",
            "pigmentation", "tan", "tanning", "dark", "dull",
            "glow", "bright", "brightening", "fair", "fairness",
            "brightening", "uneven", "neck", "men", "women", "skincare",
            "routine", "magic", "pro",
        }
        hero_match = hero_concerns.intersection(query_terms)

        if hero_match and not wants_smaller:
            target_name = "night repair cream 50 gms"
            for product in PRODUCTS:
                if product.get("name", "").lower() == target_name:
                    return self._product_to_cart_item(product)

        if wants_smaller and hero_match:
            target_name = "night repair cream 35 gms"
            for product in PRODUCTS:
                if product.get("name", "").lower() == target_name:
                    return self._product_to_cart_item(product)

        best: Tuple[int, Optional[Dict]] = (0, None)
        for product in PRODUCTS:
            title_terms = set(self._terms(product.get("name", "")))
            concern_terms = set(self._terms(" ".join(product.get("skin_concern", []))))
            body_terms = set(self._terms(" ".join([
                product.get("category", ""),
                product.get("benefits", ""),
            ])))
            score = (
                len(query_terms.intersection(title_terms)) * 5
                + len(query_terms.intersection(concern_terms)) * 3
                + len(query_terms.intersection(body_terms))
            )
            if "glow" in query_terms and product.get("name", "").lower().startswith("daily glow"):
                score += 10
            # Tie-breaker: prefer Night Repair 50g over 35g when sizes tie
            if product.get("name", "").lower() == "night repair cream 50 gms" and not wants_smaller:
                score += 2
            if score > best[0]:
                best = (score, product)

        if not best[1]:
            return None
        return self._product_to_cart_item(best[1])

    def _product_to_cart_item(self, product: Dict) -> CartItem:
        item = {
            "productId": self._slug(product["name"]),
            "variantId": "",
            "title": product["name"],
            "quantity": 1,
            "price": float(product.get("price") or 0),
            "imageUrl": "",
            "benefits": product.get("benefits", ""),
        }
        self._product_cache[item["productId"]] = item
        return item

    async def add_item_to_cart(self, ig_user_id: str, item: CartItem, quantity: int = 1) -> CartSession:
        session = await self.get_or_create_cart_session(ig_user_id)
        variant_id = str(item.get("variantId") or "")
        product_id = str(item.get("productId") or "")
        for existing in session["items"]:
            if str(existing.get("variantId") or "") == variant_id and str(existing.get("productId") or "") == product_id:
                existing["quantity"] = int(existing.get("quantity", 1)) + quantity
                await self.save_session(session)
                return session

        line = {
            "productId": product_id,
            "variantId": variant_id,
            "title": item.get("title") or "Axenora Product",
            "quantity": quantity,
            "price": float(item.get("price") or 0),
            "imageUrl": item.get("imageUrl") or "",
        }
        session["items"].append(line)
        session["cartTouched"] = True
        await self.save_session(session)
        return session

    async def remove_item_from_cart(self, ig_user_id: str, variant_id: str) -> CartSession:
        session = await self.get_or_create_cart_session(ig_user_id)
        session["items"] = [item for item in session["items"] if str(item.get("variantId")) != str(variant_id)]
        await self.save_session(session)
        return session

    async def update_item_quantity(self, ig_user_id: str, variant_id: str, quantity: int) -> CartSession:
        session = await self.get_or_create_cart_session(ig_user_id)
        for item in session["items"]:
            if str(item.get("variantId")) == str(variant_id):
                item["quantity"] = max(1, quantity)
        await self.save_session(session)
        return session

    async def suggest_complementary_product(
        self,
        cart_items: List[CartItem],
        latest_product: CartItem,
        shopify_client=None,
        rejected_product_ids: Optional[List[str]] = None,
    ) -> Optional[CartItem]:
        latest_title = (latest_product.get("title") or "").lower()
        rejected = {str(product_id) for product_id in (rejected_product_ids or []) if product_id}

        if any(word in latest_title for word in ["cream", "glow", "magic", "brightening", "tan"]):
            candidates = ["hydrogel sunscreen", "brightening face wash", "sunscreen"]
        else:
            return None

        existing_titles = " ".join(item.get("title", "").lower() for item in cart_items)
        existing_product_ids = {str(item.get("productId")) for item in cart_items if item.get("productId")}
        for candidate in candidates:
            if candidate not in existing_titles:
                product = await self.search_product(candidate, shopify_client=shopify_client)
                if not product:
                    continue
                product_id = str(product.get("productId") or "")
                if product_id and (product_id in existing_product_ids or product_id in rejected):
                    continue
                return product
        return None

    async def hydrate_cart_session_variants(self, session: CartSession, shopify_client=None) -> CartSession:
        """Fill missing Shopify variant IDs on older/local cart lines before checkout."""
        if not shopify_client:
            return session

        changed = False
        for line in session.get("items", []):
            if line.get("variantId"):
                continue
            title = line.get("title") or line.get("productId") or ""
            if not title:
                continue
            matched = await self.search_product(title, shopify_client=shopify_client)
            if not matched or not matched.get("variantId"):
                continue
            line["productId"] = matched.get("productId") or line.get("productId", "")
            line["variantId"] = matched.get("variantId") or ""
            line["title"] = matched.get("title") or line.get("title") or "Axenora Product"
            line["price"] = float(matched.get("price") or line.get("price") or 0)
            line["imageUrl"] = matched.get("imageUrl") or line.get("imageUrl") or ""
            changed = True

        if changed:
            await self.save_session(session)
        return session

    def build_shopify_cart_permalink(self, cart_items: List[CartItem]) -> str:
        valid_items = [
            f"{item['variantId']}:{int(item.get('quantity', 1) or 1)}"
            for item in cart_items
            if item.get("variantId")
        ]
        if not valid_items:
            return ""
        shop_domain = settings.SHOP_DOMAIN or settings.WEBSITE_URL
        if not shop_domain.startswith("http"):
            shop_domain = f"https://{shop_domain}"
        return f"{shop_domain.rstrip('/')}/cart/{','.join(valid_items)}?storefront=true"

    async def get_branded_short_cart_link(self, cart_items: List[CartItem], shopify_client=None) -> str:
        """Return the direct Shopify filled-cart link.

        Instagram's in-app browser can show Shopify URL redirect paths as 404
        when the redirect is not created yet, cached, or inspected before the
        Admin API write propagates. The direct /cart/{variant:qty} permalink is
        the most reliable link because Shopify fills the cart immediately.
        """
        long_link = self.build_shopify_cart_permalink(cart_items)
        return long_link

    async def create_order_token(self, ig_user_id: str) -> str:
        token = secrets.token_urlsafe(16)
        redis = await self._get_redis()
        if redis:
            await redis.set(f"ig_cart_token:{token}", ig_user_id, ex=SESSION_TTL_SECONDS)
        self._tokens[token] = ig_user_id
        return token

    async def redirect_order_token_to_shopify_cart(self, token: str) -> str:
        redis = await self._get_redis()
        ig_user_id = None
        if redis:
            ig_user_id = await redis.get(f"ig_cart_token:{token}")
        ig_user_id = ig_user_id or self._tokens.get(token)
        if not ig_user_id:
            return ""
        session = await self.get_or_create_cart_session(ig_user_id)
        return self.build_shopify_cart_permalink(session.get("items", []))

    def public_order_link(self, token: str) -> str:
        base = settings.PUBLIC_ORDER_DOMAIN or settings.WEBSITE_URL
        return f"{base.rstrip('/')}/order/{token}"

    def get_cached_product(self, product_id: Optional[str]) -> Optional[CartItem]:
        if not product_id:
            return None
        return self._product_cache.get(str(product_id))

    def quick_replies(self, *names: str) -> List[Dict[str, str]]:
        mapping = {
            "add": {"title": "Yes, add it", "payload": "CART_ADD_YES"},
            "skip": {"title": "Skip", "payload": "CART_SKIP"},
            "benefits": {"title": "Show benefits", "payload": "CART_SHOW_BENEFITS"},
            "checkout": {"title": "Checkout", "payload": "CART_CHECKOUT"},
            "add_more": {"title": "Add more", "payload": "CART_ADD_MORE"},
        }
        return [mapping[name] for name in names if name in mapping]

    def format_product_prompt(self, item: CartItem) -> str:
        title = item.get("title") or "this product"
        title_lower = title.lower()

        if "night repair cream" in title_lower:
            recommend_50g = "50" in title
            price_35 = self.get_live_price("night repair cream", "35g") or "1990"
            price_50 = self.get_live_price("night repair cream", "50g") or "2990"
            cta = "Shall I add the 50g to your cart?" if recommend_50g else "Shall I add the 35g to your cart?"
            return (
                "Sure sir/ma'am. Night Repair Cream is a strong match for pigmentation, tanning, acne marks, dark spots, dullness, open pores, dark neck, and uneven skin tone.\n\n"
                "It has Niacinamide to help control oil and improve texture, Kojic Acid + Alpha Arbutin to work on dark spots and brightness, and Tea Tree Hydrosol to calm acne-prone skin. It also comes with a 30-day money-back guarantee, so you can try it with confidence.\n\n"
                f"It is available in 35g for Rs. {price_35} and 50g for Rs. {price_50}. "
                + ("I recommend 50g because it lasts longer and gives better value. " if recommend_50g else "35g is the smaller starting option. ")
                + f"Night use only: apply on clean dry face, neck, and ears, leave overnight, and use sunscreen during daytime. {cta}"
            )

        live = self.get_live_price(title)
        price_str = f"Rs. {live}" if live else self._format_price(item.get("price"))
        benefits = self._two_line_benefit(item.get("benefits", ""))
        return (
            f"{title} is {price_str}.\n\n"
            f"{benefits} Lakhs of customers are happy with the results, and consistent correct use matters for best improvement.\n\n"
            "Shall I add this to your cart?"
        )

    def format_upsell_prompt(self, item: CartItem) -> str:
        title = item.get("title", "this product")
        title_lower = title.lower()
        reason = "it supports the routine and helps improve overall results"
        if "face wash" in title_lower:
            return (
                f"For best results, would you like me to add {title} too? "
                "It helps cleanse oil, dirt, and impurities before applying the cream. "
                "Lakhs of customers are happy with the results when they follow the full routine. "
                "https://example-store.com/products/bright-booster-brightening-face-wash"
            )
        if "sunscreen" in title_lower:
            return (
                f"For daytime protection, would you like me to add {title} too? "
                "It helps protect your cream results from sun exposure, tanning, and fresh pigmentation. "
                "Lakhs of customers prefer pairing night cream + face wash + sunscreen for better routine results. "
                "https://example-store.com/products/hydrogel-sunscreen-with-spf-50"
            )
        elif any(word in title_lower for word in ["cream", "night repair", "glow", "brightening", "tan"]):
            reason = "using the right night cream after cleansing helps work on spots, tan, dullness, and uneven tone"
        return f"For the second product, {title} is the best follow-up combo because {reason}. Add this too?"

    def format_added_usage_tip(self, item: CartItem) -> str:
        title_lower = (item.get("title") or "").lower()
        if "sunscreen" in title_lower:
            return "Use it in the daytime, 15-20 minutes before going out."
        if "face wash" in title_lower:
            return "Use it morning and night before applying cream."
        if "hair" in title_lower or "oil" in title_lower:
            return "Apply it on the scalp, massage gently, and wash later."
        if any(word in title_lower for word in ["cream", "magic", "glow", "brightening", "tan"]):
            return "Use it at night on clean, dry skin."
        return "Use it consistently as part of your routine."

    def format_upsell_benefits(self, item: CartItem) -> str:
        """Second-attempt upsell: lead with benefits instead of just asking again."""
        title = item.get("title", "this product")
        benefits = self._two_line_benefit(item.get("benefits", ""))
        price = self._format_price(item.get("price"))
        return (
            f"No worries 😊 {title} ({price}) {benefits} "
            "Add this, or checkout with current cart?"
        )

    def format_cart_summary(self, items: List[CartItem]) -> str:
        """Itemized bill: per-line qty × title @ unit = subtotal, plus grand total."""
        if not items:
            return "Your cart is empty."
        lines = ["Your order summary:"]
        subtotal = 0.0
        for item in items:
            qty = int(item.get("quantity", 1) or 1)
            unit = float(item.get("price") or 0)
            line_total = unit * qty
            subtotal += line_total
            title = item.get("title", "Item")
            unit_str = f"Rs. {int(unit)}" if float(unit).is_integer() else f"Rs. {unit:.2f}"
            line_str = f"Rs. {int(line_total)}" if float(line_total).is_integer() else f"Rs. {line_total:.2f}"
            lines.append(f"• {qty} × {title} @ {unit_str} = {line_str}")
        subtotal_str = f"Rs. {int(subtotal)}" if subtotal.is_integer() else f"Rs. {subtotal:.2f}"
        lines.append(f"Total: {subtotal_str}")
        lines.append("Delivery: FREE (prepaid)")
        lines.append("30-day money-back guarantee.")
        return "\n".join(lines)

    def _terms(self, text: str) -> List[str]:
        return [term for term in re.sub(r"[^a-z0-9\s]", " ", (text or "").lower()).split() if len(term) > 2]

    def _slug(self, text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    def _short_benefits(self, text: str) -> str:
        clean = re.sub("<[^<]+?>", " ", text or "")
        clean = re.sub(r"\s+", " ", clean).strip()
        return clean[:260]

    def _two_line_benefit(self, benefits: str) -> str:
        text = self._short_benefits(benefits)
        if not text:
            return "It supports your routine and is selected for your concern. Results start showing in 7 days with consistent use."
        first = text.split(".")[0].strip()
        return f"{first}. Results start showing in 7 days with consistent use."

    def _format_price(self, price: Any) -> str:
        try:
            value = float(price)
            return f"Rs. {int(value)}" if value.is_integer() else f"Rs. {value:.2f}"
        except Exception:
            return "available"


cart_manager = CartManager()
