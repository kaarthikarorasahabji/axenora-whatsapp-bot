"""
Shiprocket & Delhivery API Integration for Direct Order Creation
Creates shipping orders directly from Instagram/WhatsApp DMs
"""

import httpx
import logging
import hmac
import hashlib
from typing import Optional, Dict, Any, List
from datetime import datetime
from app.config import settings

logger = logging.getLogger(__name__)


class ShiprocketClient:
    """Shiprocket API client for creating orders directly from DMs"""
    
    def __init__(self):
        self.base_url = settings.SHIPROCKET_API_BASE_URL
        self.api_key = settings.SHIPROCKET_API_KEY
        self.api_token = settings.SHIPROCKET_API_TOKEN
        self.enabled = settings.SHIPROCKET_ENABLED
        self.mock_mode = settings.SHIPROCKET_MOCK_MODE
        
    def _get_headers(self) -> Dict[str, str]:
        """Get authentication headers"""
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        elif self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers
    
    async def create_order(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Create order in Shiprocket
        
        Args:
            order_data: Dict containing:
                - order_id: Unique order ID
                - order_date: ISO format date
                - pickup_location: Pickup location name
                - billing_customer_name, billing_address, billing_city, billing_state, 
                  billing_country, billing_pincode, billing_phone, billing_email
                - shipping_customer_name, shipping_address, shipping_city, 
                  shipping_state, shipping_country, shipping_pincode, shipping_phone
                - items: List of product items with name, sku, price, qty
                - payment_method: COD/Prepaid
                - total_amount: Order total
                - shipping_charge: Delivery charge
        """
        if not self.enabled and not self.mock_mode:
            return {
                "success": False,
                "error": "Shiprocket not configured. Please contact support.",
                "mock_mode": False
            }
        
        # Mock mode for testing
        if self.mock_mode or not self.api_key:
            logger.info(f"MOCK Shiprocket order: {order_data.get('order_id')}")
            return {
                "success": True,
                "mock_mode": True,
                "order_id": order_data.get("order_id"),
                "shipment_id": f"SR{int(datetime.utcnow().timestamp())}",
                "awb_code": f"MOCK{int(datetime.utcnow().timestamp())}",
                "tracking_url": f"https://track.shiprocket.in/orders/{order_data.get('order_id')}",
                "message": "Mock order created (configure Shiprocket API key for live orders)"
            }
        
        try:
            # Format payload for Shiprocket API
            payload = self._format_order_payload(order_data)
            
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.base_url}/orders/create/adhoc",
                    headers=self._get_headers(),
                    json=payload
                )
                response.raise_for_status()
                result = response.json()
                
                logger.info(f"Shiprocket order created: {result}")
                return {
                    "success": True,
                    "mock_mode": False,
                    "order_id": order_data.get("order_id"),
                    "shipment_id": result.get("shipment_id"),
                    "awb_code": result.get("awb_code"),
                    "tracking_url": f"https://track.shiprocket.in/orders/{order_data.get('order_id')}",
                    "courier_name": result.get("courier_name", "Shiprocket"),
                    "message": "Order created successfully!"
                }
                
        except httpx.HTTPStatusError as e:
            logger.error(f"Shiprocket API error: {e.response.status_code} - {e.response.text}")
            return {
                "success": False,
                "error": f"Shiprocket API error: {e.response.status_code}",
                "details": e.response.text[:200]
            }
        except Exception as e:
            logger.error(f"Shiprocket order creation failed: {e}")
            return {
                "success": False,
                "error": "Failed to create order. Please try again.",
                "details": str(e)
            }
    
    def _format_order_payload(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """Format order data for Shiprocket API"""
        # Shiprocket expects specific field names
        return {
            "order_id": order_data.get("order_id"),
            "order_date": order_data.get("order_date", datetime.utcnow().isoformat()),
            "pickup_location": order_data.get("pickup_location", "Default"),
            
            # Billing = Shipping (for most D2C orders)
            "billing_customer_name": order_data.get("billing_customer_name") or order_data.get("customer_name"),
            "billing_address": order_data.get("billing_address") or order_data.get("address"),
            "billing_city": order_data.get("billing_city") or order_data.get("city"),
            "billing_state": order_data.get("billing_state") or order_data.get("state"),
            "billing_country": order_data.get("billing_country", "India"),
            "billing_pincode": order_data.get("billing_pincode") or order_data.get("pincode"),
            "billing_phone": order_data.get("billing_phone") or order_data.get("phone"),
            "billing_email": order_data.get("billing_email") or order_data.get("email", "customer@example.com"),
            
            # Shipping address
            "shipping_customer_name": order_data.get("shipping_customer_name") or order_data.get("customer_name"),
            "shipping_address": order_data.get("shipping_address") or order_data.get("address"),
            "shipping_city": order_data.get("shipping_city") or order_data.get("city"),
            "shipping_state": order_data.get("shipping_state") or order_data.get("state"),
            "shipping_country": order_data.get("shipping_country", "India"),
            "shipping_pincode": order_data.get("shipping_pincode") or order_data.get("pincode"),
            "shipping_phone": order_data.get("shipping_phone") or order_data.get("phone"),
            
            # Order details
            "items": order_data.get("items", []),
            "payment_method": order_data.get("payment_method", "COD"),
            "total_amount": order_data.get("total_amount"),
            "shipping_charge": order_data.get("shipping_charge", 0),
            "cod_amount": order_data.get("cod_amount", order_data.get("total_amount")),
            
            # Additional fields
            "channel_id": order_data.get("channel_id", "WhatsApp"),
            "comment": order_data.get("comment", f"Order from WhatsApp DM - {datetime.utcnow().isoformat()}"),
        }
    
    async def assign_awb(self, shipment_id: str, courier_id: Optional[int] = None) -> Dict[str, Any]:
        """Assign AWB to shipment"""
        if not self.enabled and not self.mock_mode:
            return {"success": False, "error": "Shiprocket not configured"}
        
        if self.mock_mode or not self.api_key:
            return {
                "success": True,
                "mock_mode": True,
                "shipment_id": shipment_id,
                "awb_code": f"MOCK{shipment_id}"
            }
        
        try:
            payload = {"shipment_id": shipment_id}
            if courier_id:
                payload["courier_id"] = courier_id
                
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(
                    f"{self.base_url}/courier/assign/awb",
                    headers=self._get_headers(),
                    json=payload
                )
                response.raise_for_status()
                return {"success": True, **response.json()}
        except Exception as e:
            logger.error(f"AWB assignment failed: {e}")
            return {"success": False, "error": str(e)}
    
    async def schedule_pickup(self, shipment_ids: List[str], pickup_date: Optional[str] = None) -> Dict[str, Any]:
        """Schedule pickup for shipments"""
        if not self.enabled and not self.mock_mode:
            return {"success": False, "error": "Shiprocket not configured"}
        
        if self.mock_mode or not self.api_key:
            return {
                "success": True,
                "mock_mode": True,
                "shipment_ids": shipment_ids,
                "pickup_date": pickup_date or "Next business day",
                "message": "Mock pickup scheduled"
            }
        
        try:
            payload = {"shipment_id": shipment_ids}
            if pickup_date:
                payload["pickup_date"] = pickup_date
                
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(
                    f"{self.base_url}/courier/generate/pickup",
                    headers=self._get_headers(),
                    json=payload
                )
                response.raise_for_status()
                return {"success": True, **response.json()}
        except Exception as e:
            logger.error(f"Pickup scheduling failed: {e}")
            return {"success": False, "error": str(e)}
    
    async def track_order(self, order_id: str) -> Dict[str, Any]:
        """Track order status"""
        if not self.enabled and not self.mock_mode:
            return {"success": False, "error": "Shiprocket not configured"}
        
        if self.mock_mode or not self.api_key:
            return {
                "success": True,
                "mock_mode": True,
                "order_id": order_id,
                "status": "In Transit",
                "tracking_history": [
                    {"date": datetime.utcnow().isoformat(), "status": "Order Created", "location": "System"}
                ]
            }
        
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.base_url}/courier/track",
                    headers=self._get_headers(),
                    params={"order_id": order_id}
                )
                response.raise_for_status()
                return {"success": True, **response.json()}
        except Exception as e:
            logger.error(f"Tracking failed: {e}")
            return {"success": False, "error": str(e)}


class DelhiveryClient:
    """Delhivery API client for creating orders"""
    
    def __init__(self):
        self.base_url = settings.DELHIVERY_API_BASE_URL
        self.api_token = settings.DELHIVERY_API_TOKEN
        self.enabled = settings.DELHIVERY_ENABLED
        self.mock_mode = settings.DELHIVERY_MOCK_MODE
        
    def _get_headers(self) -> Dict[str, str]:
        """Get authentication headers"""
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Token {self.api_token}"
        return headers
    
    async def create_order(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """Create order in Delhivery"""
        if not self.enabled and not self.mock_mode:
            return {
                "success": False,
                "error": "Delhivery not configured. Please contact support.",
                "mock_mode": False
            }
        
        # Mock mode for testing
        if self.mock_mode or not self.api_token:
            logger.info(f"MOCK Delhivery order: {order_data.get('order_id')}")
            return {
                "success": True,
                "mock_mode": True,
                "order_id": order_data.get("order_id"),
                "consignment_code": f"DLH{int(datetime.utcnow().timestamp())}",
                "tracking_url": f"https://track.delhivery.com/orders/{order_data.get('order_id')}",
                "message": "Mock order created (configure Delhivery API token for live orders)"
            }
        
        try:
            payload = self._format_order_payload(order_data)
            
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.base_url}/packages/json/",
                    headers=self._get_headers(),
                    json=payload
                )
                response.raise_for_status()
                result = response.json()
                
                logger.info(f"Delhivery order created: {result}")
                return {
                    "success": True,
                    "mock_mode": False,
                    "order_id": order_data.get("order_id"),
                    "consignment_code": result.get("consignment_code"),
                    "tracking_url": f"https://track.delhivery.com/track/{result.get('consignment_code')}",
                    "message": "Order created successfully!"
                }
                
        except httpx.HTTPStatusError as e:
            logger.error(f"Delhivery API error: {e.response.status_code} - {e.response.text}")
            return {
                "success": False,
                "error": f"Delhivery API error: {e.response.status_code}",
                "details": e.response.text[:200]
            }
        except Exception as e:
            logger.error(f"Delhivery order creation failed: {e}")
            return {
                "success": False,
                "error": "Failed to create order. Please try again.",
                "details": str(e)
            }
    
    def _format_order_payload(self, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """Format order data for Delhivery API"""
        return {
            "name": order_data.get("customer_name"),
            "address": order_data.get("address"),
            "city": order_data.get("city"),
            "state": order_data.get("state"),
            "pincode": order_data.get("pincode"),
            "phone": order_data.get("phone"),
            "email": order_data.get("email", "customer@example.com"),
            "cod_amount": order_data.get("cod_amount", order_data.get("total_amount")),
            "order_value": order_data.get("total_amount"),
            "items": order_data.get("items", []),
            "payment_type": "COD" if order_data.get("payment_method") == "COD" else "PREPAID",
        }
    
    async def track_order(self, consignment_code: str) -> Dict[str, Any]:
        """Track order status"""
        if not self.enabled and not self.mock_mode:
            return {"success": False, "error": "Delhivery not configured"}
        
        if self.mock_mode or not self.api_token:
            return {
                "success": True,
                "mock_mode": True,
                "consignment_code": consignment_code,
                "status": "In Transit",
                "tracking_history": [
                    {"date": datetime.utcnow().isoformat(), "status": "Order Created", "location": "System"}
                ]
            }
        
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.base_url}/packages/json/",
                    headers=self._get_headers(),
                    params={"waybill": consignment_code}
                )
                response.raise_for_status()
                return {"success": True, **response.json()}
        except Exception as e:
            logger.error(f"Delhivery tracking failed: {e}")
            return {"success": False, "error": str(e)}


# Singleton instances
shiprocket_client = ShiprocketClient()
delhivery_client = DelhiveryClient()


def get_shipping_client(preferred_provider: Optional[str] = None):
    """Get appropriate shipping client based on preference or availability"""
    if preferred_provider == "delhivery":
        return delhivery_client
    elif preferred_provider == "shiprocket":
        return shiprocket_client
    
    # Default: prefer Shiprocket if both available
    if shiprocket_client.enabled or shiprocket_client.mock_mode:
        return shiprocket_client
    if delhivery_client.enabled or delhivery_client.mock_mode:
        return delhivery_client
    
    return shiprocket_client  # Return Shiprocket as default
