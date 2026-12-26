"""Launch live TaskDive Studio bound to 127.0.0.1 with local SQLite audit data."""

from __future__ import annotations

import argparse
import sys

import uvicorn

from taskdive.config import StorageConfig
from taskdive.memory.store import TaskDiveMemoryStore
from web.app import PROTOTYPES_DIR, create_studio_app


def build_live_studio_app():
    """Construct Studio app connected to local SQLite audit DB and recorded traces."""
    storage = StorageConfig()
    store = TaskDiveMemoryStore(storage.sqlite_path)
    return create_studio_app(
        memory_store=store,
        traces_dir=PROTOTYPES_DIR / "traces",
        extra_traces_dirs=(storage.traces_dir,),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Loopback port (8765)")
    args = parser.parse_args(argv)

    live_app = build_live_studio_app()
    uvicorn.run(live_app, host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
