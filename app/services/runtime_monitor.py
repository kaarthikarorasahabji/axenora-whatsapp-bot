from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any
import time


class AutomationRuntimeMonitor:
    def __init__(self, *, service_name: str, channel_name: str, max_events: int = 250):
        self.service_name = service_name
        self.channel_name = channel_name
        self.started_at = time.time()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)

    def _mask_actor(self, actor_id: str | None) -> str | None:
        if not actor_id:
            return None
        actor_id = str(actor_id)
        if len(actor_id) <= 6:
            return actor_id
        return f"{actor_id[:3]}...{actor_id[-3:]}"

    def record_event(
        self,
        *,
        direction: str,
        event_type: str,
        actor_id: str | None,
        status: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._events.appendleft(
            {
                "timestamp": datetime.utcnow().isoformat(),
                "direction": direction,
                "event_type": event_type,
                "actor_id": self._mask_actor(actor_id),
                "status": status,
                "summary": summary[:240],
                "metadata": metadata or {},
            }
        )

    def list_events(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return list(self._events)[:limit]

    def list_conversations(self, conversation_memory: dict[str, dict[str, Any]], *, limit: int = 20) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        for actor_id, payload in conversation_memory.items():
            messages = payload.get("messages", [])
            last_active = payload.get("last_active")
            last_turn = messages[-1] if messages else {}
            summaries.append(
                {
                    "actor_id": self._mask_actor(actor_id),
                    "last_active_at": datetime.utcfromtimestamp(last_active).isoformat() if last_active else None,
                    "turn_count": len(messages),
                    "last_message": str(last_turn.get("message", ""))[:160],
                    "last_reply": str(last_turn.get("reply", ""))[:160],
                }
            )

        summaries.sort(key=lambda item: item.get("last_active_at") or "", reverse=True)
        return summaries[:limit]

    def prune_runtime_state(
        self,
        *,
        conversation_memory: dict[str, dict[str, Any]],
        conversation_ttl: int,
        rate_limit_store: dict[str, list[float]],
        rate_limit_window: int,
    ) -> None:
        now = time.time()

        expired_conversations = [
            actor_id
            for actor_id, payload in conversation_memory.items()
            if now - payload.get("last_active", 0) > conversation_ttl
        ]
        for actor_id in expired_conversations:
            conversation_memory.pop(actor_id, None)

        expired_ips = []
        for ip_address, timestamps in rate_limit_store.items():
            fresh = [value for value in timestamps if now - value < rate_limit_window]
            if fresh:
                rate_limit_store[ip_address] = fresh
            else:
                expired_ips.append(ip_address)

        for ip_address in expired_ips:
            rate_limit_store.pop(ip_address, None)

    def build_status(
        self,
        *,
        provider_config: dict[str, bool],
        conversation_memory: dict[str, dict[str, Any]],
        rate_limit_store: dict[str, list[float]],
    ) -> dict[str, Any]:
        now = time.time()
        recent_window = now - 300
        recent_events = [
            event
            for event in self._events
            if datetime.fromisoformat(event["timestamp"]).timestamp() >= recent_window
        ]

        return {
            "service": self.service_name,
            "channel": self.channel_name,
            "uptime_seconds": int(now - self.started_at),
            "provider_config": provider_config,
            "provider_ready": all(provider_config.values()) if provider_config else False,
            "active_conversations": len(conversation_memory),
            "tracked_clients": len(rate_limit_store),
            "last_event_at": self._events[0]["timestamp"] if self._events else None,
            "events": {
                "buffered": len(self._events),
                "recent_total": len(recent_events),
                "recent_inbound": sum(1 for event in recent_events if event["direction"] == "inbound"),
                "recent_outbound": sum(1 for event in recent_events if event["direction"] == "outbound"),
                "recent_errors": sum(1 for event in recent_events if event["status"] == "error"),
            },
        }
