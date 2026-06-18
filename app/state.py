"""
Shared mutable state — imported by main.py and handler modules.

Keeps conversation memory, language memory, debounce buffers, and
per-user locks in one place so handlers can read/write without
circular imports.
"""

import asyncio
import os
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from app.config import settings

# Conversation memory with TTL
conversation_memory: Dict[str, dict] = {}
conversation_language_memory: Dict[str, dict] = {}
CONVERSATION_MAX_TURNS = 6
INACTIVITY_FOLLOWUP_DELAY_SECONDS = int(
    os.getenv("INACTIVITY_FOLLOWUP_DELAY_SECONDS", str((60 * 60) + (10 * 60)))
)
INACTIVITY_CLEAR_DELAY_SECONDS = int(
    os.getenv("INACTIVITY_CLEAR_DELAY_SECONDS", str(60 * 60))
)
CONVERSATION_TTL = INACTIVITY_FOLLOWUP_DELAY_SECONDS + INACTIVITY_CLEAR_DELAY_SECONDS
POST_CHECKOUT_CONVERSATION_TTL = CONVERSATION_TTL
CHECKOUT_FOLLOWUP_DELAY_SECONDS = INACTIVITY_FOLLOWUP_DELAY_SECONDS

# Message deduplication
_seen_messages: Dict[str, list] = defaultdict(list)
_DEDUP_MAX = 20

# Checkout followup tasks
_checkout_followup_tasks: Dict[str, asyncio.Task] = {}

# Per-user processing locks
_user_processing_locks: Dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

# Debounce buffers
_debounce_buffers: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
_debounce_tasks: Dict[str, asyncio.Task] = {}
_debounce_generation_ids: Dict[str, int] = defaultdict(int)

# 24-hour messaging window tracking (WhatsApp-specific)
_last_customer_message_ts: Dict[str, float] = {}
WHATSAPP_24H_WINDOW = 24 * 60 * 60
