"""
Google Sheets Client
Stores user language preferences and conversation logs
"""

import httpx
import logging
import json
from typing import Optional, Dict
from datetime import datetime
from google.oauth2 import service_account
from googleapiclient.discovery import build
from app.config import settings

logger = logging.getLogger(__name__)


class GoogleSheetsClient:
    def __init__(self):
        self.spreadsheet_id = settings.GOOGLE_SHEETS_ID
        self.service_account_email = settings.GOOGLE_SERVICE_ACCOUNT_EMAIL
        self.private_key = settings.GOOGLE_PRIVATE_KEY.replace("\\n", "\n") if settings.GOOGLE_PRIVATE_KEY else ""
        
        # Initialize credentials
        if self.private_key and self.service_account_email:
            try:
                credentials = service_account.Credentials.from_service_account_info({
                    "type": "service_account",
                    "project_id": "axenora-whatsapp",
                    "private_key_id": "key-id",
                    "private_key": self.private_key,
                    "client_email": self.service_account_email,
                    "client_id": "client-id",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                })
                
                self.service = build("sheets", "v4", credentials=credentials)
                logger.info("Google Sheets client initialized")
            except Exception as e:
                logger.error(f"Google Sheets init error: {e}")
                self.service = None
        else:
            logger.warning("Google Sheets credentials not configured")
            self.service = None
    
    async def get_user_language(self, phone: str) -> Optional[str]:
        """
        Get stored language preference for user
        
        Args:
            phone: Phone number (without +)
        
        Returns:
            Language code or None
        """
        if not self.service:
            return None
        
        try:
            # Read from UserLanguages sheet
            sheet = self.service.spreadsheets()
            result = sheet.values().get(
                spreadsheetId=self.spreadsheet_id,
                range="UserLanguages!A:B"
            ).execute()
            
            values = result.get("values", [])
            
            # Search for phone number
            for row in values[1:]:  # Skip header
                if len(row) >= 2 and row[0] == phone:
                    language = row[1]
                    logger.info(f"Found stored language for {phone}: {language}")
                    return language
            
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
        Save user language preference
        
        Args:
            phone: Phone number (without +)
            language: Language code
            contact_name: Contact name
        
        Returns:
            True if saved successfully
        """
        if not self.service:
            return False
        
        try:
            sheet = self.service.spreadsheets()
            
            # Check if exists
            existing = await self.get_user_language(phone)
            
            if existing:
                # Update existing row
                # Find row number first
                result = sheet.values().get(
                    spreadsheetId=self.spreadsheet_id,
                    range="UserLanguages!A:A"
                ).execute()
                
                values = result.get("values", [])
                row_num = None
                
                for i, row in enumerate(values[1:], start=2):
                    if row and row[0] == phone:
                        row_num = i
                        break
                
                if row_num:
                    # Update language and timestamp
                    update_data = [
                        [language, contact_name, datetime.utcnow().isoformat()]
                    ]
                    sheet.values().update(
                        spreadsheetId=self.spreadsheet_id,
                        range=f"UserLanguages!B{row_num}:D{row_num}",
                        valueInputOption="RAW",
                        body={"values": update_data}
                    ).execute()
                    logger.info(f"Updated language for {phone}: {language}")
                    return True
            else:
                # Append new row
                new_row = [[
                    phone,
                    language,
                    contact_name,
                    datetime.utcnow().isoformat(),
                    "",  # message
                    "",  # intent
                    "",  # reply
                    datetime.utcnow().isoformat(),  # created_at
                    datetime.utcnow().isoformat()   # updated_at
                ]]
                
                sheet.values().append(
                    spreadsheetId=self.spreadsheet_id,
                    range="UserLanguages!A:I",
                    valueInputOption="RAW",
                    body={"values": new_row}
                ).execute()
                
                logger.info(f"Saved language for {phone}: {language}")
                return True
        
        except Exception as e:
            logger.error(f"Google Sheets save language error: {e}")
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
        Log conversation to Google Sheets
        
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
        if not self.service:
            return False
        
        try:
            sheet = self.service.spreadsheets()
            
            # Append to ConversationLog sheet
            new_row = [[
                phone,
                language,
                contact_name,
                datetime.utcnow().isoformat(),
                message[:500],  # Truncate long messages
                intent,
                reply[:500]
            ]]
            
            sheet.values().append(
                spreadsheetId=self.spreadsheet_id,
                range="ConversationLog!A:G",
                valueInputOption="RAW",
                body={"values": new_row}
            ).execute()
            
            logger.info(f"Logged conversation for {phone}: {intent}")
            return True
        
        except Exception as e:
            logger.error(f"Google Sheets log error: {e}")
            return False
    
    async def get_conversation_history(self, phone: str, limit: int = 10) -> list:
        """
        Get conversation history for a user
        
        Args:
            phone: Phone number
            limit: Max conversations to return
        
        Returns:
            List of conversation records
        """
        if not self.service:
            return []
        
        try:
            sheet = self.service.spreadsheets()
            
            result = sheet.values().get(
                spreadsheetId=self.spreadsheet_id,
                range="ConversationLog!A:G"
            ).execute()
            
            values = result.get("values", [])
            headers = values[0] if values else []
            
            # Filter by phone and return recent
            conversations = []
            for row in values[1:]:
                if len(row) > 0 and row[0] == phone:
                    conv = dict(zip(headers, row))
                    conversations.append(conv)
                    
                    if len(conversations) >= limit:
                        break
            
            return conversations
        
        except Exception as e:
            logger.error(f"Google Sheets history error: {e}")
            return []
