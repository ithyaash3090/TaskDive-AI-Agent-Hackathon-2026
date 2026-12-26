"""Ephemeral in-memory PII token vault and RAM-only raw frame store."""

from __future__ import annotations

import re
import threading
from collections import defaultdict

import numpy as np

TOKEN_PATTERN = re.compile(r"\[[A-Z0-9_]+]")


class EphemeralTokenVault:
    """Thread-safe RAM-only vault mapping PII raw values to deterministic tokens."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._counters: dict[str, int] = defaultdict(int)
        self._raw_to_token: dict[tuple[str, str], str] = {}
        self._token_to_raw: dict[str, str] = {}
        self._raw_frames: dict[str, np.ndarray] = {}

    def tokenize(self, category: str, raw_value: str) -> str:
        """Return a deterministic ephemeral token like [EMAIL_1] for raw_value."""
        norm_cat = re.sub(r"[^A-Z0-9_]", "_", category.strip().upper())
        if not norm_cat:
            norm_cat = "PII"
        key = (norm_cat, raw_value)

        with self._lock:
            existing = self._raw_to_token.get(key)
            if existing is not None:
                return existing

            self._counters[norm_cat] += 1
            token = f"[{norm_cat}_{self._counters[norm_cat]}]"
            self._raw_to_token[key] = token
            self._token_to_raw[token] = raw_value
            return token

    def resolve(self, token: str) -> str | None:
        """Return the raw value for a token, or None if not present."""
        with self._lock:
            return self._token_to_raw.get(token)

    def detokenize(self, text: str) -> str:
        """Re-hydrate all known tokens in text back to their raw values."""
        if not text or "[" not in text:
            return text

        with self._lock:
            mapping = dict(self._token_to_raw)

        return TOKEN_PATTERN.sub(
            lambda m: mapping.get(m.group(0), m.group(0)),
            text,
        )

    def store_raw_frame(self, frame_id: str, image_bgr: np.ndarray) -> None:
        """Store a raw frame in RAM only (never persisted to disk)."""
        with self._lock:
            self._raw_frames[frame_id] = np.ascontiguousarray(image_bgr)

    def get_raw_frame(self, frame_id: str) -> np.ndarray | None:
        """Retrieve a copy of a stored raw frame from RAM, if present."""
        with self._lock:
            frame = self._raw_frames.get(frame_id)
            return frame.copy() if frame is not None else None

    @property
    def token_count(self) -> int:
        """Return number of distinct tokens stored in the vault."""
        with self._lock:
            return len(self._token_to_raw)

    @property
    def frame_count(self) -> int:
        """Return number of raw frames retained in RAM."""
        with self._lock:
            return len(self._raw_frames)

    def clear(self) -> None:
        """Wipe all stored tokens and raw frames from memory."""
        with self._lock:
            self._counters.clear()
            self._raw_to_token.clear()
            self._token_to_raw.clear()
            self._raw_frames.clear()
