"""AI Shuffle: Groq-backed music recommendation for Radio Mode."""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Dict, List

import httpx

from app.config import settings
from app.services.ytmusic import search_youtube
from app.utils.logger import setup_logger

_logger = setup_logger(__name__)

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# Covers the model's reasoning as well as the answer, so it is well above what 10 tracks need.
_GROQ_MAX_COMPLETION_TOKENS = 4096

# Simple circuit breaker: open after 3 consecutive failures, reset after 60 s.
_groq_fail_count = 0
_groq_open_until = 0.0


def _format_track_list(tracks: List[Dict]) -> str:
    parts = []
    for t in tracks:
        artist = (t.get("artist") or "Unknown").strip()
        title = (t.get("title") or "Unknown").strip()
        parts.append(f"{artist} - {title}")
    return "; ".join(parts)


async def get_ai_suggestions(tracks: List[Dict]) -> List[Dict[str, str]]:
    """Call Groq with the track sequence and return [{artist, title}] suggestions."""
    global _groq_fail_count, _groq_open_until  # pylint: disable=global-statement

    if not settings.GROQ_API_KEY:
        _logger.warning("GROQ_API_KEY not configured — AI shuffle unavailable")
        return []

    if time.monotonic() < _groq_open_until:
        _logger.warning("AI shuffle circuit open — skipping Groq call (retry after %.0fs)", _groq_open_until - time.monotonic())
        return []

    track_list_str = _format_track_list(tracks)
    prompt = (
        f"I just finished listening to these songs in order: {track_list_str}. "
        "Based on the genre, tempo, and mood of this sequence, suggest 10 new similar tracks "
        "to continue the listening session. "
        'Return ONLY a JSON array with no extra text: [{"artist": "...", "title": "..."}]. '
        "Do not repeat any song from the provided list."
    )

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                _GROQ_URL,
                headers={
                    "Authorization": f"Bearer {settings.GROQ_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.GROQ_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.75,
                    "max_completion_tokens": _GROQ_MAX_COMPLETION_TOKENS,
                    "reasoning_effort": "low",
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()

            # Strip markdown code fences if the model wraps output
            if content.startswith("```"):
                lines = content.splitlines()
                content = "\n".join(
                    line for line in lines if not line.startswith("```")
                ).strip()

            # Try strict parse first; fall back to regex extraction of the
            # [...] block so minor LLM formatting issues (trailing commas,
            # extra trailing text) don't abort the whole shuffle.
            suggestions = None
            try:
                suggestions = json.loads(content)
            except json.JSONDecodeError:
                m = re.search(r'\[[\s\S]*\]', content)
                if m:
                    try:
                        suggestions = json.loads(m.group())
                    except json.JSONDecodeError:
                        _logger.warning("Groq response JSON unparseable even after extraction")

            if isinstance(suggestions, list):
                _groq_fail_count = 0  # reset on success
                return [
                    s for s in suggestions
                    if isinstance(s, dict) and s.get("artist") and s.get("title")
                ]
    except Exception:
        _groq_fail_count += 1
        if _groq_fail_count >= 3:
            _groq_open_until = time.monotonic() + 60.0
            _logger.error(
                "AI shuffle circuit opened after %d failures; will retry in 60s", _groq_fail_count
            )
        _logger.exception("Groq AI shuffle request failed")
    return []


async def resolve_suggestions_to_tracks(suggestions: List[Dict[str, str]]) -> List[dict]:
    """Search YouTube Music for each suggestion; return up to 10 track dicts."""
    results: List[dict] = []
    for s in suggestions:
        if len(results) >= 10:
            break
        artist = s.get("artist", "").strip()
        title = s.get("title", "").strip()
        query = f"{artist} {title}".strip()
        if not query:
            continue
        try:
            yt_results = await asyncio.to_thread(search_youtube, query, limit=3)
            if yt_results:
                results.append(yt_results[0])
        except Exception:
            _logger.debug("YouTube search failed for '%s'", query, exc_info=True)
    return results
