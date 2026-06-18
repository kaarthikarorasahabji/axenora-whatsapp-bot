"""
Shared HTTP Client Pool
Provides a single, reusable httpx.AsyncClient for all services
"""

import httpx
import logging

logger = logging.getLogger(__name__)


class HTTPClientPool:
    """
    Singleton HTTP client pool for connection reuse.
    
    Benefits:
    - Reduces connection overhead (no TCP/TLS handshake per request)
    - Connection keepalive for faster subsequent requests
    - Proper connection limits to avoid resource exhaustion
    """
    
    _instance = None
    _client = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def get_client(self, timeout: float = 30.0) -> httpx.AsyncClient:
        """
        Get or create the shared HTTP client.
        
        Args:
            timeout: Default timeout for requests
            
        Returns:
            Shared httpx.AsyncClient instance
        """
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=timeout,
                limits=httpx.Limits(
                    max_connections=50,
                    max_keepalive_connections=20,
                    keepalive_expiry=300.0  # 5 minutes
                )
            )
            logger.info("Created shared HTTP client pool")
        return self._client
    
    async def close(self):
        """Close the shared client (call on app shutdown)"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            logger.info("Closed shared HTTP client pool")


# Global singleton instance
http_pool = HTTPClientPool()
