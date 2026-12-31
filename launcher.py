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

import argparse
import base64
import csv
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox


BASE_DIR = Path(__file__).resolve().parent
VIEWER_PATH = BASE_DIR / "viewer.py"
LAUNCHER_PATH = BASE_DIR / "launcher.py"
CONFIG_PATH = BASE_DIR / ".livecode_config.json"
PID_PATH = BASE_DIR / ".livecode_viewer.pid"
POLL_SECONDS = 3
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

APP_ORDER = ("opencode", "claude", "lmstudio")
APP_LABELS = {
    "opencode": "OpenCode",
    "claude": "Claude Code / Claude",
    "lmstudio": "LM Studio",
}
DEFAULT_CONFIG = {
    "mode": "manual",
    "apps": list(APP_ORDER),
    "python": "",
    "startup": False,
    "start_menu": True,
}

BG = "#0b0d12"
SURFACE = "#15171d"
SURFACE_RAISED = "#1b1e26"
BORDER = "#2b2f3a"
FG = "#e5e7eb"
MUTED = "#9ca3af"
ACCENT = "#f97316"


def load_config():
    config = dict(DEFAULT_CONFIG)
    config["apps"] = list(DEFAULT_CONFIG["apps"])
    try:
        saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if isinstance(saved, dict):
        config.update(saved)
    if config.get("mode") not in {"auto", "manual", "disabled"}:
        config["mode"] = "manual"
    apps = config.get("apps")
    if not isinstance(apps, list):
        apps = list(DEFAULT_CONFIG["apps"])
    config["apps"] = [app for app in APP_ORDER if app in apps]
    for key in ("startup", "start_menu"):
        if not isinstance(config.get(key), bool):
            config[key] = DEFAULT_CONFIG[key]
    if not isinstance(config.get("python"), str):
        config["python"] = ""
    return config


def save_config(config):
    config_to_save = {key: value for key, value in config.items() if key in DEFAULT_CONFIG}
    config_to_save["apps"] = [app for app in APP_ORDER if app in config.get("apps", [])]
    temporary = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    temporary.write_text(json.dumps(config_to_save, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, CONFIG_PATH)
    return config_to_save


def _usable_python(path):
    try:
        if not path.is_file():
            return None
        if path.name.lower() == "python.exe":
            sibling = path.with_name("pythonw.exe")
            if sibling.is_file():
                return sibling
        return path
    except OSError:
        return None


def resolve_python(config):
    candidates = []
    configured = config.get("python", "")
    if configured:
        candidates.append(Path(configured).expanduser())
    if sys.executable:
        candidates.append(Path(sys.executable))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        python_root = Path(local_app_data) / "Programs" / "Python"
        if python_root.is_dir():
            candidates.extend(sorted(
                python_root.glob("Python*/pythonw.exe"),
                key=lambda path: path.name,
                reverse=True,
            ))
    for executable in ("pythonw.exe", "python.exe"):
        found = shutil.which(executable)
        if found:
            candidates.append(Path(found))
    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate).casefold()
            if key in seen:
                continue
            seen.add(key)
            usable = _usable_python(candidate)
            if usable is not None:
                return str(usable)
        except OSError:
            continue
    return ""


def _output_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8-sig", errors="replace")
    return value or ""


def read_processes():
    """Return process names/paths, or None when Windows cannot provide them."""
    if os.name != "nt":
        return []
    query = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Select-Object Name,ExecutablePath,CommandLine,ProcessId | "
        "ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True,
            timeout=8,
            creationflags=NO_WINDOW,
        )
        if result.returncode == 0 and _output_text(result.stdout).strip():
            data = json.loads(_output_text(result.stdout))
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list):
                return data
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return read_processes_fallback()


def read_processes_fallback():
    """Fallback using tasklist; it has names but not command lines."""
    if os.name != "nt":
        return []
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=8,
            creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            return None
        processes = []
        for row in csv.reader(io.StringIO(_output_text(result.stdout))):
            if len(row) >= 2:
                processes.append({"Name": row[0], "ProcessId": row[1]})
        return processes
    except (OSError, subprocess.SubprocessError):
        return None


def _process_basename(value):
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def _standalone_command(command, app):
    if app == "opencode":
        pattern = r"(?:^|[\s\"'])(?:opencode(?:\.exe)?)(?:[\s\"']|$)"
    elif app == "claude":
        pattern = r"(?:^|[\s\"'])(?:claude(?:\.exe)?)(?:[\s\"']|$)"
    else:
        pattern = r"(?:^|[\s\"'])(?:lm[ -]?studio(?:\.exe)?)(?:[\s\"']|$)"
    return re.search(pattern, command) is not None


_APP_EXECUTABLE_PATTERNS = {
    "opencode": r"opencode(?:[._-](?:cli|desktop|pty))?(?:\.exe)?",
    "claude": r"claude(?:[._-]code)?(?:\.exe)?",
    "lmstudio": r"lm[ _-]?studio(?:\.exe)?",
}


def _identity_has_app(identity, app):
    pattern = _APP_EXECUTABLE_PATTERNS[app]
    return re.search(rf"(?:^| ){pattern}(?= |$)", identity) is not None


def detect_apps(processes, enabled=None):
    if enabled is None:
        enabled = APP_ORDER
    enabled = set(enabled)
    found = set()
    for process in processes or []:
        if not isinstance(process, dict):
            continue
        name = _process_basename(process.get("Name"))
        executable = _process_basename(process.get("ExecutablePath"))
        identity = name + " " + executable
        command = str(process.get("CommandLine") or "").casefold()
        # Do not mistake the supervisor's own PowerShell query for an app.
        if "get-ciminstance win32_process" in command:
            continue

        # Prefer the executable name. Command-line fallback is limited to
        # explicit app invocations, not paths such as .config\\opencode or
        # .lmstudio\\models that can belong to unrelated helper processes.
        if _identity_has_app(identity, "opencode") or _standalone_command(command, "opencode"):
            found.add("opencode")
        if (
            _identity_has_app(identity, "claude")
            or any(marker in command for marker in (
                "claude-code", "claude_code", "@anthropic-ai/claude-code",
            ))
            or _standalone_command(command, "claude")
        ):
            found.add("claude")
        if _identity_has_app(identity, "lmstudio") or _standalone_command(command, "lmstudio"):
            found.add("lmstudio")
    return [app for app in APP_ORDER if app in found and app in enabled]


def find_viewer_processes(processes):
    target = str(VIEWER_PATH).casefold().replace("/", "\\")
    parent = str(BASE_DIR).casefold().replace("/", "\\")
    found = []
    for process in processes or []:
        if not isinstance(process, dict):
            continue
        command = str(process.get("CommandLine") or "").casefold().replace("/", "\\")
        if "viewer.py" in command and (target in command or parent in command):
            found.append(process)
    return found


def find_hidden_supervisor_processes(processes):
    target = str(LAUNCHER_PATH).casefold().replace("/", "\\")
    parent = str(BASE_DIR).casefold().replace("/", "\\")
    found = []
    for process in processes or []:
        if not isinstance(process, dict):
            continue
        command = str(process.get("CommandLine") or "").casefold().replace("/", "\\")
        if "--hidden" in command and "launcher.py" in command:
            if target in command or parent in command:
                found.append(process)
    return found


def port_in_use(port=None):
    if port is None:
        try:
            port = int(os.environ.get("LIVECODE_PORT", "8081"))
        except ValueError:
            port = 8081
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(0.25)
            return connection.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False


def kill_process(pid):
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F"],
            capture_output=True,
            timeout=5,
            creationflags=NO_WINDOW,
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass


def create_shortcut(link, target, arguments, working_directory):
    if os.name != "nt":
        raise OSError("Windows shortcuts require Windows")

    def quote(value):
        return str(value).replace("'", "''")

    script = (
        "$s=New-Object -ComObject WScript.Shell;"
        f"$l=$s.CreateShortcut('{quote(link)}');"
        f"$l.TargetPath='{quote(target)}';"
        f"$l.Arguments='{quote(arguments)}';"
        f"$l.WorkingDirectory='{quote(working_directory)}';"
        "$l.Save()"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive",
            "-EncodedCommand", encoded,
        ],
        capture_output=True,
        timeout=10,
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        error = _output_text(result.stderr).strip()
        raise OSError(error or "Could not create the shortcut")


def set_startup_enabled(enabled, python):
    app_data = os.environ.get("APPDATA")
    if not app_data:
        if enabled:
            raise OSError("APPDATA is not available")
        return
    startup = (
        Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    )
    link = startup / "LiveCode Launcher.lnk"
    if enabled:
        startup.mkdir(parents=True, exist_ok=True)
        create_shortcut(link, python, f'"{LAUNCHER_PATH}" --start', BASE_DIR)
    else:
        link.unlink(missing_ok=True)


def set_start_menu_enabled(enabled, python):
    app_data = os.environ.get("APPDATA")
    if not app_data:
        if enabled:
            raise OSError("APPDATA is not available")
        return
    programs = Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    link = programs / "LiveCode Launcher.lnk"
    if enabled:
        programs.mkdir(parents=True, exist_ok=True)
        create_shortcut(link, python, f'"{LAUNCHER_PATH}" --start', BASE_DIR)
    else:
        link.unlink(missing_ok=True)


# Backwards-compatible name for the original setup code.
def create_start_menu_shortcut(python):
    set_start_menu_enabled(True, python)


class Supervisor:
    def __init__(
        self,
        config,
        process_reader=None,
        port_check=None,
        popen=None,
        kill_pid=None,
    ):
        self.config = config
        self.process_reader = process_reader or read_processes
        self.port_check = port_check or port_in_use
        self.popen = popen or subprocess.Popen
        self.kill_pid = kill_pid or kill_process
        self.process = None
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.apps = []
        self.status = "Manual control"
        self._running = False

    def snapshot(self):
        with self.lock:
            return {
                "mode": self.config.get("mode", "manual"),
                "apps": list(self.apps),
                "running": self._running,
                "status": self.status,
            }

    def _tracked_process_running(self):
        process = self.process
        if process is None:
            return False
        try:
            return process.poll() is None
        except (OSError, AttributeError):
            return False

    def viewer_running(self, processes=None):
        with self.lock:
            if self._tracked_process_running():
                self._running = True
                return True
        if processes is None:
            try:
                processes = self.process_reader()
            except Exception:
                processes = None
        if processes is not None and find_viewer_processes(processes):
            return True
        return False

    def start_viewer(self, processes=None):
        with self.lock:
            if self.config.get("mode") == "disabled":
                self.status = "Disabled; choose Manual or Automatic in Setup"
                return False
            if self._tracked_process_running():
                self._running = True
                return True
            if processes is None:
                try:
                    processes = self.process_reader()
                except Exception:
                    processes = None
            if processes is not None and find_viewer_processes(processes):
                self._running = True
                self.status = "Viewer already running"
                return True
            try:
                port_in_use = self.port_check()
            except (OSError, subprocess.SubprocessError) as exc:
                self._running = False
                self.status = f"Could not check the viewer port: {exc}"
                return False
            if port_in_use:
                self._running = False
                self.status = f"Port {os.environ.get('LIVECODE_PORT', '8081')} is in use by another program"
                return False
            python = resolve_python(self.config)
            if not python:
                self.status = "Python not found; open Setup"
                return False
            try:
                self.process = self.popen(
                    [python, str(VIEWER_PATH)],
                    cwd=str(BASE_DIR),
                    creationflags=NO_WINDOW,
                )
                try:
                    PID_PATH.write_text(str(self.process.pid), encoding="utf-8")
                except (OSError, AttributeError):
                    # The PID file is only a fallback; process tracking still works.
                    pass
                self._running = True
                self.status = "Viewer started"
                return True
            except (OSError, AttributeError, subprocess.SubprocessError) as exc:
                self.process = None
                self._running = False
                self.status = f"Could not start viewer: {exc}"
                return False

    def stop_viewer(self, processes=None):
        with self.lock:
            tracked = self.process
            tracked_pid = getattr(tracked, "pid", None)
            if tracked is not None and self._tracked_process_running():
                try:
                    tracked.terminate()
                    tracked.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired, AttributeError):
                    try:
                        tracked.kill()
                        tracked.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired, AttributeError):
                        pass
            self.process = None
            if processes is None:
                try:
                    processes = self.process_reader()
                except Exception:
                    processes = None
            if processes is not None:
                for process in find_viewer_processes(processes):
                    try:
                        pid = int(process.get("ProcessId"))
                    except (TypeError, ValueError):
                        continue
                    if pid == os.getpid() or pid == tracked_pid:
                        continue
                    try:
                        self.kill_pid(pid)
                    except (OSError, subprocess.SubprocessError):
                        pass
            try:
                PID_PATH.unlink(missing_ok=True)
            except OSError:
                pass
            self._running = False
            self.status = "Viewer stopped"
            return True

    def _watching_status(self, apps):
        if apps:
            names = ", ".join(APP_LABELS.get(app, app) for app in apps)
            self.status = f"Watching: {names}"
        else:
            self.status = "No supported app detected"

    def poll_once(self):
        """Read processes once and apply the selected mode without starting a GUI."""
        try:
            processes = self.process_reader()
        except Exception:
            processes = None
        if processes is None:
            with self.lock:
                self.status = "Process detection unavailable; no automatic changes"
            return self.snapshot()

        apps = detect_apps(processes, self.config.get("apps"))
        running = self.viewer_running(processes)
        with self.lock:
            self.apps = apps
            self._running = running
        mode = self.config.get("mode", "manual")
        if mode == "auto":
            if apps and not running:
                self.start_viewer(processes)
            elif not apps and running:
                self.stop_viewer(processes)
            else:
                with self.lock:
                    self._watching_status(apps)
        elif mode == "disabled":
            if running:
                self.stop_viewer(processes)
            with self.lock:
                self.status = "Disabled"
            self._running = False
        else:
            with self.lock:
                self.status = "Manual control"
        return self.snapshot()

    def run(self):
        self.stop_event.clear()
        while not self.stop_event.is_set():
            self.poll_once()
            self.stop_event.wait(POLL_SECONDS)

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)


class LauncherApp:
    def __init__(self, root, supervisor):
        self.root = root
        self.supervisor = supervisor
        self.closed = False
        self.refresh_job = None
        self.root.title("LiveCode Launcher")
        self.root.geometry("600x410")
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.status = tk.StringVar()
        self.mode = tk.StringVar()
        self.apps = tk.StringVar()
        self.running = tk.StringVar()

        tk.Label(
            root, text="LiveCode", bg=BG, fg=ACCENT,
            font=("Segoe UI Semibold", 18),
        ).pack(anchor="w", padx=22, pady=(20, 4))
        tk.Label(
            root, textvariable=self.status, bg=BG, fg=FG,
            font=("Segoe UI", 11), wraplength=550, justify="left",
        ).pack(anchor="w", padx=22, pady=(0, 16))
        tk.Label(
            root, textvariable=self.mode, bg=BG, fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=22)
        tk.Label(
            root, textvariable=self.apps, bg=BG, fg=MUTED,
            font=("Segoe UI", 10), wraplength=550, justify="left",
        ).pack(anchor="w", padx=22, pady=(6, 4))
        tk.Label(
            root, textvariable=self.running, bg=BG, fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=22, pady=(0, 18))

        buttons = tk.Frame(root, bg=BG)
        buttons.pack(fill="x", padx=22)
        self.start_button = tk.Button(buttons, text="Start viewer", command=self.start)
        self.start_button.pack(side="left", padx=(0, 8))
        self.start_button.configure(
            bg=ACCENT, fg="#111111", activebackground="#fb923c", activeforeground="#111111"
        )
        self.stop_button = tk.Button(buttons, text="Stop viewer", command=self.stop)
        self.stop_button.pack(side="left", padx=(0, 8))
        tk.Button(buttons, text="Setup...", command=self.setup).pack(side="left")
        tk.Label(
            root,
            text="Automatic mode watches supported app processes. Manual mode is always available.",
            bg=BG, fg="#6b7280", font=("Segoe UI", 9),
            wraplength=550, justify="left",
        ).pack(anchor="w", padx=22, pady=18)
        self.refresh()

    def update_labels(self):
        snapshot = self.supervisor.snapshot()
        mode = snapshot["mode"]
        self.status.set(snapshot["status"])
        self.mode.set(f"Mode: {mode.title()}")
        names = ", ".join(APP_LABELS.get(app, app) for app in snapshot["apps"])
        self.apps.set("Detected apps: " + (names or "none right now"))
        self.running.set("Viewer: " + ("running" if snapshot["running"] else "stopped"))
        self.start_button.configure(
            state="disabled" if mode == "disabled" or snapshot["running"] else "normal"
        )
        self.stop_button.configure(state="disabled" if not snapshot["running"] else "normal")

    def start(self):
        self.supervisor.start_viewer()
        self.update_labels()

    def stop(self):
        self.supervisor.stop_viewer()
        self.update_labels()

    def setup(self):
        updated = show_setup(self.root, self.supervisor.config)
        if updated is not None:
            with self.supervisor.lock:
                self.supervisor.config = updated
            if updated.get("mode") == "disabled":
                self.supervisor.stop_viewer()
            self.update_labels()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.refresh_job is not None:
            try:
                self.root.after_cancel(self.refresh_job)
            except tk.TclError:
                pass
        # Stop polling before changing the viewer so a queued poll cannot
        # restart it while the window is closing.
        self.supervisor.close()
        try:
            processes = self.supervisor.process_reader()
        except Exception:
            processes = None
        other_supervisor = bool(processes and find_hidden_supervisor_processes(processes))
        if (
            self.supervisor.config.get("mode") in {"auto", "disabled"}
            and processes is not None
            and not other_supervisor
        ):
            self.supervisor.stop_viewer(processes)
        self.root.destroy()

    def refresh(self):
        if self.closed:
            return
        self.update_labels()
        self.refresh_job = self.root.after(250, self.refresh)


class SetupDialog:
    def __init__(self, parent, config):
        self.parent = parent
        self.config = config
        self.result = None
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("LiveCode setup")
        self.dialog.geometry("560x570")
        self.dialog.configure(bg=SURFACE)
        self.dialog.transient(parent)
        self.dialog.grab_set()

        self.mode = tk.StringVar(value=config.get("mode", "manual"))
        self.python = tk.StringVar(value=config.get("python", ""))
        self.startup = tk.BooleanVar(value=config.get("startup", False))
        self.start_menu = tk.BooleanVar(value=config.get("start_menu", True))
        self.app_vars = {
            app: tk.BooleanVar(value=app in config.get("apps", []))
            for app in APP_ORDER
        }

        tk.Label(
            self.dialog, text="LiveCode setup", bg=SURFACE, fg=FG,
            font=("Segoe UI Semibold", 14),
        ).pack(anchor="w", padx=20, pady=(18, 12))
        tk.Label(
            self.dialog, text="When should LiveCode run?", bg=SURFACE, fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=20)
        mode_frame = tk.Frame(self.dialog, bg=SURFACE)
        mode_frame.pack(fill="x", padx=20, pady=(6, 12))
        for value, label in (
            ("auto", "Automatic"),
            ("manual", "Manual"),
            ("disabled", "Disabled"),
        ):
            tk.Radiobutton(
                mode_frame,
                text=label, variable=self.mode, value=value,
                bg=SURFACE, fg=FG, selectcolor=SURFACE_RAISED,
                activebackground=SURFACE, activeforeground=FG, anchor="w",
            ).pack(fill="x")

        tk.Label(
            self.dialog, text="Applications to watch (Automatic mode)",
            bg=SURFACE, fg=MUTED, font=("Segoe UI", 10),
        ).pack(anchor="w", padx=20)
        app_frame = tk.Frame(self.dialog, bg=SURFACE)
        app_frame.pack(fill="x", padx=20, pady=(6, 12))
        for app in APP_ORDER:
            tk.Checkbutton(
                app_frame, text=APP_LABELS[app], variable=self.app_vars[app],
                bg=SURFACE, fg=FG, selectcolor=SURFACE_RAISED,
                activebackground=SURFACE, activeforeground=FG, anchor="w",
            ).pack(fill="x")

        tk.Label(
            self.dialog, text="Python executable (optional; auto-detected)",
            bg=SURFACE, fg=MUTED, font=("Segoe UI", 10),
        ).pack(anchor="w", padx=20, pady=(4, 4))
        python_frame = tk.Frame(self.dialog, bg=SURFACE)
        python_frame.pack(fill="x", padx=20)
        tk.Entry(
            python_frame, textvariable=self.python, bg=SURFACE_RAISED, fg=FG,
            insertbackground=FG, highlightthickness=1, highlightbackground=BORDER,
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            python_frame, text="Browse...",
            command=lambda: self.python.set(filedialog.askopenfilename(
                parent=self.dialog,
                filetypes=[("Python executable", "python*.exe"), ("All files", "*.*")],
            )),
        ).pack(side="left", padx=(8, 0))
        tk.Checkbutton(
            self.dialog, text="Open LiveCode when Windows starts",
            variable=self.startup, bg=SURFACE, fg=FG, selectcolor=SURFACE_RAISED,
            activebackground=SURFACE, activeforeground=FG, anchor="w",
        ).pack(fill="x", padx=20, pady=(14, 4))
        tk.Checkbutton(
            self.dialog, text="Create a Start Menu app shortcut",
            variable=self.start_menu, bg=SURFACE, fg=FG, selectcolor=SURFACE_RAISED,
            activebackground=SURFACE, activeforeground=FG, anchor="w",
        ).pack(fill="x", padx=20)

        buttons = tk.Frame(self.dialog, bg=SURFACE)
        buttons.pack(fill="x", padx=20, pady=18)
        tk.Button(buttons, text="Cancel", command=self.cancel).pack(side="right", padx=(8, 0))
        tk.Button(
            buttons, text="Save setup", command=self.save,
            bg=ACCENT, fg="#111111", activebackground="#fb923c", activeforeground="#111111",
        ).pack(side="right")
        self.dialog.protocol("WM_DELETE_WINDOW", self.cancel)

    def cancel(self):
        self.dialog.destroy()

    def save(self):
        selected = [app for app, variable in self.app_vars.items() if variable.get()]
        selected_mode = self.mode.get()
        if selected_mode == "auto" and not selected:
            messagebox.showerror(
                "LiveCode setup", "Select at least one application for Automatic mode.",
                parent=self.dialog,
            )
            return
        selected_python = self.python.get().strip()
        if selected_python and not Path(selected_python).is_file():
            messagebox.showerror(
                "LiveCode setup", "That Python executable does not exist.", parent=self.dialog
            )
            return
        updated = dict(self.config)
        updated.update({
            "mode": selected_mode,
            "apps": selected,
            "python": selected_python,
            "startup": self.startup.get(),
            "start_menu": self.start_menu.get(),
        })
        python_path = resolve_python(updated)
        if not python_path:
            messagebox.showerror(
                "LiveCode setup", "Python could not be found. Choose its executable above.",
                parent=self.dialog,
            )
            return
        try:
            save_config(updated)
        except OSError as exc:
            messagebox.showerror(
                "LiveCode setup", f"Could not save settings: {exc}", parent=self.dialog
            )
            return
        try:
            set_start_menu_enabled(updated["start_menu"], python_path)
            set_startup_enabled(updated["startup"], python_path)
        except OSError as exc:
            messagebox.showwarning(
                "LiveCode setup",
                f"Settings saved, but a shortcut could not be updated: {exc}",
                parent=self.dialog,
            )
        self.result = updated
        self.dialog.destroy()


def show_setup(parent, config):
    dialog = SetupDialog(parent, config)
    parent.wait_window(dialog.dialog)
    return dialog.result


def _console(message):
    if sys.stdout is not None:
        print(message)


def main(argv=None):
    parser = argparse.ArgumentParser(description="LiveCode launcher and process supervisor")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--hidden", action="store_true", help="run without a window")
    mode_group.add_argument("--gui", action="store_true", help="open the launcher window")
    parser.add_argument("--setup", action="store_true", help="open setup only")
    parser.add_argument("--start", action="store_true", help="start the viewer manually")
    parser.add_argument("--stop", action="store_true", help="stop the viewer manually")
    args = parser.parse_args(argv)

    config = load_config()
    if args.start or args.stop:
        supervisor = Supervisor(config)
        if args.start:
            return 0 if supervisor.start_viewer() else 1
        return 0 if supervisor.stop_viewer() else 1

    if args.hidden:
        supervisor = Supervisor(config)
        try:
            supervisor.run()
        except KeyboardInterrupt:
            supervisor.close()
        return 0

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        _console(f"LiveCode could not open a window: {exc}")
        return 1
    root.withdraw()
    if args.setup:
        show_setup(root, config)
        root.destroy()
        return 0

    if not CONFIG_PATH.exists():
        updated = show_setup(root, config)
        if updated is not None:
            config = updated
    root.deiconify()
    supervisor = Supervisor(config)
    LauncherApp(root, supervisor)
    supervisor.start()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
