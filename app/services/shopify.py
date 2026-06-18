"""
Shopify API Client
Fetches products and orders from Shopify Admin API
Uses shared HTTP client pool for connection reuse
"""

import asyncio
import httpx
import logging
import time
from typing import List, Dict, Optional, Any, Tuple
from app.config import settings
from app.services.http_client import http_pool

logger = logging.getLogger(__name__)


class ShopifyClient:
    # TTL caches keyed by (query, limit). Survives the life of the worker.
    _products_cache: Dict[Tuple[Optional[str], int], Tuple[float, List[Dict]]] = {}
    _PRODUCTS_TTL_SECONDS = 86400  # one worker-day; refreshed on Space restart
    # Tight timeout for the LLM hot-path. Order/customer lookups keep the
    # original 15s budget via self.timeout.
    _PRODUCTS_FETCH_TIMEOUT = 4.0
    _products_lock: Optional[asyncio.Lock] = None

    def __init__(self):
        self.base_url = f"https://{settings.SHOPIFY_STORE_DOMAIN}/admin/api/{settings.SHOPIFY_API_VERSION}"
        self.headers = {
            "X-Shopify-Access-Token": settings.SHOPIFY_ACCESS_TOKEN,
            "Content-Type": "application/json"
        }
        self.timeout = 15.0  # seconds

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        if cls._products_lock is None:
            cls._products_lock = asyncio.Lock()
        return cls._products_lock

    @classmethod
    def invalidate_products_cache(cls) -> None:
        cls._products_cache.clear()

    async def get_products(self, query: Optional[str] = None, limit: int = 10) -> List[Dict]:
        """Fetch products from Shopify with a 5-min in-memory TTL cache.

        The IG bot hot-path calls this on every LLM turn that lacks a local
        KB match. Without caching, every cold message pays a 1-3s Shopify
        roundtrip; with caching we pay it once per 5 minutes per (query, limit).
        """
        cache_key = (query, limit)
        now = time.monotonic()
        cached = self._products_cache.get(cache_key)
        if cached and now - cached[0] < self._PRODUCTS_TTL_SECONDS:
            return cached[1]

        # Single-flight: avoid stampeding Shopify when many requests miss
        # the cache simultaneously.
        async with self._get_lock():
            cached = self._products_cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < self._PRODUCTS_TTL_SECONDS:
                return cached[1]

            try:
                params = {"limit": limit}
                if query:
                    params["title"] = query

                client = http_pool.get_client(timeout=self._PRODUCTS_FETCH_TIMEOUT)

                response = await client.get(
                    f"{self.base_url}/products.json",
                    headers=self.headers,
                    params=params,
                )

                if response.status_code == 200:
                    result = response.json()
                    products = result.get("products", [])
                    self._products_cache[cache_key] = (time.monotonic(), products)
                    logger.info(f"Fetched {len(products)} products from Shopify (cached for 5min)")
                    return products
                else:
                    logger.error(f"Shopify products error: {response.status_code}")
                    return cached[1] if cached else []

            except Exception as e:
                logger.error(f"Shopify products error: {e}")
                # On timeout/error, serve stale cache if we have one — better
                # than blocking the LLM turn or sending the customer an empty
                # product list.
                return cached[1] if cached else []

    @staticmethod
    def normalize_phone(phone: str) -> str:
        """Normalize phone to last 10 digits (handles +91, 91, etc)."""
        import re
        digits = re.sub(r"\D", "", phone or "")
        if len(digits) > 10:
            return digits[-10:]
        return digits

    async def get_orders_by_phone(self, phone: str, limit: int = 5) -> List[Dict]:
        """
        Fetch orders by phone number with robust Indian phone normalization.
        """
        try:
            clean_phone = self.normalize_phone(phone)
            
            # Strategy 1: Try Shopify's customer search by phone
            customers = await self._search_customers_by_phone(clean_phone)
            
            if customers:
                orders = []
                for customer in customers[:3]:
                    customer_orders = await self._get_orders_by_customer_id(customer.get("id"))
                    orders.extend(customer_orders)
                    if len(orders) >= limit:
                        break
                
                logger.info(f"Found {len(orders)} orders for phone {phone} via customer search")
                return orders[:limit]
            
            # Strategy 2: Fall back to fetching recent orders
            return await self._get_orders_by_phone_fallback(clean_phone, limit)
                
        except Exception as e:
            logger.error(f"Shopify orders error: {e}")
            return []
    
    async def _search_customers_by_phone(self, phone: str) -> List[Dict]:
        """Search customers by phone number"""
        try:
            client = http_pool.get_client(timeout=self.timeout)
            
            response = await client.get(
                f"{self.base_url}/customers/search.json",
                headers=self.headers,
                params={"query": f"phone:{phone}"}
            )
            
            if response.status_code == 200:
                result = response.json()
                return result.get("customers", [])
            else:
                return []
                
        except Exception as e:
            return []
    
    async def _get_orders_by_customer_id(self, customer_id: str, limit: int = 10) -> List[Dict]:
        """Fetch orders by customer ID"""
        try:
            client = http_pool.get_client(timeout=self.timeout)
            
            response = await client.get(
                f"{self.base_url}/customers/{customer_id}/orders.json",
                headers=self.headers,
                params={"limit": limit, "status": "any"}
            )
            
            if response.status_code == 200:
                result = response.json()
                return result.get("orders", [])
            else:
                return []
                
        except Exception as e:
            return []
    
    async def get_orders_by_email(self, email: str, limit: int = 5) -> List[Dict]:
        """Fetch orders by email address."""
        try:
            client = http_pool.get_client(timeout=self.timeout)
            response = await client.get(
                f"{self.base_url}/orders.json",
                headers=self.headers,
                params={"email": email, "limit": limit, "status": "any"}
            )
            if response.status_code == 200:
                return response.json().get("orders", [])
            return []
        except Exception as e:
            logger.error(f"Shopify orders by email error: {e}")
            return []

    async def get_order_by_name(self, order_name: str, limit: int = 1) -> List[Dict]:
        """Fetch order by order name/number (e.g. #1001)."""
        try:
            name = order_name.strip().lstrip("#")
            client = http_pool.get_client(timeout=self.timeout)
            response = await client.get(
                f"{self.base_url}/orders.json",
                headers=self.headers,
                params={"name": name, "limit": limit, "status": "any"}
            )
            if response.status_code == 200:
                return response.json().get("orders", [])
            return []
        except Exception as e:
            logger.error(f"Shopify order by name error: {e}")
            return []

    async def create_order(self, order_data: Dict) -> Dict:
        """
        Create an order in Shopify (paid / unfulfilled) so it appears in the admin alongside CRM orders.

        Expected order_data keys:
            customer_name, phone, email, address, city, state, pincode,
            products: [{name, quantity, price?}],
            total_amount, shipping_charge, payment_method ("PREPAID"),
            order_id (external ref — e.g., IG-xxxx), awb (optional),
            tracking_url (optional), courier_name (optional).
        """
        try:
            name = order_data.get("customer_name") or "Instagram Customer"
            first, _, last = name.partition(" ")
            email = order_data.get("email") or f"ig.{order_data.get('phone','noemail')}@example-store.com"

            line_items = []
            for p in order_data.get("products", []):
                line_items.append({
                    "title": p.get("name") or "Axenora Product",
                    "quantity": int(p.get("quantity", 1) or 1),
                    "price": str(p.get("price") or 0),
                })
            if not line_items:
                line_items.append({"title": "Axenora Product", "quantity": 1, "price": "0"})

            shipping_address = {
                "first_name": first or name,
                "last_name": last or "",
                "address1": order_data.get("address") or "",
                "city": order_data.get("city") or "",
                "province": order_data.get("state") or "",
                "country": order_data.get("country") or "India",
                "zip": order_data.get("pincode") or "",
                "phone": order_data.get("phone") or "",
            }

            note_attrs = [
                {"name": "source", "value": "Instagram DM"},
                {"name": "external_order_id", "value": order_data.get("order_id", "")},
            ]
            if order_data.get("awb"):
                note_attrs.append({"name": "awb", "value": order_data.get("awb")})
            if order_data.get("tracking_url"):
                note_attrs.append({"name": "tracking_url", "value": order_data.get("tracking_url")})
            if order_data.get("courier_name"):
                note_attrs.append({"name": "courier", "value": order_data.get("courier_name")})

            payload = {
                "order": {
                    "email": email,
                    "phone": order_data.get("phone"),
                    "financial_status": "paid",  # prepaid-only
                    "send_receipt": False,
                    "send_fulfillment_receipt": False,
                    "line_items": line_items,
                    "customer": {
                        "first_name": first or name,
                        "last_name": last or "",
                        "email": email,
                        "phone": order_data.get("phone"),
                    },
                    "shipping_address": shipping_address,
                    "billing_address": shipping_address,
                    "note": f"Order placed via Instagram DM. External ID: {order_data.get('order_id','')}",
                    "note_attributes": note_attrs,
                    "tags": "Instagram DM, Auto-order",
                    "source_name": "instagram",
                }
            }

            client = http_pool.get_client(timeout=20.0)
            response = await client.post(
                f"{self.base_url}/orders.json",
                headers=self.headers,
                json=payload,
            )

            if response.status_code in (200, 201):
                created = response.json().get("order", {})
                logger.info(f"Shopify order created #{created.get('name')} (id={created.get('id')})")
                return {
                    "success": True,
                    "shopify_order_id": created.get("id"),
                    "shopify_order_name": created.get("name"),
                    "order_admin_url": f"https://{settings.SHOPIFY_STORE_DOMAIN}/admin/orders/{created.get('id')}",
                }
            logger.error(f"Shopify create_order failed: {response.status_code} - {response.text[:300]}")
            return {"success": False, "error": f"Shopify {response.status_code}", "details": response.text[:300]}
        except Exception as e:
            logger.error(f"Shopify create_order error: {e}")
            return {"success": False, "error": str(e)}

    async def cancel_order(self, shopify_order_id: int, reason: str = "customer") -> Dict[str, Any]:
        """Cancel a Shopify order by numeric ID (uses /orders/{id}/cancel.json)."""
        if not shopify_order_id:
            return {"success": False, "error": "shopify_order_id required"}
        try:
            client = http_pool.get_client(timeout=20.0)
            response = await client.post(
                f"{self.base_url}/orders/{shopify_order_id}/cancel.json",
                headers=self.headers,
                json={"reason": reason, "email": False, "refund": False},
            )
            if response.status_code in (200, 201):
                logger.info(f"Shopify order {shopify_order_id} cancelled")
                return {"success": True, "shopify_order_id": shopify_order_id}
            logger.error(f"Shopify cancel_order failed: {response.status_code} - {response.text[:300]}")
            return {"success": False, "error": f"Shopify {response.status_code}", "details": response.text[:300]}
        except Exception as e:
            logger.error(f"Shopify cancel_order error: {e}")
            return {"success": False, "error": str(e)}

    async def create_url_redirect(self, path: str, target: str) -> Dict[str, Any]:
        """Create a branded Shopify redirect path for a generated cart link."""
        try:
            clean_path = path if path.startswith("/") else f"/{path}"
            payload = {"redirect": {"path": clean_path, "target": target}}
            client = http_pool.get_client(timeout=20.0)
            response = await client.post(
                f"{self.base_url}/redirects.json",
                headers=self.headers,
                json=payload,
            )
            if response.status_code in (200, 201):
                redirect = response.json().get("redirect", {})
                return {
                    "success": True,
                    "path": redirect.get("path") or clean_path,
                    "target": redirect.get("target") or target,
                    "id": redirect.get("id"),
                }
            logger.error(f"Shopify redirect create failed: {response.status_code} - {response.text[:300]}")
            return {"success": False, "error": f"Shopify {response.status_code}", "details": response.text[:300]}
        except Exception as e:
            logger.error(f"Shopify redirect create error: {e}")
            return {"success": False, "error": str(e)}

    async def _get_orders_by_phone_fallback(self, phone: str, limit: int = 5) -> List[Dict]:
        """Fallback: Fetch recent orders and filter client-side"""
        try:
            client = http_pool.get_client(timeout=self.timeout)
            
            response = await client.get(
                f"{self.base_url}/orders.json",
                headers=self.headers,
                params={"limit": 100, "status": "any"}
            )

            if response.status_code == 200:
                result = response.json()
                all_orders = result.get("orders", [])

                matching_orders = []
                for order in all_orders:
                    shipping_phone = self.normalize_phone(order.get("shipping_address", {}).get("phone", ""))
                    billing_phone = self.normalize_phone(order.get("billing_address", {}).get("phone", ""))
                    customer_phone = self.normalize_phone(
                        order.get("customer", {}).get("default_address", {}).get("phone", "")
                        or order.get("customer", {}).get("phone", "")
                    )

                    if phone in (shipping_phone, billing_phone, customer_phone):
                        matching_orders.append(order)
                    elif len(phone) >= 7 and (phone in shipping_phone or phone in billing_phone or phone in customer_phone):
                        matching_orders.append(order)

                    if len(matching_orders) >= limit:
                        break

                logger.info(f"Found {len(matching_orders)} orders for phone {phone} via fallback")
                return matching_orders
            else:
                return []

        except Exception as e:
            logger.error(f"Shopify orders fallback error: {e}")
            return []
