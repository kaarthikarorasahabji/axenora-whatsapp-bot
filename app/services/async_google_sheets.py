"""
Async Google Sheets Client
Non-blocking Google Sheets operations using aiohttp instead of synchronous googleapiclient

CRITICAL FIX: The original implementation used googleapiclient's blocking .execute() calls
inside async functions, which blocked the entire event loop. This implementation uses
aiohttp for truly async operations.
"""

import aiohttp
import logging
import json
from typing import Optional, Dict, List
from datetime import datetime
from google.oauth2 import service_account
from google.auth.transport.requests import Request
from app.config import settings
from app.services.http_client import http_pool

logger = logging.getLogger(__name__)


class AsyncGoogleSheetsClient:
    """
    Async Google Sheets client using aiohttp.
    
    Benefits:
    - Non-blocking I/O (doesn't block event loop)
    - Proper async/await patterns
    - Connection pooling via shared httpx client
    - Token refresh handling
    """
    
    SHEETS_API_URL = "https://sheets.googleapis.com/v4/spreadsheets"
    SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
    
    def __init__(self):
        self.spreadsheet_id = settings.GOOGLE_SHEETS_ID
        self.service_account_email = settings.GOOGLE_SERVICE_ACCOUNT_EMAIL
        self.private_key = settings.GOOGLE_PRIVATE_KEY.replace("\\n", "\n") if settings.GOOGLE_PRIVATE_KEY else ""
        self._credentials = None
        self._token_expiry = None
        self._is_configured = False
        
        # Initialize credentials
        if self.private_key and self.service_account_email and self.spreadsheet_id:
            if self.private_key == "your_private_key_here" or self.spreadsheet_id == "your_spreadsheet_id_here":
                logger.warning("Google Sheets not properly configured. Using placeholder values.")
                return
            
            try:
                self._credentials = service_account.Credentials.from_service_account_info({
                    "type": "service_account",
                    "project_id": "axenora",
                    "private_key": self.private_key,
                    "client_email": self.service_account_email,
                    "client_id": "client-id",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }, scopes=self.SCOPES)
                self._is_configured = True
                logger.info("Async Google Sheets client initialized")
            except Exception as e:
                logger.error(f"Google Sheets init error: {e}")
        else:
            logger.warning("Google Sheets credentials not configured. Conversation logging will be disabled.")
    
    def _get_access_token(self) -> Optional[str]:
        """Get valid access token, refreshing if necessary"""
        if not self._credentials:
            return None
        
        # Check if token needs refresh
        if not self._credentials.valid or self._token_expiry is None:
            try:
                self._credentials.refresh(Request())
                self._token_expiry = self._credentials.expiry
                logger.debug("Google Sheets token refreshed")
            except Exception as e:
                logger.error(f"Token refresh failed: {e}")
                return None
        
        return self._credentials.token
    
    async def get_user_language(self, phone: str) -> Optional[str]:
        """
        Get stored language preference for user (async, non-blocking)
        
        Args:
            phone: Phone number (without +)
            
        Returns:
            Language code or None
        """
        if not self._is_configured:
            return None
        
        try:
            token = self._get_access_token()
            if not token:
                return None
            
            client = http_pool.get_client()
            
            # Fetch sheet data
            url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/UserLanguages!A:B"
            headers = {"Authorization": f"Bearer {token}"}
            
            response = await client.get(url, headers=headers)
            
            if response.status_code == 200:
                data = response.json()
                values = data.get("values", [])
                
                # Search for phone number
                for row in values[1:]:  # Skip header
                    if len(row) >= 2 and row[0] == phone:
                        return row[1]
                
                return None
            else:
                logger.error(f"Google Sheets API error: {response.status_code}")
                return None
                
        except Exception as e:
            logger.error(f"Google Sheets get language error: {e}")
            return None
    
    async def save_user_language(
        self,
        phone: str,
        language: str,
        contact_name: str = ""
    ) -> bool:
        """
        Save user language preference (async, non-blocking)
        
        Args:
            phone: Phone number (without +)
            language: Language code
            contact_name: Contact name
            
        Returns:
            True if saved successfully
        """
        if not self._is_configured:
            return False
        
        try:
            token = self._get_access_token()
            if not token:
                return False
            
            client = http_pool.get_client()
            
            # First check if user exists
            existing = await self.get_user_language(phone)
            
            if existing:
                # Update existing row
                return await self._update_user_language(phone, language, contact_name, token)
            else:
                # Append new row
                return await self._append_user_language(phone, language, contact_name, token)
                
        except Exception as e:
            logger.error(f"Google Sheets save language error: {e}")
            return False
    
    async def _update_user_language(
        self,
        phone: str,
        language: str,
        contact_name: str,
        token: str
    ) -> bool:
        """Update existing user language"""
        try:
            client = http_pool.get_client()
            
            # Find row number
            url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/UserLanguages!A:A"
            headers = {"Authorization": f"Bearer {token}"}
            
            response = await client.get(url, headers=headers)
            values = response.json().get("values", [])
            
            row_num = None
            for i, row in enumerate(values[1:], start=2):
                if row and row[0] == phone:
                    row_num = i
                    break
            
            if row_num:
                # Update row
                update_url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/UserLanguages!B{row_num}:D{row_num}"
                update_data = {
                    "values": [[language, contact_name, datetime.utcnow().isoformat()]]
                }
                
                update_response = await client.put(
                    update_url,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    json=update_data,
                    params={"valueInputOption": "RAW"}
                )
                
                if update_response.status_code == 200:
                    logger.info(f"Updated language for {phone}: {language}")
                    return True
                else:
                    logger.error(f"Update failed: {update_response.status_code}")
                    return False
            
            return False
            
        except Exception as e:
            logger.error(f"Update language error: {e}")
            return False
    
    async def _append_user_language(
        self,
        phone: str,
        language: str,
        contact_name: str,
        token: str
    ) -> bool:
        """Append new user language"""
        try:
            client = http_pool.get_client()
            
            url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/UserLanguages:append"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            
            new_row = [[
                phone,
                language,
                contact_name,
                datetime.utcnow().isoformat(),
                "", "", "",  # message, intent, reply
                datetime.utcnow().isoformat(),  # created_at
                datetime.utcnow().isoformat()   # updated_at
            ]]
            
            response = await client.post(
                url,
                headers=headers,
                json={"values": new_row},
                params={"valueInputOption": "RAW"}
            )
            
            if response.status_code == 200:
                logger.info(f"Saved language for {phone}: {language}")
                return True
            else:
                logger.error(f"Append failed: {response.status_code}")
                return False
                
        except Exception as e:
            logger.error(f"Append language error: {e}")
            return False
    
    async def log_conversation(
        self,
        phone: str,
        language: str,
        contact_name: str,
        message: str,
        intent: str,
        reply: str
    ) -> bool:
        """
        Log conversation to Google Sheets (async, non-blocking)
        
        Args:
            phone: Phone number
            language: Language used
            contact_name: Contact name
            message: User message
            intent: Detected intent
            reply: Bot response
            
        Returns:
            True if logged successfully
        """
        if not self._is_configured:
            return False
        
        try:
            token = self._get_access_token()
            if not token:
                return False
            
            client = http_pool.get_client()
            
            url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/ConversationLog:append"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            
            new_row = [[
                phone,
                language,
                contact_name,
                datetime.utcnow().isoformat(),
                message[:500],  # Truncate long messages
                intent,
                reply[:500]
            ]]
            
            response = await client.post(
                url,
                headers=headers,
                json={"values": new_row},
                params={"valueInputOption": "RAW"}
            )
            
            if response.status_code == 200:
                logger.info(f"Logged conversation for {phone}: {intent}")
                return True
            else:
                logger.error(f"Log failed: {response.status_code}")
                return False
                
        except Exception as e:
            logger.error(f"Google Sheets log error: {e}")
            return False
    
    async def get_conversation_history(self, phone: str, limit: int = 10) -> List[Dict]:
        """
        Get conversation history for a user (async, non-blocking)
        
        Args:
            phone: Phone number
            limit: Max conversations to return
            
        Returns:
            List of conversation records
        """
        if not self._is_configured:
            return []
        
        try:
            token = self._get_access_token()
            if not token:
                return []
            
            client = http_pool.get_client()
            
            url = f"{self.SHEETS_API_URL}/{self.spreadsheet_id}/values/ConversationLog!A:G"
            headers = {"Authorization": f"Bearer {token}"}
            
            response = await client.get(url, headers=headers)
            
            if response.status_code == 200:
                data = response.json()
                values = data.get("values", [])
                
                if not values:
                    return []
                
                headers = values[0] if values else []
                conversations = []
                
                for row in values[1:]:
                    if len(row) > 0 and row[0] == phone:
                        conv = dict(zip(headers, row))
                        conversations.append(conv)
                        
                        if len(conversations) >= limit:
                            break
                
                return conversations
            else:
                return []
                
        except Exception as e:
            logger.error(f"Google Sheets history error: {e}")
            return []
