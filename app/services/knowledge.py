"""
PDF + text + FAQ knowledge loader.

Ported from the shared knowledge module so the IG bot
answers ONLY from the same source-of-truth PDFs the web chatbot uses.

Reads everything once at startup into memory. Two strings exposed:
  - KNOWLEDGE_TEXT — combined PDFs / text KB (product info)
  - FAQ_TEXT       — managed FAQs (highest-priority answers)

FAQ source:
  - Local data/managed_faqs.json bundled with the IG bot.
    This mirrors the shared chatbot backend and avoids hammering the chatbot
    Space during Instagram DM traffic.
"""

import asyncio
import json
import logging
import random
import re
import time
from pathlib import Path

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# IG bot keeps its data directory at the repo root (next to app/)
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
FAQ_FILE = DATA_DIR / "managed_faqs.json"
FAQ_REMOTE_CACHE_FILE = DATA_DIR / "remote_faqs_cache.json"

KNOWLEDGE_TEXT: str = ""
FAQ_TEXT: str = ""

FAQ_REFRESH_INTERVAL_SECONDS = 30 * 60  # pull from chatbot panel every 30 min (was 5)
FAQ_FETCH_TIMEOUT_SECONDS = 5
FAQ_REMOTE_CACHE_TTL_SECONDS = 60 * 60  # serve cache for 1h before hitting remote again

# Backoff state — when we hit 429 / errors we extend the next-attempt time
_next_remote_attempt_ts: float = 0.0
_remote_backoff_seconds: float = 0.0
_REMOTE_BACKOFF_MIN = 60.0
_REMOTE_BACKOFF_MAX = 60 * 60.0  # cap at 1h


def _clean_text(text: str) -> str:
    """Fix common PDF extraction artifacts."""
    text = text.replace("\x00", "")
    text = re.sub(r"[■□●]", "₹", text)
    text = re.sub(r"\u2018|\u2019", "'", text)
    text = re.sub(r"\u201c|\u201d", '"', text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    # COD is NOT available — overwrite any contradictory legacy text
    text = re.sub(
        r"Yes,\s*COD is available\..*?(?:shared during order confirmation\.?)",
        "COD is NOT available. We are prepaid only — UPI / cards / net banking with free delivery.",
        text,
        flags=re.DOTALL,
    )

    return text.strip()


def _extract_pdfs() -> str:
    """Extract text from every PDF in data/. Requires PyPDF2."""
    try:
        import PyPDF2  # type: ignore
    except Exception as e:  # pragma: no cover - dependency not installed
        logger.warning(f"PyPDF2 not available, skipping PDF extraction: {e}")
        return ""

    texts = []
    if not DATA_DIR.exists():
        logger.warning(f"Knowledge data dir missing: {DATA_DIR}")
        return ""

    for pdf_path in sorted(DATA_DIR.glob("*.pdf")):
        try:
            reader = PyPDF2.PdfReader(str(pdf_path))
            pages = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    pages.append(page_text)
            if pages:
                texts.append(f"[Source: {pdf_path.name}]\n" + "\n".join(pages))
                logger.info(f"KB: extracted {len(pages)} pages from {pdf_path.name}")
        except Exception as e:
            logger.warning(f"KB: failed to extract {pdf_path.name}: {e}")
    return "\n\n".join(texts)


def _load_text_kb() -> str:
    """Pre-extracted authoritative knowledge text file (preferred over PDFs)."""
    kb_path = DATA_DIR / "knowledge_base.txt"
    if kb_path.exists():
        try:
            text = kb_path.read_text(encoding="utf-8")
            logger.info(f"KB: loaded text KB ({len(text)} chars)")
            return text
        except Exception as e:
            logger.warning(f"KB: failed to read text KB: {e}")
    return ""


def _format_faqs(faqs: list[dict]) -> str:
    """Format a list of FAQ dicts into the prompt-ready block."""
    if not faqs:
        return ""
    lines = ["[Managed FAQs — Reference Facts, DO NOT copy word-for-word]"]
    for faq in faqs:
        if not faq.get("enabled", True):
            continue
        # Optional channel filter — if channels list exists and "instagram" isn't in it, skip
        channels = faq.get("channels")
        if channels and "instagram" not in channels:
            continue
        q = faq.get("question", "")
        a = faq.get("answer", "")
        if q and a:
            lines.append(f"Topic: {q}\nKey facts: {a}")
    return "\n\n".join(lines)


def _load_local_faqs() -> list[dict]:
    """Load FAQs from the bundled local file (fallback when remote is down)."""
    if not FAQ_FILE.exists():
        return []
    try:
        return json.loads(FAQ_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"KB: failed to load local FAQs: {e}")
        return []


def _load_remote_cache() -> tuple[list[dict] | None, float]:
    """Read the persisted remote-fetch cache. Returns (faqs, age_seconds)."""
    if not FAQ_REMOTE_CACHE_FILE.exists():
        return None, float("inf")
    try:
        raw = json.loads(FAQ_REMOTE_CACHE_FILE.read_text(encoding="utf-8"))
        faqs = raw.get("faqs") if isinstance(raw, dict) else None
        ts = float(raw.get("fetched_at", 0)) if isinstance(raw, dict) else 0
        if not isinstance(faqs, list):
            return None, float("inf")
        return faqs, max(0.0, time.time() - ts)
    except Exception as e:
        logger.warning(f"KB: failed to read remote FAQ cache: {e}")
        return None, float("inf")


def _save_remote_cache(faqs: list[dict]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        FAQ_REMOTE_CACHE_FILE.write_text(
            json.dumps({"fetched_at": time.time(), "faqs": faqs}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as e:
        logger.warning(f"KB: failed to write remote FAQ cache: {e}")


def _bump_backoff(reason: str) -> None:
    global _next_remote_attempt_ts, _remote_backoff_seconds
    if _remote_backoff_seconds <= 0:
        _remote_backoff_seconds = _REMOTE_BACKOFF_MIN
    else:
        _remote_backoff_seconds = min(_remote_backoff_seconds * 2, _REMOTE_BACKOFF_MAX)
    jitter = random.uniform(0, _remote_backoff_seconds * 0.1)
    _next_remote_attempt_ts = time.time() + _remote_backoff_seconds + jitter
    logger.info(
        f"KB: remote FAQ backoff -> {_remote_backoff_seconds:.0f}s ({reason})"
    )


def _reset_backoff() -> None:
    global _next_remote_attempt_ts, _remote_backoff_seconds
    _remote_backoff_seconds = 0.0
    _next_remote_attempt_ts = 0.0


async def _fetch_remote_faqs() -> list[dict] | None:
    """Fetch live FAQs from the chatbot dashboard panel.

    Honours an in-process backoff window so we don't hammer a 429-ing upstream.
    Returns the FAQ list on success, None on any failure (caller falls back to cache/local).
    """
    base = (settings.SHARED_FAQ_API_BASE or "").rstrip("/")
    if not base:
        return None
    now = time.time()
    if now < _next_remote_attempt_ts:
        remaining = int(_next_remote_attempt_ts - now)
        logger.debug(f"KB: skipping remote FAQ fetch, backoff window {remaining}s")
        return None
    url = f"{base}/api/faq-admin/public/faqs"
    try:
        async with httpx.AsyncClient(timeout=FAQ_FETCH_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
            if resp.status_code == 429:
                _bump_backoff("HTTP 429")
                cached, _cache_age = _load_remote_cache()
                if cached is not None:
                    return cached
                return None
            resp.raise_for_status()
            data = resp.json()
        faqs = data.get("faqs") or []
        if not isinstance(faqs, list):
            return None
        _reset_backoff()
        logger.info(f"KB: fetched {len(faqs)} FAQs from chatbot panel ({base})")
        return faqs
    except httpx.HTTPStatusError as e:
        status = e.response.status_code if e.response is not None else 0
        _bump_backoff(f"HTTP {status}")
        logger.warning(f"KB: remote FAQ fetch failed ({url}): {e}")
        return None
    except Exception as e:
        _bump_backoff(type(e).__name__)
        logger.warning(f"KB: remote FAQ fetch failed ({url}): {e}")
        return None


def _persist_remote_faqs(faqs: list[dict]) -> None:
    """Mirror successfully-fetched remote FAQs to the bundled file so subsequent
    cold starts have the latest content even if the chatbot is briefly down."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        FAQ_FILE.write_text(json.dumps(faqs, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"KB: failed to persist remote FAQs locally: {e}")


async def refresh_faqs_once() -> str:
    """Refresh FAQ_TEXT. Priority: fresh remote → on-disk cache → bundled local."""
    global FAQ_TEXT

    cached, cache_age = _load_remote_cache()
    if cached is not None and cache_age < FAQ_REMOTE_CACHE_TTL_SECONDS:
        # Recent enough — serve cache and skip the network entirely.
        FAQ_TEXT = _format_faqs(cached)
        return FAQ_TEXT

    remote = await _fetch_remote_faqs()
    if remote is not None:
        _persist_remote_faqs(remote)
        _save_remote_cache(remote)
        FAQ_TEXT = _format_faqs(remote)
    elif cached is not None:
        # Remote unavailable but we have a (stale) cache — better than bundled
        FAQ_TEXT = _format_faqs(cached)
    else:
        FAQ_TEXT = _format_faqs(_load_local_faqs())
    return FAQ_TEXT


async def _faq_refresh_loop() -> None:
    """Background task — re-pull FAQs from the panel every few minutes."""
    while True:
        try:
            await asyncio.sleep(FAQ_REFRESH_INTERVAL_SECONDS)
            await refresh_faqs_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"KB: FAQ refresh loop error: {e}")


def initialize_knowledge() -> str:
    """Load PDFs + text KB + (local) FAQs once at startup. Safe to call multiple times.

    Sync-safe: uses local FAQ file. Call `refresh_faqs_once()` (or rely on the
    background loop started by `start_background_refresh()`) to pull live FAQs
    from the chatbot dashboard panel.
    """
    global KNOWLEDGE_TEXT, FAQ_TEXT

    logger.info("Initializing IG bot knowledge base...")

    # Prefer the clean pre-extracted text KB; fall back to live PDF extraction
    text_kb = _load_text_kb()
    parts = []
    if text_kb:
        parts.append(text_kb)
    else:
        pdf_text = _extract_pdfs()
        if pdf_text:
            parts.append(pdf_text)

    KNOWLEDGE_TEXT = _clean_text("\n\n".join(parts))
    FAQ_TEXT = _format_faqs(_load_local_faqs())

    logger.info(
        f"KB ready: knowledge={len(KNOWLEDGE_TEXT)} chars, FAQs={len(FAQ_TEXT)} chars (local)"
    )
    return KNOWLEDGE_TEXT


def start_background_refresh(loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Task | None:
    """FAQs are bundled locally; no remote polling in the IG bot."""
    logger.info("KB: remote FAQ polling disabled; using bundled managed_faqs.json")
    return None


async def _initial_and_loop() -> None:
    """First fetch immediately, then loop forever."""
    await refresh_faqs_once()
    await _faq_refresh_loop()


def get_knowledge() -> str:
    if not KNOWLEDGE_TEXT:
        initialize_knowledge()
    return KNOWLEDGE_TEXT


def get_faqs() -> str:
    if not FAQ_TEXT and not KNOWLEDGE_TEXT:
        initialize_knowledge()
    return FAQ_TEXT
