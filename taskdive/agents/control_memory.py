"""Remember successful accessibility patterns per application, never user data."""

from __future__ import annotations

import json
import os
from pathlib import Path
from contextlib import suppress
from tempfile import NamedTemporaryFile


class ControlMemory:
    """A hint for reordering available UIA operations, never permission to act."""

    def __init__(self, app, directory=None):
        self.path = (
            Path(directory or os.getenv("TASKDIVE_STATE_DIR", ".taskdive"))
            / "control-patterns.json"
        )
        self.app = app.casefold()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def preferred(self, operation, choices):
        saved = self._read().get(self.app + "/" + operation)
        return sorted(choices, key=lambda choice: choice != saved)

    def remember(self, operation, method):
        key = self.app + "/" + operation
        data = self._read()
        if data.get(key) == method:
            return
        data[key] = method
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as out:
                temporary = Path(out.name)
                json.dump(data, out, sort_keys=True)
            temporary.replace(self.path)
        except OSError:
            # A logging failure must never cause a second dispatch.
            if temporary:
                with suppress(OSError):
                    temporary.unlink()
