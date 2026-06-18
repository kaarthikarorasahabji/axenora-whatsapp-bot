"""
Axenora — Local Product Knowledge Base
Primary source for instant product answers (0ms). Shopify API is secondary fallback.
Built from PDF data: price list, FAQ, product guide.
"""

import logging
import os
import re
import time
import urllib.parse
import urllib.request
import json
from typing import Optional

logger = logging.getLogger("axenora-kb")

# Try v2 chatbot first, then v1 fallback
_FAQ_ENDPOINTS = [
    os.getenv("SHARED_FAQ_API_V2", "https://your-faq-api.example") + "/api/faq-admin/faqs",
    os.getenv("SHARED_FAQ_API_BASE", "https://your-faq-api.example") + "/api/shared/faqs?channel=instagram",
]
_shared_faq_cache = {"data": None, "ts": 0.0}
_SHARED_FAQ_TTL = 300


def _fetch_shared_faqs() -> list[dict]:
    now = time.time()
    if _shared_faq_cache["data"] is not None and now - _shared_faq_cache["ts"] < _SHARED_FAQ_TTL:
        return _shared_faq_cache["data"]

    local_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "managed_faqs.json"))
    try:
        with open(local_path, "r", encoding="utf-8") as fh:
            faqs = json.load(fh)
        if isinstance(faqs, list):
            _shared_faq_cache["data"] = faqs
            _shared_faq_cache["ts"] = now
            logger.info("Loaded %d local FAQs from managed_faqs.json", len(faqs))
            return faqs
    except Exception as exc:
        logger.debug("Local FAQ load failed: %s", exc)

    return _shared_faq_cache["data"] or []


def _find_shared_faq_answer(query: str) -> Optional[str]:
    q = (query or "").lower()
    if not q:
        return None
    best_score = 0
    best_answer = None
    for item in _fetch_shared_faqs():
        score = 0
        question = str(item.get("question") or "").lower()
        if question and question in q:
            score += 6
        for keyword in item.get("keywords") or []:
            keyword = str(keyword).strip().lower()
            if keyword and keyword in q:
                score += 4 if " " in keyword else 2
        if score > best_score:
            best_score = score
            best_answer = item.get("answer")
    return best_answer if best_score >= 4 else None

# ═══════════════════════════════════════════════════════════════
#  PRODUCT CATALOG (from PDFs)
# ═══════════════════════════════════════════════════════════════

PRODUCTS = [
    {
        "name": "Night Repair Cream 35 gms",
        "category": "face cream",
        "mrp": 2950,
        "price": 1990,
        "size": "35 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/pro-magic-50gms-and-30gms",
        "benefits": "Improves darkened neck and uneven skin tone, reduces pigmentation and tanning, minimizes open pores, revives tired skin, repairs chemical-induced damage, enhances clarity and glow",
        "ingredients": "Alpha Arbutin, Niacinamide (Vitamin B3), Kojic Acid, Frankincense, Tea Tree Hydrosol, Blueberry Extract, Mulberry Extract",
        "usage": "Apply at night on clean dry face, neck, and ears. Massage gently. Wash off in morning with face wash. Use sunscreen during day.",
        "skin_concern": ["pigmentation", "dark neck", "uneven tone", "open pores", "tanning", "glow", "brightening", "brightening", "acne", "dark spots", "pimple marks"],
        "guarantee": "30-day money back guarantee",
        "combo_with": ["Bright Booster Brightening Face Wash 70 ml", "Brightening Day Cream 20 gms", "Hydrogel Sunscreen SPF 50+++ 20 gms"],
        "routine": "Night routine: Face wash → Night Repair Cream. Morning routine: Face wash → Brightening Day Cream → Sunscreen.",
    },
    {
        "name": "Night Repair Cream 50 gms",
        "category": "face cream",
        "mrp": 3950,
        "price": 2990,
        "size": "50 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/pro-magic-50gms-and-30gms",
        "benefits": "Improves darkened neck and uneven skin tone, reduces pigmentation and tanning, minimizes open pores, revives tired skin, repairs chemical-induced damage, enhances clarity and glow",
        "ingredients": "Alpha Arbutin, Niacinamide (Vitamin B3), Kojic Acid, Frankincense, Tea Tree Hydrosol, Blueberry Extract, Mulberry Extract",
        "usage": "Apply at night on clean dry face, neck, and ears. Massage gently. Wash off in morning with face wash. Use sunscreen during day.",
        "skin_concern": ["pigmentation", "dark neck", "uneven tone", "open pores", "tanning", "glow", "brightening", "brightening", "acne", "dark spots", "pimple marks"],
        "guarantee": "30-day money back guarantee",
        "combo_with": ["Bright Booster Brightening Face Wash 70 ml", "Brightening Day Cream 20 gms", "Hydrogel Sunscreen SPF 50+++ 20 gms"],
        "routine": "Night routine: Face wash → Night Repair Cream. Morning routine: Face wash → Brightening Day Cream → Sunscreen.",
    },
    {
        "name": "Daily Glow Cream 35 gms",
        "category": "face cream",
        "mrp": 1790,
        "price": 1090,
        "size": "35 gms",
        "for": "normal & dry skin",
        "url": "https://example-store.com/products/glow-fresh-cream",
        "benefits": "Brightens and refreshes dull skin, enhances natural glow, improves uneven skin tone, nourishes dry skin, reduces mild pigmentation, smoothens texture",
        "ingredients": "Ionized Water, Cetyl Alcohol, Kojic Acid, Vitamin A, Vitamin B Complex, Vitamin E, Niacinamide, Citric Acid, Alpha Arbutin, Zinc Oxide",
        "usage": "Apply at night on clean dry face, neck, ears. Wash off in morning.",
        "skin_concern": ["dull skin", "dry skin", "glow", "pigmentation", "uneven tone", "brightening"],
        "guarantee": "30-day money back guarantee",
        "combo_with": ["Bright Booster Brightening Face Wash 70 ml", "Brightening Day Cream 20 gms"],
        "routine": "Night: Face wash → Daily Glow Cream. Morning: Face wash → Brightening Day Cream → Sunscreen.",
    },
    {
        "name": "Advance Brightening Cream 35 gms",
        "category": "face cream",
        "mrp": 2790,
        "price": 1680,
        "size": "35 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/advance-brightening-cream",
        "benefits": "Advanced skin brightening and brightening, reduces dark patches, improves overall skin tone",
        "ingredients": "Premium brightening formula with natural brightening agents",
        "usage": "Apply at night on clean dry face, neck, ears. Wash off in morning.",
        "skin_concern": ["brightening", "brightening", "dark skin", "fairness"],
        "guarantee": "30-day money back guarantee",
        "combo_with": ["Instant Brightening Face Wash 100 ml", "Brightening Day Cream 20 gms"],
        "routine": "Night: Face wash → Advance Brightening Cream. Morning: Face wash → Day Cream → Sunscreen.",
    },
    {
        "name": "Sun Guard Removal Cream 20 gms",
        "category": "face cream",
        "mrp": 990,
        "price": 690,
        "size": "20 gms",
        "for": "normal skin only",
        "url": "https://example-store.com/products/sun-tan-removal-cream",
        "benefits": "Reduces visible sun guard and tanning lines, restores natural brightness, improves uneven tone, refreshes dull skin, smoothens texture",
        "ingredients": "Targets melanin buildup, lightens surface tanning gently",
        "usage": "Apply on tanned areas at night. Wash off in morning.",
        "skin_concern": ["tan", "sun guard", "tanning", "dark spots"],
        "guarantee": "30-day money back guarantee",
        "combo_with": ["Sunscreen Body Lotion SPF 50 PA+++ 250g", "Bright Booster Brightening Face Wash 70 ml"],
        "routine": "Night: Face wash → Sun Guard Removal Cream on affected areas. Morning: Face wash → Sunscreen (to prevent re-tanning).",
    },
    {
        "name": "Brightening Day Cream 20 gms",
        "category": "face cream",
        "mrp": 480,
        "price": 480,
        "size": "20 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/brightening-day-cream",
        "benefits": "Enhances natural brightness and glow, improves uneven skin tone, provides all-day hydration, reduces dullness, leaves skin soft and fresh",
        "ingredients": "Alpha Arbutin, Brightening Extract, Shea Butter, Grape Seed Oil, Glycerin, Rose Hydrosol",
        "usage": "Apply pea-sized amount in morning after face wash, followed by sunscreen.",
        "skin_concern": ["day cream", "glow", "hydration", "dullness", "brightening"],
        "guarantee": "30-day money back guarantee",
    },
    {
        "name": "Bright Booster Brightening Face Wash 70 ml",
        "category": "face wash",
        "mrp": 570,
        "price": 340,
        "size": "70 ml",
        "for": "men & women",
        "url": "https://example-store.com/products/bright-booster-brightening-face-wash",
        "benefits": "Gently removes dirt and oil, brightens dull skin, enhances natural glow, keeps skin clean and soft, maintains moisture balance",
        "ingredients": "Brightening Extract, Vitamin C, Vitamin E, Carrot Oil, Turmeric, Glowing Oil",
        "usage": "Use twice daily morning and night. Apply sunscreen after morning wash.",
        "skin_concern": ["face wash", "brightening", "cleansing", "glow", "dull skin"],
    },
    {
        "name": "Instant Brightening Face Wash 100 ml",
        "category": "face wash",
        "mrp": 570,
        "price": 390,
        "size": "100 ml",
        "for": "men & women",
        "url": "https://example-store.com/products/instant-brightening-face-wash",
        "benefits": "Gently removes impurities, provides instant freshness and brightness, improves dull skin, maintains natural moisture, leaves skin soft",
        "ingredients": "Liquid Face Wash Base, DM Water, Brightening Extract, Brightening Fragrance, Glycerin",
        "usage": "Use twice daily.",
        "skin_concern": ["face wash", "brightening", "instant glow", "cleansing"],
    },
    {
        "name": "Full Body Brightening Lotion 100 ml",
        "category": "body care",
        "mrp": 1450,
        "price": 990,
        "size": "100 ml",
        "for": "men & women",
        "url": "https://example-store.com/products/full-body-brightening-lotion",
        "benefits": "Improves overall body skin brightness, reduces dullness and uneven skin tone, provides deep hydration, improves skin softness, protects from dryness",
        "ingredients": "DM Water, Glycerin, Pomegranate Essential Oil, Coconut Oil, Aloe Vera Gel, Lotion Base",
        "usage": "Apply after bathing on full body (avoid face). Keep on for 4-10 hours minimum. Use sunscreen during daytime.",
        "skin_concern": ["body brightening", "body lotion", "body care", "dullness", "dry body", "body brightening"],
        "combo_with": ["Sunscreen Body Lotion SPF 50 PA+++ 250g"],
    },
    {
        "name": "Sunscreen Body Lotion SPF 50 PA+++ 250g",
        "category": "body care",
        "mrp": 1990,
        "price": 1190,
        "size": "250 g",
        "for": "men & women",
        "url": "https://example-store.com/products/sunscreen-body-lotion-spf-50",
        "benefits": "Broad-spectrum UVA & UVB protection, prevents sun guard and pigmentation, protects from premature aging, keeps skin hydrated and soft",
        "ingredients": "Aloe Vera Extract, Soya Protein, Carrot Seed Extract, Jojoba Extract, Cucumber Extract, Zinc Oxide, Liquorice Extract",
        "usage": "Apply 15-20 minutes before going outdoors. Reapply every 3-4 hours.",
        "skin_concern": ["sunscreen", "sun protection", "body sunscreen", "SPF", "tan prevention"],
    },
    {
        "name": "Hydrogel Sunscreen SPF 50+++ 20 gms",
        "category": "body care",
        "mrp": 1180,
        "price": 490,
        "size": "20 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/hydrogel-sunscreen-with-spf-50",
        "benefits": "Broad-spectrum UVA & UVB protection, prevents sun guard and pigmentation, protects from premature aging, lightweight non-sticky texture, hydrates and soothes skin",
        "ingredients": "SunCat DE (10%), Vitamin Booster, Non-Nano Zinc Oxide, Aloe Vera Gel, Hyaluronic Acid, Vitamin C, Vitamin E, Green Tea Extract, Chamomile Extract",
        "usage": "Apply 15-20 minutes before outdoors. Reapply every 3-4 hours.",
        "skin_concern": ["sunscreen", "sun protection", "face sunscreen", "SPF", "lightweight", "hydrating"],
    },
    {
        "name": "Herbal Hair Oil 100 ml",
        "category": "hair care",
        "mrp": 490,
        "price": 390,
        "size": "100 ml",
        "for": "men & women",
        "url": "https://example-store.com/products/herbal-hair-oil",
        "benefits": "Reduces hair fall and breakage, strengthens roots, promotes growth, nourishes scalp, controls dandruff, improves thickness and shine, delays premature greying",
        "ingredients": "Bhringaraj, Rajantot Root, Amla, Hibiscus, Avarampoo, Vetti Ver, Fenugreek Seeds, Kalonji/Black Seeds, Cold Pressed Coconut Oil, Sesame Oil, Curry Leaves, Onion, Garlic, Rosemary Oil, Lavender Oil",
        "usage": "Apply to scalp, massage 5-10 minutes, leave 1-2 hours or overnight, wash with shampoo. Use 2-3 times weekly.",
        "skin_concern": ["hair fall", "hair oil", "hair loss", "dandruff", "hair growth", "hair breakage", "grey hair", "hair thinning", "scalp"],
    },
    {
        "name": "Herbal Hair Oil 200 ml",
        "category": "hair care",
        "mrp": 790,
        "price": 590,
        "size": "200 ml",
        "for": "men & women",
        "url": "https://example-store.com/products/herbal-hair-oil",
        "benefits": "Reduces hair fall and breakage, strengthens roots, promotes growth, nourishes scalp, controls dandruff, improves thickness and shine, delays premature greying",
        "ingredients": "Bhringaraj, Rajantot Root, Amla, Hibiscus, Avarampoo, Vetti Ver, Fenugreek Seeds, Kalonji/Black Seeds, Cold Pressed Coconut Oil, Sesame Oil, Curry Leaves, Onion, Garlic, Rosemary Oil, Lavender Oil",
        "usage": "Apply to scalp, massage 5-10 minutes, leave 1-2 hours or overnight, wash with shampoo. Use 2-3 times weekly.",
        "skin_concern": ["hair fall", "hair oil", "hair loss", "dandruff", "hair growth", "hair breakage", "grey hair", "hair thinning", "scalp"],
    },
    {
        "name": "Brightening Soap 100 gms",
        "category": "soap",
        "mrp": 800,
        "price": 340,
        "size": "100 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/brightening-soap",
        "benefits": "Gentle cleansing, brightening, nourishing",
        "ingredients": "Brightening extract, natural oils",
        "usage": "Daily bathing soap for face and body.",
        "skin_concern": ["soap", "bathing", "brightening", "cleansing"],
    },
    {
        "name": "Botanical Goat Milk Soap 100 gms",
        "category": "soap",
        "mrp": 760,
        "price": 340,
        "size": "100 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/botanical-goat-milk-soap",
        "benefits": "Gently cleanses without over-drying, nourishes and moisturizes naturally, improves skin tone and clarity, keeps skin soft and smooth",
        "ingredients": "Fresh Goat Milk, Botanical Root, Coconut Oil, Castor Oil, Palm Oil, Olive Oil, NaOH, Natural Essential Oil",
        "usage": "Daily bathing soap for face and body.",
        "skin_concern": ["soap", "bathing", "moisturizing", "gentle", "sensitive skin"],
    },
    {
        "name": "Herbal Blend Maavu Soap 100 gms",
        "category": "soap",
        "mrp": 790,
        "price": 390,
        "size": "100 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/herbal blend-maavu-soap",
        "benefits": "Gently cleanses, removes dirt and excess oil, improves smoothness and softness, supports natural glow, maintains skin balance",
        "ingredients": "Herbal Blend Maavu Powder, Herbal Blend Maavu Extract, Essential Oil, NaOH, Coconut Oil, Palm Oil, Castor Oil, Sunflower Oil",
        "usage": "Daily use on face and body. Apply sunscreen during daytime.",
        "skin_concern": ["soap", "bathing", "traditional", "herbal", "glow"],
    },
    {
        "name": "Charcoal Goat Milk Soap 100 gms",
        "category": "soap",
        "mrp": 790,
        "price": 340,
        "size": "100 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/charcoal-goat-milk-soap",
        "benefits": "Deeply cleanses and detoxifies, draws out dirt and impurities, helps control excess oil and body acne, keeps skin fresh and smooth",
        "ingredients": "Charcoal Powder, Goat Milk, Coconut Oil, Lemongrass Essential Oil, NaOH, Palm Oil, Castor Oil",
        "usage": "Daily bathing soap.",
        "skin_concern": ["soap", "charcoal", "detox", "oily skin", "acne", "deep cleansing"],
    },
    {
        "name": "Strawberry Lip Balm 10 gms",
        "category": "lip care",
        "mrp": 690,
        "price": 340,
        "size": "10 gms",
        "for": "men & women",
        "url": "https://example-store.com/products/strawberry-lip-balm",
        "benefits": "Gives natural rosy-red lip colour, makes lips plump and youthful, deeply moisturizes, repairs cracked lips, improves softness and shine",
        "ingredients": "Cocoa Butter, Shea Butter, Vitamin E, Strawberry Oil, Beetroot Extract, Peppermint Oil, Hyaluronic Acid",
        "usage": "Apply 2-3 times daily. Best results with overnight application.",
        "skin_concern": ["lip balm", "lips", "dry lips", "cracked lips", "lip care", "pink lips"],
    },
]

# ═══════════════════════════════════════════════════════════════
#  FAQ (from Instagram Auto Responder PDF)
# ═══════════════════════════════════════════════════════════════

# FAQ data — factual answers the LLM will rephrase naturally in the customer's language
FAQ = {
    "safe": "All Axenora products are 100% natural and organic. Chemical-free, no side effects, safe for long-term use.",
    "results": "With proper use, visible improvement starts within 7-10 days. Results depend on skin type and consistency.",
    "rebound": "No, stopping the cream will NOT darken your skin. You can gradually reduce usage and results stay maintained.",
    "usage_cream": "Apply at night after face wash on dry face. Spread gently on face, neck, and ears. Wash off in the morning.",
    "skin_type": "Products are suitable for all skin types. Choose based on your specific concern for best results.",
    "men": "Axenora products are unisex — suitable for both men and women.",
    "sensitive": "Products are gentle, natural, and safe for sensitive skin.",
    "mix_products": "For best results, use only one Axenora cream at a time. Mixing multiple creams can reduce effectiveness.",
    "cod": "Yes, COD (Cash on Delivery) is available. Prepaid orders get free delivery. COD orders have standard courier charges.",
    "choose": "Tell me your main skin concern and I'll recommend the perfect product for you.",
    "otp": "Share OTP only AFTER receiving the product. Never share OTP before delivery to anyone.",
    "cheap": "Cheaper creams often contain chemicals and give temporary results. Axenora uses safe ingredients for long-term healthy skin improvement.",
    "delivery": "Delivery takes 3-5 business days across India.",
    "payment": "Payment options: UPI, credit/debit cards, COD, or payment link via WhatsApp.",
    "returns": "7-day return policy. Contact us for returns.",
}

# ═══════════════════════════════════════════════════════════════
#  SEARCH FUNCTIONS
# ═══════════════════════════════════════════════════════════════

# Search keywords mapped to normalized forms
_KEYWORD_MAP = {
    # Hair
    "hair": "hair", "baal": "hair", "kesh": "hair",
    "mudhi": "hair", "thalai": "hair", "koondal": "hair",
    "koodalu": "hair", "kudalu": "hair", "mudi": "hair",
    # Hair fall
    "hairfall": "hair fall", "hair fall": "hair fall", "hair loss": "hair fall",
    "baal jhad": "hair fall", "baal girna": "hair fall", "baal tootna": "hair fall",
    "mudhi udhirvu": "hair fall", "mudi kozhichil": "hair fall",
    "juuttu raaaldam": "hair fall", "kudalu uduru": "hair fall",
    # Dandruff
    "dandruff": "dandruff", "rusi": "dandruff", "podugu": "dandruff",
    # Oil
    "oil": "hair oil", "tel": "hair oil", "ennai": "hair oil",
    "nune": "hair oil", "enne": "hair oil", "tailam": "hair oil",
    # Shampoo
    "shampoo": "shampoo", "shampu": "shampoo",
    # Face / skin
    "face": "face", "chehra": "face", "mukham": "face", "mugam": "face",
    "cream": "cream", "krim": "cream",
    "glow": "glow", "chamak": "glow", "brightening": "glow", "bright": "glow",
    "brightening": "brightening", "fair": "brightening", "fairness": "brightening", "gore": "brightening",
    "pigmentation": "pigmentation", "dark spots": "pigmentation", "daag": "pigmentation",
    "tan": "tan", "sun guard": "tan", "tanning": "tan", "dhoop": "tan",
    "acne": "acne", "pimple": "acne", "muhase": "acne",
    # Dullness / dryness / general concerns
    "dull": "dull skin", "dullness": "dull skin", "dull skin": "dull skin",
    "rough": "dull skin", "tired skin": "dull skin", "lifeless": "dull skin",
    "dry": "dry skin", "dryness": "dry skin", "dry skin": "dry skin",
    "rukha": "dry skin", "rukhi": "dry skin",
    "oily": "oily skin", "oiliness": "oily skin", "oily skin": "oily skin",
    "uneven": "uneven tone", "uneven tone": "uneven tone", "uneven skin": "uneven tone",
    "open pores": "open pores", "pores": "open pores", "large pores": "open pores",
    "dark circles": "dark circles", "dark neck": "dark neck",
    "wrinkles": "wrinkles", "anti aging": "wrinkles", "anti-aging": "wrinkles", "aging": "wrinkles",
    "sensitive": "sensitive skin", "sensitive skin": "sensitive skin",
    # Body
    "body": "body", "body lotion": "body", "lotion": "body",
    "sunscreen": "sunscreen", "spf": "sunscreen", "sun block": "sunscreen",
    # Soap
    "soap": "soap", "sabun": "soap",
    # Lip
    "lip": "lip", "lips": "lip", "lip balm": "lip", "honth": "lip",
    # Face wash
    "face wash": "face wash", "facewash": "face wash",
    # Price
    "price": "price", "cost": "price", "rate": "price", "kitna": "price",
    "enta": "price", "yeshtu": "price", "evvalavu": "price", "ethra": "price",
    "daam": "price", "kimat": "price",
}

_SCRIPT_ALIASES = {
    # Malayalam product/category words commonly sent in Instagram DMs.
    "ഗ്ലോ ഫ്രെഷ്": "daily glow",
    "ഗ്ലോ": "glow",
    "ഫ്രെഷ്": "fresh",
    "ക്രീം": "cream",
    "പ്രോ മാജിക്": "night repair",
    "പ്രോ": "pro",
    "മാജിക്": "magic",
    "ഓയിലി": "oily",
    "എണ്ണമുള്ള": "oily",
    "സ്കിൻ": "skin",
    "ത്വക്ക്": "skin",
    "മുഖം": "face",
    "പിമ്പിൾ": "pimple",
    "മുഖക്കുരു": "pimple",
    "കറുപ്പ്": "dark",
    "കരുപ്പ്": "dark",
    "പിഗ്മെന്റേഷൻ": "pigmentation",
    "സൺസ്ക്രീൻ": "sunscreen",
    "ഫേസ് വാഷ്": "face wash",
    # Tamil script.
    "க்ளோ ஃப்ரெஷ்": "daily glow",
    "குளோ ஃப்ரெஷ்": "daily glow",
    "கிரீம்": "cream",
    "எண்ணெய் சருமம்": "oily skin",
    "முகப்பரு": "pimple",
    "கருப்பு": "dark",
    "சன்ஸ்கிரீன்": "sunscreen",
    "ஃபேஸ் வாஷ்": "face wash",
    # Hindi script.
    "ग्लो फ्रेश": "daily glow",
    "प्रो मैजिक": "night repair",
    "क्रीम": "cream",
    "ऑयली स्किन": "oily skin",
    "तैलीय": "oily",
    "पिंपल": "pimple",
    "दाग": "pigmentation",
    "सनस्क्रीन": "sunscreen",
    "फेस वॉश": "face wash",
}


def _replace_script_aliases(query: str) -> str:
    text = query or ""
    for source, target in _SCRIPT_ALIASES.items():
        text = text.replace(source, f" {target} ")
    return text


def _normalize_query(query: str) -> set[str]:
    """Extract normalized search terms from a query (handles multilingual input)."""
    query_lower = _replace_script_aliases(query).lower().strip()
    terms = set()
    # Check multi-word keywords first
    for kw, norm in sorted(_KEYWORD_MAP.items(), key=lambda x: -len(x[0])):
        if kw in query_lower:
            terms.add(norm)
    # Also check individual words
    for word in query_lower.split():
        word = word.strip("?,!.;:()\"'")
        if word in _KEYWORD_MAP:
            terms.add(_KEYWORD_MAP[word])
    return terms


def search_products(query: str) -> list[dict]:
    """Search local product catalog. Returns matching products sorted by relevance."""
    terms = _normalize_query(query)
    if not terms:
        # Fallback: substring match on product names
        q = _replace_script_aliases(query).lower().strip()
        return [p for p in PRODUCTS if q in p["name"].lower() or q in p["category"]]

    scored = []
    for p in PRODUCTS:
        score = 0
        p_concerns = set(p.get("skin_concern", []))
        p_cat = p["category"].lower()
        p_name = p["name"].lower()

        for t in terms:
            if t in p_concerns:
                score += 3
            if t in p_cat:
                score += 2
            if t in p_name:
                score += 2
            if t in (p.get("benefits") or "").lower():
                score += 1
            if t in (p.get("ingredients") or "").lower():
                score += 1

        if score > 0:
            scored.append((score, p))

    scored.sort(key=lambda x: -x[0])
    return [p for _, p in scored]


def get_product_info_text(query: str) -> str:
    """Search products and return detailed text with URLs, combos, routines for the LLM."""
    matches = search_products(query)
    if not matches:
        return ""  # Empty = fallback to Shopify

    results = []
    for p in matches[:3]:
        name = p["name"]
        price = p["price"]
        mrp = p.get("mrp", price)
        benefits = p.get("benefits", "")
        ingredients = p.get("ingredients", "")
        usage = p.get("usage", "")
        guarantee = p.get("guarantee", "30-day money back guarantee")
        url = p.get("url", f"https://example-store.com/products/{name.lower().replace(' ', '-')}")

        line = f"{name} — ₹{price}"
        if mrp > price:
            line += f" (MRP ₹{mrp}, you save ₹{mrp - price})"
        if benefits:
            line += f". Benefits: {benefits}"
        if ingredients:
            line += f". Key ingredients: {ingredients}"
        if usage:
            line += f". How to use: {usage}"
        line += f". {guarantee}. Buy here: {url}"

        # Add combo suggestions
        combo = p.get("combo_with")
        if combo:
            combo_products = []
            for c_name in combo:
                for cp in PRODUCTS:
                    if cp["name"] == c_name:
                        combo_products.append(f"{cp['name']} (₹{cp['price']}) — {cp.get('url', '')}")
                        break
            if combo_products:
                line += f"\nBest used with: {'; '.join(combo_products)}"

        # Add routine
        routine = p.get("routine")
        if routine:
            line += f"\nRecommended routine: {routine}"

        results.append(line)

    return "\n\n".join(results)


def get_faq_answer(query: str) -> Optional[str]:
    """Check if the query matches a FAQ. Returns answer text or None."""
    shared_answer = _find_shared_faq_answer(query)
    if shared_answer:
        return shared_answer

    q = query.lower()

    faq_triggers = {
        "safe": ["safe", "chemical", "natural", "organic", "side effect"],
        "results": ["result", "kitne din", "how long", "kab dikhega", "when will"],
        "rebound": ["band", "stop", "dark ho", "rebound", "darken"],
        "usage_cream": ["kaise lagaye", "how to use", "how to apply", "lagane ka tarika"],
        "skin_type": ["skin type", "all skin", "sabhi skin", "suitable"],
        "men": ["men", "male", "ladke", "boys", "gents", "purush"],
        "sensitive": ["sensitive", "allergy"],
        "mix_products": ["mix", "combine", "saath mein", "ek saath", "multiple cream"],
        "cod": ["cod", "cash on delivery", "cash", "delivery pe payment"],
        "choose": ["choose", "recommend", "konsa", "which", "best", "suggest"],
        "otp": ["otp", "delivery code"],
        "cheap": ["cheap", "sasta", "local cream", "why expensive", "mehenga"],
        "delivery": ["delivery", "shipping", "kab aayega", "kitne din", "dispatch"],
        "payment": ["payment", "pay", "upi", "card", "razorpay"],
        "returns": ["return", "refund", "exchange", "wapas"],
    }

    for faq_key, triggers in faq_triggers.items():
        if any(t in q for t in triggers):
            return FAQ.get(faq_key)

    return None


def get_all_categories() -> list[str]:
    """Return list of product categories."""
    return sorted(set(p["category"] for p in PRODUCTS))


def get_products_by_category(category: str) -> list[dict]:
    """Get all products in a category."""
    cat = category.lower().strip()
    return [p for p in PRODUCTS if cat in p["category"].lower()]


def _strip_size_suffix(name: str) -> str:
    return re.sub(r"\s*\d+\s*(gms?|g|ml)\b.*$", "", name, flags=re.IGNORECASE).strip().lower()


def get_variants(name: str) -> list[dict]:
    """Return all PRODUCTS variants sharing the same base name (size-stripped).
    Used to detect when a customer asks for a product that has multiple sizes
    and the bot needs to ask which one."""
    base = _strip_size_suffix(name)
    if not base:
        return []
    return [p for p in PRODUCTS if _strip_size_suffix(p["name"]) == base]


def find_product_by_name(name: str) -> Optional[dict]:
    """Best-effort match to a single PRODUCTS entry by exact or substring name."""
    if not name:
        return None
    q = name.strip().lower()
    for p in PRODUCTS:
        if p["name"].lower() == q:
            return p
    for p in PRODUCTS:
        if q in p["name"].lower():
            return p
    return None


def get_upsell_suggestions(ordered_products: list[dict], limit: int = 3) -> list[dict]:
    """Return products to upsell after an order completes.

    Strategy: prefer combo_with items declared on ordered products, fall back
    to popular face wash / sunscreen / day cream to round out the routine.
    Excludes anything already in the cart."""
    ordered_names = {(p.get("name") or "").strip().lower() for p in ordered_products}
    seen = set()
    suggestions: list[dict] = []

    for op in ordered_products:
        matched = find_product_by_name(op.get("name") or "")
        if not matched:
            continue
        for combo_name in matched.get("combo_with") or []:
            combo_lower = combo_name.strip().lower()
            if combo_lower in ordered_names or combo_lower in seen:
                continue
            combo = find_product_by_name(combo_name)
            if combo:
                seen.add(combo_lower)
                suggestions.append(combo)
            if len(suggestions) >= limit:
                return suggestions

    for fallback_q in ("Bright Booster Brightening Face Wash 70 ml",
                       "Brightening Day Cream 20 gms",
                       "Hydrogel Sunscreen SPF 50+++ 20 gms"):
        if len(suggestions) >= limit:
            break
        p = find_product_by_name(fallback_q)
        if not p:
            continue
        key = p["name"].strip().lower()
        if key in ordered_names or key in seen:
            continue
        seen.add(key)
        suggestions.append(p)

    return suggestions
