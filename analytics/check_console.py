"""Exercise a production Angular build with a disposable copy of the Step 4 replay."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time

import uvicorn

from .api import create_app
from .config import ROOT, Settings
from .operations import Operations


def main():
    settings = Settings.load()
    folder = max((p for p in (ROOT/"batch/target").glob("orders-*") if (p/"orders.csv").exists()),
                 key=lambda p: (p/"orders.csv").stat().st_mtime)
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        for name in ["orders.csv", "jobs.csv"]:
            shutil.copyfile(folder / name, Path(tmp) / name)
        os.environ["CVS_CONSOLE_DB"] = "replay"
        app = create_app(settings, Operations(settings, Path(tmp)))
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(50):
                if server.started:
                    break
                time.sleep(.1)
            subprocess.run(["node", "e2e.mjs", f"http://127.0.0.1:{sock.getsockname()[1]}"],
                           cwd=ROOT/"console", check=True, timeout=120)
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
