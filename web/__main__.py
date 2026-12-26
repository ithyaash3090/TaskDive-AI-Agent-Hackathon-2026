"""Serve TaskDive Workflows on this computer."""

from __future__ import annotations

import argparse
import socket
import sys
import webbrowser
from http.client import HTTPConnection, HTTPException

import uvicorn

from web.app import app

HOST = "127.0.0.1"
# Earlier TaskDive installs sometimes keep previews on 8765 through 8768.
DEFAULT_PORTS = (8765, 8769)


def running(port: int) -> bool:
    client = HTTPConnection(HOST, port, timeout=1)
    try:
        client.request("GET", "/workflows")
        response = client.getresponse()
        return response.status == 200 and b"/static/workspace/app.js" in response.read(
            1024
        )
    except (HTTPException, OSError):
        return False
    finally:
        client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="Use a specific loopback port")
    parser.add_argument(
        "--open", action="store_true", help="Open Workflows in the browser"
    )
    args = parser.parse_args(argv)
    ports = (args.port,) if args.port is not None else DEFAULT_PORTS

    # Reuse the existing origin even if the preferred port has since become free.
    # Theme and saved tasks are both scoped to that origin by the browser.
    for port in ports:
        if running(port):
            url = f"http://{HOST}:{port}/workflows"
            if args.open:
                webbrowser.open(url)
            print(f"Workflows is running at {url}")
            return 0

    with socket.socket() as listener:
        for port in ports:
            url = f"http://{HOST}:{port}/workflows"
            try:
                listener.bind((HOST, port))
                break
            except OSError:
                continue
        else:
            parser.error("Workflows could not start. Choose a free port with --port.")

        class WorkflowServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets)
                if args.open and self.started:
                    webbrowser.open(url)

        config = uvicorn.Config(
            app,
            host=HOST,
            port=port,
            access_log=False,
            log_config=uvicorn.config.LOGGING_CONFIG if sys.stderr else None,
        )
        WorkflowServer(config).run(sockets=[listener])
        return 0


if __name__ == "__main__":
    sys.exit(main())
