# Copyright 2027 Melior Industries
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Restart the viewer after its code changes, so edits take effect without a manual restart."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
ERROR_LOG = FOLDER / "reload-error.log"
# builds the real window once, so code that would crash is never swapped in
CHECK = ("import tkinter as tk, relay, viewer;"
         "server = relay.create_server(port=0);"
         "viewer.LiveCodeApp(tk.Tk(), server)")


def snapshot(folder):
    return {path.name: path.stat().st_mtime_ns
            for path in folder.glob("*.py") if not path.name.startswith("test_")}


def check(folder):
    """Return an empty string if the code in folder starts, else why it does not."""
    try:
        result = subprocess.run(
            [sys.executable, "-c", CHECK], cwd=folder, capture_output=True, text=True,
            timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    return "" if result.returncode == 0 else result.stderr or f"exit {result.returncode}"


def wait_for_change(server, folder=FOLDER, interval=2.0, settle=5.0, error_log=ERROR_LOG):
    """Block until changed code is saved, loads cleanly and no request is running."""
    loaded = snapshot(folder)
    rejected = None
    while True:
        time.sleep(interval)
        now = snapshot(folder)
        if now == loaded or now == rejected:
            continue
        if server.active or time.time() - max(now.values()) / 1e9 < settle:
            continue
        error = check(folder)
        if error:
            rejected = now
            error_log.write_text(error, encoding="utf-8")
        elif not server.active and snapshot(folder) == now:
            error_log.unlink(missing_ok=True)
            return


def restart(server):
    server.shutdown()
    server.server_close()
    subprocess.Popen([sys.executable, str(FOLDER / "viewer.py")], cwd=FOLDER)
    os._exit(0)


def start(server):
    def run():
        wait_for_change(server)
        restart(server)

    threading.Thread(target=run, daemon=True).start()
