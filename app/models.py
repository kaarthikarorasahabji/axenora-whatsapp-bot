"""
Pydantic Models for Request/Response Validation
"""

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime


# ============================================================================
# WHATSAPP WEBHOOK MODELS
# ============================================================================

class WhatsAppMessage(BaseModel):
    from_number: str = Field(..., alias="from")
    id: Optional[str] = None
    timestamp: Optional[str] = None
    type: str = "text"
    text: Optional[Dict[str, str]] = None


class WhatsAppContact(BaseModel):
    profile: Optional[Dict[str, str]] = None
    wa_id: Optional[str] = None


class WhatsAppValue(BaseModel):
    messaging_product: Optional[str] = None
    messages: Optional[List[WhatsAppMessage]] = None
    contacts: Optional[List[WhatsAppContact]] = None
    statuses: Optional[List[Dict]] = None


class WhatsAppChange(BaseModel):
    value: Optional[WhatsAppValue] = None
    field: Optional[str] = None


class WhatsAppEntry(BaseModel):
    id: str
    changes: List[WhatsAppChange]


class WhatsAppWebhook(BaseModel):
    object: str
    entry: List[WhatsAppEntry]


# ============================================================================
# TEST MODELS
# ============================================================================

class TestMessage(BaseModel):
    from_number: str = Field(..., description="Phone number with country code")
    message: str = Field(..., description="User message text")
    test_case: Optional[str] = Field(None, description="Test case identifier")
    contact_name: Optional[str] = Field("Test User", description="Contact name")


class TestResponse(BaseModel):
    success: bool
    response: str
    intent: str
    language: str
    products: Optional[List[Dict]] = []
    execution_time_ms: int


# ============================================================================
# SERVICE MODELS
# ============================================================================

class LanguageDetectionResult(BaseModel):
    language: str
    confidence: float
    is_language_query: bool = False
    detected_script: Optional[str] = None


class IntentDetectionResult(BaseModel):
    intent: str  # product_inquiry, order_tracking, language_selection, general
    confidence: float
    entities: Dict[str, Any] = {}


class Product(BaseModel):
    id: str
    title: str
    handle: str
    price: str
    available: bool
    url: str
    description: Optional[str] = None
    images: List[str] = []


class Order(BaseModel):
    order_number: str
    status: str
    fulfillment: str
    total: str
    tracking: Optional[Dict] = None
    url: str


class ConversationLog(BaseModel):
    phone: str
    language: str
    contact_name: str
    message: str
    intent: str
    reply: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)


# ============================================================================
# RESPONSE MODELS
# ============================================================================

class WhatsAppResponse(BaseModel):
    messaging_product: str = "whatsapp"
    to: str
    type: str = "text"
    text: Dict[str, str]


class HealthResponse(BaseModel):
    status: str
    service: str
    timestamp: str
    version: str
