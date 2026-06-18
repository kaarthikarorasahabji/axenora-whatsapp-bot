"""
Order Manager Service
Handles the order collection flow from Instagram/WhatsApp DMs
Manages order state, collects customer details, and creates orders via Shiprocket/Delhivery
"""

import logging
import re
from typing import Optional, Dict, Any, List
from datetime import datetime
from enum import Enum

logger = logging.getLogger(__name__)


class OrderStep(Enum):
    """Order collection steps"""
    INITIAL = "initial"
    COLLECTING_NAME = "collecting_name"
    COLLECTING_PHONE = "collecting_phone"
    COLLECTING_ADDRESS = "collecting_address"
    COLLECTING_PRODUCTS = "collecting_products"
    COLLECTING_PAYMENT = "collecting_payment"
    CONFIRMING_ORDER = "confirming_order"
    CREATING_ORDER = "creating_order"
    COMPLETED = "completed"


class OrderManager:
    """
    Manages order creation flow from DMs
    
    Flow:
    1. User expresses intent to order
    2. Collect: Name → Phone → Address → Products → Payment Method
    3. Confirm order details
    4. Create order via Shiprocket/Delhivery
    5. Send confirmation with tracking
    """
    
    # In-memory order state (use Redis/DB for production)
    _order_states: Dict[str, Dict[str, Any]] = {}
    
    def __init__(self):
        pass
    
    def get_order_state(self, user_id: str) -> Dict[str, Any]:
        """Get current order state for user"""
        return self._order_states.get(user_id, {
            "step": OrderStep.INITIAL.value,
            "data": {},
            "created_at": None,
            "updated_at": None
        })
    
    def set_order_state(self, user_id: str, state: Dict[str, Any]):
        """Set order state for user"""
        state["updated_at"] = datetime.utcnow().isoformat()
        self._order_states[user_id] = state
    
    def start_order_flow(self, user_id: str, initial_data: Optional[Dict] = None) -> str:
        """Start order collection flow"""
        state = {
            "step": OrderStep.COLLECTING_NAME.value,
            "data": initial_data or {},
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }
        self.set_order_state(user_id, state)
        logger.info(f"Started order flow for {user_id}")
        return self._get_next_prompt(state)
    
    def process_user_input(self, user_id: str, message: str, entities: Dict) -> tuple[str, bool]:
        """
        Process user input in order flow
        
        Returns:
            tuple: (response_message, is_order_complete)
        """
        state = self.get_order_state(user_id)
        step = OrderStep(state.get("step", OrderStep.INITIAL.value))
        data = state.get("data", {})
        
        # Update data with extracted entities
        self._extract_data_from_entities(data, entities)
        
        response = ""
        is_complete = False
        
        if step == OrderStep.COLLECTING_NAME:
            response, is_complete = self._handle_name_collection(user_id, message, data)
        elif step == OrderStep.COLLECTING_PHONE:
            response, is_complete = self._handle_phone_collection(user_id, message, data)
        elif step == OrderStep.COLLECTING_ADDRESS:
            response, is_complete = self._handle_address_collection(user_id, message, data)
        elif step == OrderStep.COLLECTING_PRODUCTS:
            response, is_complete = self._handle_product_collection(user_id, message, data)
        elif step == OrderStep.COLLECTING_PAYMENT:
            response, is_complete = self._handle_payment_collection(user_id, message, data)
        elif step == OrderStep.CONFIRMING_ORDER:
            response, is_complete = self._handle_order_confirmation(user_id, message, data)
        else:
            response = "Let me help you with your order! Please share your name to get started. 🛍️"
        
        return response, is_complete
    
    def complete_order_flow(self, user_id: str, order_result: Dict) -> str:
        """Complete order flow and send confirmation"""
        if user_id in self._order_states:
            del self._order_states[user_id]
        
        if order_result.get("success"):
            tracking_url = order_result.get("tracking_url", "N/A")
            order_id = order_result.get("order_id", "N/A")
            awb = order_result.get("awb_code") or order_result.get("consignment_code", "N/A")
            
            return f"""🎉 Order Confirmed!

Order ID: #{order_id}
AWB: {awb}

Your order will be shipped within 24 hours! 📦

Track: {tracking_url}

Thank you for shopping with Axenora! 💕🌿"""
        else:
            error = order_result.get("error", "Unknown error")
            return f"Sorry, there was an issue creating your order: {error}\n\nPlease contact support: +91 72001 62854 for assistance. 🙏"
    
    def _extract_data_from_entities(self, data: Dict, entities: Dict):
        """Extract order data from LLM entities"""
        mapping = {
            "customer_name": "customer_name",
            "phone": "phone",
            "address": "address",
            "city": "city",
            "state": "state",
            "pincode": "pincode",
            "payment_method": "payment_method",
            "product_name": "products",
            "quantity": "quantity"
        }
        
        for entity_key, data_key in mapping.items():
            if entity_key in entities and entities[entity_key]:
                if data_key == "products":
                    if "products" not in data:
                        data["products"] = []
                    data["products"].append({
                        "name": entities[entity_key],
                        "quantity": entities.get("quantity", 1)
                    })
                else:
                    data[data_key] = entities[entity_key]
    
    def _handle_name_collection(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle name collection step"""
        name = data.get("customer_name") or self._extract_name_from_message(message)
        
        if name and len(name.strip()) >= 2:
            data["customer_name"] = name.strip()
            self._order_states[user_id]["data"] = data
            self._order_states[user_id]["step"] = OrderStep.COLLECTING_PHONE.value
            return f"Nice to meet you, {name}! 🌸 Please share your 10-digit mobile number next. 💕", False
        else:
            return "Please share your full name so I can process your order. 🌸", False
    
    def _handle_phone_collection(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle phone collection step"""
        phone = data.get("phone") or self._extract_phone_from_message(message)
        
        if phone and len(re.sub(r'\D', '', phone)) == 10:
            data["phone"] = phone.strip()
            self._order_states[user_id]["data"] = data
            self._order_states[user_id]["step"] = OrderStep.COLLECTING_ADDRESS.value
            return "Great! 📱 Now please share your complete delivery address with pincode. 🏠💕", False
        else:
            return "Please share a valid 10-digit mobile number for delivery updates. 📱", False
    
    def _handle_address_collection(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle address collection step"""
        address = data.get("address") or message
        pincode = data.get("pincode") or self._extract_pincode_from_message(message)
        
        if pincode and len(pincode) == 6:
            data["address"] = address.strip()
            data["pincode"] = pincode
            self._order_states[user_id]["data"] = data
            self._order_states[user_id]["step"] = OrderStep.COLLECTING_PRODUCTS.value
            return "Perfect! 🏠 Which products would you like to order? You can tell me the product names. 🛍️✨", False
        else:
            return "Please include your 6-digit pincode in the address for smooth delivery. 🏠", False
    
    def _handle_product_collection(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle product collection step"""
        products = data.get("products", [])
        
        if not products:
            product_name = self._extract_product_from_message(message)
            if product_name:
                products.append({"name": product_name, "quantity": 1})
        
        if products:
            data["products"] = products
            self._order_states[user_id]["data"] = data
            self._order_states[user_id]["step"] = OrderStep.COLLECTING_PAYMENT.value
            
            product_list = "\n".join([f"- {p['name']} (Qty: {p.get('quantity', 1)})" for p in products])
            return f"Awesome choices! 🛍️\n\nYour items:\n{product_list}\n\nChoose payment: COD (Cash on Delivery) or Prepaid (FREE delivery)? 💳", False
        else:
            return "Please tell me which products you'd like to order. You can ask me about our products first! ✨", False
    
    def _handle_payment_collection(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle payment method collection step"""
        payment_method = data.get("payment_method") or self._extract_payment_from_message(message)
        
        if payment_method:
            data["payment_method"] = payment_method.upper() if payment_method.upper() in ["COD", "PREPAID"] else "COD"
            data["shipping_charge"] = 0 if data["payment_method"] == "PREPAID" else 60
            
            self._order_states[user_id]["data"] = data
            self._order_states[user_id]["step"] = OrderStep.CONFIRMING_ORDER.value
            
            summary = self._generate_order_summary(data)
            return f"Perfect! 💳\n\nPlease confirm your order:\n{summary}\n\nReply 'YES' to confirm and create your order! ✅", False
        else:
            return "Please choose COD or Prepaid. Prepaid orders get FREE delivery! 💳✨", False
    
    def _handle_order_confirmation(self, user_id: str, message: str, data: Dict) -> tuple[str, bool]:
        """Handle final order confirmation"""
        confirm_keywords = ["yes", "confirm", "ok", "proceed", "create", "order"]
        
        if any(word in message.lower() for word in confirm_keywords):
            self._order_states[user_id]["step"] = OrderStep.CREATING_ORDER.value
            return "Creating your order... Please wait a moment! ⏳✨", False
        else:
            return "No worries! Let me know if you'd like to change anything or proceed with the order. 😊", False
    
    def _generate_order_summary(self, data: Dict) -> str:
        """Generate order summary for confirmation"""
        products = data.get("products", [])
        product_list = "\n".join([f"• {p['name']} x{p.get('quantity', 1)}" for p in products])
        
        subtotal = len(products) * 499
        shipping = data.get("shipping_charge", 60)
        total = subtotal + shipping
        
        return f"""Name: {data.get('customer_name', 'N/A')}
Phone: {data.get('phone', 'N/A')}
Address: {data.get('address', 'N/A')} - {data.get('pincode', 'N/A')}

Products:
{product_list}

Payment: {data.get('payment_method', 'COD')}
Subtotal: ₹{subtotal}
Shipping: ₹{shipping}
Total: ₹{total}"""
    
    def _get_next_prompt(self, state: Dict) -> str:
        """Get next prompt based on state"""
        step = OrderStep(state.get("step", OrderStep.INITIAL.value))
        
        prompts = {
            OrderStep.COLLECTING_NAME: "Awesome! 🛍️ I'll help you order. Please share your name to get started. 💕",
            OrderStep.COLLECTING_PHONE: "Nice! Now please share your 10-digit mobile number. 📱",
            OrderStep.COLLECTING_ADDRESS: "Great! Now share your complete delivery address with pincode. 🏠",
            OrderStep.COLLECTING_PRODUCTS: "Perfect! Which products would you like to order? 🛍️",
            OrderStep.COLLECTING_PAYMENT: "Choose payment: COD or Prepaid (FREE delivery)? 💳",
        }
        
        return prompts.get(step, "How can I help you?")
    
    def _extract_name_from_message(self, message: str) -> Optional[str]:
        """Extract name from message"""
        words = message.split()
        if len(words) >= 2:
            return message.strip()
        return None
    
    def _extract_phone_from_message(self, message: str) -> Optional[str]:
        """Extract phone number from message"""
        phones = re.findall(r'\b\d{10}\b', re.sub(r'\D', ' ', message))
        return phones[0] if phones else None
    
    def _extract_pincode_from_message(self, message: str) -> Optional[str]:
        """Extract pincode from message"""
        pincodes = re.findall(r'\b\d{6}\b', message)
        return pincodes[0] if pincodes else None
    
    def _extract_product_from_message(self, message: str) -> Optional[str]:
        """Extract product name from message"""
        products = ["hair oil", "night repair", "daily glow", "sun guard", "brightening", "face wash"]
        msg_lower = message.lower()
        
        for product in products:
            if product in msg_lower:
                return product.title()
        
        if len(message) < 50:
            return message.title()
        return None
    
    def _extract_payment_from_message(self, message: str) -> Optional[str]:
        """Extract payment method from message"""
        msg_lower = message.lower()
        
        if any(word in msg_lower for word in ["cod", "cash", "delivery", "pay on"]):
            return "COD"
        elif any(word in msg_lower for word in ["prepaid", "online", "upi", "card", "pay now", "free delivery"]):
            return "PREPAID"
        
        return None


# Singleton instance
order_manager = OrderManager()
