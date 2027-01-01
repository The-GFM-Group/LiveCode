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

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
import difflib
import json
import math
import os
import queue
import re
import tempfile
import threading
import tkinter as tk

import relay
import reload

BASE_DIR = Path(__file__).resolve().parent
LOGO_PNG = BASE_DIR / "melior_logo.png"
LOGO_ICO = BASE_DIR / "melior_logo.ico"

BG = "#0b0d12"
SURFACE = "#15171d"
SURFACE_RAISED = "#1b1e26"
EMPTY_BG = "#11141b"
BORDER = "#2b2f3a"
FG = "#e5e7eb"
MUTED = "#9ca3af"
GUTTER_FG = "#6b7280"
ACCENT = "#f97316"
ACCENT_BG = "#3b2414"
RED = "#fca5a5"
RED_BG = "#3b1d24"
GREEN = "#86efac"
GREEN_BG = "#173b2a"
STRING = "#a7f3d0"
COMMENT = "#6b7280"
NUMBER = "#fdba74"
KEYWORD = "#fbbf24"
FUNCTION = "#93c5fd"
FONT = ("Consolas", 11)
UI_FONT = ("Segoe UI", 10)
UI_BOLD = ("Segoe UI Semibold", 10)
TITLE_FONT = ("Segoe UI Semibold", 12)
WINDOW_BUTTON_FONT = ("Segoe UI", 10)
HOVER = "#2b2f3a"
CLOSE_HOVER = "#c42b1c"

# LiveCode opens one window per project a coding agent edits; extra windows
# step up and left from the corner.  Requests whose project is not yet known
# share the first window of the process that sent them.
CASCADE_STEP = 46
UNKNOWN_SOURCE = "unknown"

# Relay events that change the shared token records, and so every window's total.
TOKEN_EVENTS = {"tokens", "token_estimate"}

# Win32 values used by the small Windows 11 window wrapper below.
APP_ID = "MeliorIndustries.LiveCode"
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
SW_MINIMIZE = 6
SW_RESTORE = 9
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
HWND_NOTOPMOST = -2


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


KEYWORDS = {
    "and", "as", "assert", "async", "await", "break", "case", "catch",
    "class", "const", "continue", "def", "del", "elif", "else", "except",
    "False", "false", "for", "from", "function", "if", "import", "in",
    "is", "lambda", "None", "null", "or", "pass", "raise", "return",
    "True", "true", "try", "while", "with", "yield", "public", "private",
    "protected", "static", "void", "int", "float", "string", "boolean",
}


@dataclass
class DiffRow:
    old_text: str = ""
    new_text: str = ""
    old_number: int | None = None
    new_number: int | None = None
    kind: str = "same"


def _line_start(value):
    """Return a safe one-based starting line for a diff snippet."""
    if (not isinstance(value, int) or isinstance(value, bool)
            or value < 1):
        return 1
    return value


def build_rows(old_text, new_text, old_start=1, new_start=1):
    """Align snippets and number them from their source file positions.

    Edit tools normally provide only the old/new snippets, not their location in
    the file.  ``old_start`` and ``new_start`` supply that missing information;
    the defaults retain the snippet-relative numbering for callers without a
    source file.
    """
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    old_start = _line_start(old_start)
    new_start = _line_start(new_start)
    rows = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for operation, i1, i2, j1, j2 in matcher.get_opcodes():
        if operation == "equal":
            for offset in range(i2 - i1):
                rows.append(DiffRow(
                    old_lines[i1 + offset], new_lines[j1 + offset],
                    old_start + i1 + offset, new_start + j1 + offset, "same"))
            continue
        for offset in range(max(i2 - i1, j2 - j1)):
            old_index = i1 + offset if offset < i2 - i1 else None
            new_index = j1 + offset if offset < j2 - j1 else None
            old_line = old_lines[old_index] if old_index is not None else ""
            new_line = new_lines[new_index] if new_index is not None else ""
            if old_index is not None and new_index is not None:
                kind = "replace"
            elif old_index is not None:
                kind = "delete"
            else:
                kind = "insert"
            rows.append(DiffRow(
                old_line, new_line,
                old_start + old_index if old_index is not None else None,
                new_start + new_index if new_index is not None else None, kind))
    return rows


def read_source(path):
    """Read a source file without letting I/O problems stop the diff view."""
    if not path:
        return ""
    try:
        # Universal newlines make snippets with LF match files with CRLF too.
        with open(path, "r", encoding="utf-8", errors="replace", newline=None) as source:
            return source.read()
    except (OSError, UnicodeError, TypeError, ValueError):
        return ""


def _find_line_start(source, snippet):
    """Return the 1-based line where ``snippet`` starts, or None."""
    if not snippet:
        return None
    position = source.find(snippet)
    if position < 0:
        return None
    return source.count("\n", 0, position) + 1


def source_line_starts(source, old_text, new_text):
    """Find the source lines occupied by an edit; None when nothing matches.

    Before the tool runs, ``oldString`` locates the edit.  Afterwards the file
    contains ``newString`` instead, so that is the fallback.  Both sides of one
    replacement start on the same source line; subsequent line numbers are
    calculated by :func:`build_rows` from the snippet contents.
    """
    if not source:
        return None
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    old = old_text.replace("\r\n", "\n").replace("\r", "\n") if old_text else ""
    new = new_text.replace("\r\n", "\n").replace("\r", "\n") if new_text else ""
    old_start = _find_line_start(source, old)
    if old_start is not None:
        return old_start, old_start
    new_start = _find_line_start(source, new)
    if new_start is not None:
        return new_start, new_start
    return None


EDIT_CONTEXT = 3      # source lines shown around an edit
MIN_ANCHOR = 3        # keep tiny partial snippets from mis-locating


def build_region_rows(source, old_text, new_text, context=EDIT_CONTEXT,
                      streaming=True):
    """Align both panes on the real file region around an edit, live.

    While a call streams, the file on disk still holds ``old_text``; once
    the tool has run, it holds ``new_text`` instead.  The region therefore
    anchors on whichever side is found in the file, and the other side is
    drawn by replacing that span with its text - even a partial one.  Both
    panes show the same file with true line numbers from the first
    characters, whatever order the tool's arguments arrive in.  While
    streaming, an edit that has no new side yet is only located; once the
    call ends, an empty ``new_text`` is the finished deletion.
    """
    if not source or not (old_text or new_text):
        return None
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    old = (old_text or "").replace("\r\n", "\n").replace("\r", "\n")
    new = (new_text or "").replace("\r\n", "\n").replace("\r", "\n")
    old_position = source.find(old) if len(old) >= MIN_ANCHOR else -1
    new_position = source.find(new) if len(new) >= MIN_ANCHOR else -1
    if old_position >= 0:
        anchor, position = old, old_position
        replaced = new if (new_text or not streaming) else old
        swapped = False
    elif new_position >= 0:
        anchor, position, replaced, swapped = new, new_position, old, True
    else:
        return None
    first = source.count("\n", 0, position)   # 0-based line of the change
    last = first + anchor.count("\n")
    lines = source.splitlines(keepends=True)
    lo = max(0, first - context)
    hi = min(len(lines), last + 1 + context)
    head = "".join(lines[:lo])
    tail = "".join(lines[hi:])
    start, end = len(head), len(source) - len(tail)
    region = source[start:end]
    cut = position + len(anchor)
    if (replaced == "" and cut < len(source) and source[cut] == "\n"
            and (position == 0 or source[position - 1] == "\n")):
        cut += 1   # dropping whole lines takes their newline too
    applied = source[start:position] + replaced + source[cut:end]
    old_region, new_region = (applied, region) if swapped else (region, applied)
    return build_rows(old_region, new_region, lo + 1, lo + 1)


def diff_counts(rows):
    added = sum(
        row.new_number is not None and row.kind in {"insert", "replace"}
        for row in rows)
    removed = sum(
        row.old_number is not None and row.kind in {"delete", "replace"}
        for row in rows)
    return added, removed


def patch_to_texts(patch):
    """Turn a unified patch into old/new text for the diff panes."""
    old_lines = []
    new_lines = []
    saw_diff = False
    for line in patch.splitlines():
        if line.startswith(("--- ", "+++ ", "@@")) or line.startswith("\\"):
            continue
        if line.startswith("-"):
            old_lines.append(line[1:])
            saw_diff = True
        elif line.startswith("+"):
            new_lines.append(line[1:])
            saw_diff = True
        elif line.startswith(" "):
            old_lines.append(line[1:])
            new_lines.append(line[1:])
            saw_diff = True
        else:
            old_lines.append(line)
            new_lines.append(line)
    if not saw_diff:
        return "", patch
    return "\n".join(old_lines), "\n".join(new_lines)


_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def build_patch_rows(patch):
    """Build aligned rows while retaining each unified-diff hunk's offsets."""
    hunks = []
    current = None
    for line in patch.splitlines():
        header = _HUNK_HEADER.match(line)
        if header:
            if current is not None:
                hunks.append(current)
            current = [int(header.group(1)), int(header.group(2)), [], []]
            continue
        if line.startswith(("--- ", "+++ ", "diff ", "index ")):
            continue
        if current is None or line.startswith("\\"):
            continue
        if line.startswith("-"):
            current[2].append(line[1:])
        elif line.startswith("+"):
            current[3].append(line[1:])
        elif line.startswith(" "):
            current[2].append(line[1:])
            current[3].append(line[1:])
        elif not line:
            # Some producers emit an empty context line without its prefix.
            current[2].append("")
            current[3].append("")
    if current is not None:
        hunks.append(current)
    if not hunks:
        old_text, new_text = patch_to_texts(patch)
        return build_rows(old_text, new_text)
    rows = []
    for old_start, new_start, old_lines, new_lines in hunks:
        rows.extend(build_rows(
            "\n".join(old_lines), "\n".join(new_lines),
            old_start, new_start))
    return rows


def patch_path(patch):
    for line in patch.splitlines():
        if line.startswith("+++ "):
            value = line[4:].split("\t", 1)[0].strip()
            if value and value != "/dev/null":
                return value
    return ""


def file_name(path):
    if not path:
        return ""
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or path


PROJECT_MARKERS = (
    ".git", ".hg", ".svn", "package.json", "pyproject.toml", "setup.py",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "settings.gradle",
)


def normalize_path(path):
    """Return a stable absolute path without changing its display casing."""
    if not isinstance(path, str) or not path.strip():
        return ""
    value = path.strip()
    try:
        return os.path.normpath(os.path.abspath(os.path.expanduser(value)))
    except (OSError, ValueError):
        return os.path.normpath(value)


def is_scratch(path):
    """True for throwaway files the AI writes to the system Temp folder."""
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    full = os.path.normcase(os.path.realpath(normalize_path(path)))
    return bool(path) and full.startswith(temp + os.sep)


def path_state(path):
    """Classify a streaming path: "scratch", "known", or "pending".

    Tool arguments arrive in pieces, so a path can be half-typed or still
    missing while its content streams.  A prefix of the Temp folder stays
    "pending": nothing from a file whose home is not yet certain gets drawn.
    """
    if not path:
        return "pending"
    if is_scratch(path):
        return "scratch"
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    full = os.path.normcase(normalize_path(path))
    if (temp + os.sep).startswith(full):
        return "pending"
    return "known"


def project_root(path):
    """Find the nearest project marker, or use the file's parent directory.

    Tool calls usually provide absolute paths. Looking for a repository or
    project file avoids putting every file below the user's home directory in
    one bucket. The parent-directory fallback also works for newly created
    files whose project markers have not been saved yet.
    """
    normalized = normalize_path(path)
    if not normalized:
        return ""
    parent = os.path.dirname(normalized)
    if not parent or parent == normalized:
        return normalized
    current = parent
    while True:
        if any(os.path.exists(os.path.join(current, marker))
               for marker in PROJECT_MARKERS):
            return current
        next_parent = os.path.dirname(current)
        if next_parent == current:
            break
        current = next_parent
    parts = parent.split(os.sep)
    for index, part in enumerate(parts[:-1]):
        if part.lower() in ("projects", "desktop", "documents"):
            if parts[index + 1].lower() != "projects":
                return os.sep.join(parts[:index + 2])
    return parent


def project_name(root):
    """Return the folder name used in the header for a project root."""
    if not root:
        return "LiveCode"
    normalized = root.replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1] or normalized or "LiveCode"


def token_store_path():
    """Keep token history in per-user application data, not in a project."""
    override = os.environ.get("LIVECODE_TOKEN_STORE")
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "Melior Industries" / "LiveCode" / "tokens.json"


def read_token_store(path):
    """Load the shared settings file, treating damage as an empty store."""
    if path is None:
        return {}
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def load_token_requests(value):
    """Load valid request records, ignoring a damaged settings file."""
    requests = {}
    if not isinstance(value, dict):
        return requests
    for request_id, record in value.items():
        if (not isinstance(request_id, str) or not request_id
                or not isinstance(record, dict)):
            continue
        total = record.get("total")
        if (not isinstance(total, int) or isinstance(total, bool)
                or total < 0):
            continue
        project = record.get("project", "")
        if not isinstance(project, str):
            project = ""
        requests[request_id] = {
            "project": project,
            "total": total,
            "exact": record.get("exact") is True,
        }
    return requests


def write_token_store(path, requests, last_project, last_file, last_path):
    """Save request records plus the last shown project and file."""
    if path is None:
        return
    payload = {
        "version": 1,
        "requests": requests,
        "last_project": last_project,
        "last_file": last_file,
        "last_path": last_path,
    }
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False),
            encoding="utf-8")
        temporary.replace(path)
    except (OSError, TypeError, ValueError):
        # A read-only profile must not prevent the relay or diff window from
        # working; the in-memory totals remain available for this session.
        pass


def language_for_path(path):
    extension = os.path.splitext(path)[1].lower().lstrip(".")
    return {
        "py": "python", "js": "javascript", "ts": "typescript",
        "css": "css", "html": "html", "json": "json", "java": "java",
        "c": "c", "cpp": "cpp", "md": "markdown",
    }.get(extension, "text")


def rounded_rectangle(canvas, x1, y1, x2, y2, radius, **options):
    """Draw a rounded rectangle without requiring a third-party GUI toolkit."""
    radius = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = []
    corners = (
        (x2 - radius, y1 + radius, -90),
        (x2 - radius, y2 - radius, 0),
        (x1 + radius, y2 - radius, 90),
        (x1 + radius, y1 + radius, 180),
    )
    for cx, cy, start in corners:
        for step in range(9):
            angle = (start + step * 90 / 8) * 3.141592653589793 / 180
            points.extend((cx + radius * math.cos(angle),
                           cy + radius * math.sin(angle)))
    return canvas.create_polygon(points, **options)


class DiffPane:
    def __init__(self, parent, side, on_scroll=None):
        self.side = side
        self.on_scroll = on_scroll
        self.frame = tk.Frame(parent, bg=BG)
        self.frame.rowconfigure(0, minsize=34)
        self.frame.rowconfigure(1, weight=1)
        self.frame.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(
            self.frame, bg=BG, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.canvas.bind("<Configure>", self._draw_background)
        self.content = tk.Frame(self.frame, bg=SURFACE_RAISED)
        self.content.grid(
            row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.content.rowconfigure(0, weight=1)
        self.content.columnconfigure(1, weight=1)
        self.gutter = tk.Text(
            self.content, width=7, bg=SURFACE_RAISED, fg=GUTTER_FG,
            font=FONT, wrap="none", state="disabled", takefocus=0,
            highlightthickness=0, bd=0, padx=8, pady=8)
        self.gutter.grid(row=0, column=0, sticky="nsew")
        self.code = tk.Text(
            self.content, bg=SURFACE_RAISED, fg=FG, font=FONT, wrap="none",
            state="disabled", takefocus=0, highlightthickness=0, bd=0,
            padx=6, pady=8, insertbackground=FG,
            selectbackground=ACCENT_BG, selectforeground=FG)
        self.code.grid(row=0, column=1, sticky="nsew")
        for widget in (self.code, self.gutter):
            widget.bind("<MouseWheel>", self._mousewheel)
            widget.bind("<Button-4>", self._mousewheel)
            widget.bind("<Button-5>", self._mousewheel)
        self._configure_tags()

    def _draw_background(self, event):
        if event.width < 2 or event.height < 2:
            return
        self.canvas.delete("rounded_background")
        rounded_rectangle(
            self.canvas, 1, 1, event.width - 1, event.height - 1, 14,
            tags=("rounded_background",), fill=SURFACE_RAISED,
            outline=BORDER, width=1)
        self.canvas.create_text(
            14, 17, anchor="w", text="Original" if self.side == "old" else "Modified",
            fill=MUTED, font=UI_BOLD, tags=("rounded_background",))

    def _mousewheel(self, event):
        if self.on_scroll is not None:
            self.on_scroll(self, event)
        return "break"

    def _configure_tags(self):
        for widget in (self.code, self.gutter):
            widget.tag_configure("old_row", background=RED_BG, foreground=RED)
            widget.tag_configure("new_row", background=GREEN_BG, foreground=GREEN)
            widget.tag_configure("same_row", background=SURFACE_RAISED)
            widget.tag_configure("empty_row", background=EMPTY_BG,
                                 foreground=GUTTER_FG)
        self.gutter.tag_configure("same_row", foreground=GUTTER_FG)
        self.code.tag_configure("syntax_string", foreground=STRING)
        self.code.tag_configure("syntax_comment", foreground=COMMENT)
        self.code.tag_configure("syntax_number", foreground=NUMBER)
        self.code.tag_configure("syntax_keyword", foreground=KEYWORD)
        self.code.tag_configure("syntax_function", foreground=FUNCTION)
        for tag in ("syntax_string", "syntax_comment", "syntax_number",
                    "syntax_keyword", "syntax_function"):
            self.code.tag_raise(tag)

    def render(self, rows, language):
        code_lines = []
        gutter_lines = []
        row_tags = []
        for row in rows:
            if self.side == "old":
                present = row.old_number is not None
                text = row.old_text if present else ""
                number = row.old_number if present else None
                if not present:
                    tag, marker = "empty_row", ""
                elif row.kind in {"delete", "replace"}:
                    tag, marker = "old_row", "-"
                else:
                    tag, marker = "same_row", " "
            else:
                present = row.new_number is not None
                text = row.new_text if present else ""
                number = row.new_number if present else None
                if not present:
                    tag, marker = "empty_row", ""
                elif row.kind in {"insert", "replace"}:
                    tag, marker = "new_row", "+"
                else:
                    tag, marker = "same_row", " "
            code_lines.append(text)
            number_text = str(number) if number is not None else ""
            gutter_lines.append(f"{number_text:>4} {marker}" if present else "")
            row_tags.append(tag)

        self.code.configure(state="normal")
        self.gutter.configure(state="normal")
        self.code.delete("1.0", "end")
        self.gutter.delete("1.0", "end")
        if code_lines:
            self.code.insert("1.0", "\n".join(code_lines))
            self.gutter.insert("1.0", "\n".join(gutter_lines))
        for index, (text, tag) in enumerate(zip(code_lines, row_tags), 1):
            start = f"{index}.0"
            end = f"{index}.end + 1c"
            self.code.tag_add(tag, start, end)
            self.gutter.tag_add(tag, start, end)
            if text:
                self._highlight(index, text, language)
        self.code.configure(state="disabled")
        self.gutter.configure(state="disabled")

    def _highlight(self, line_number, text, language):
        i = 0
        while i < len(text):
            char = text[i]
            if char in {"'", '"'}:
                start = i
                quote = char
                if text.startswith(quote * 3, i):
                    end = text.find(quote * 3, i + 3)
                    i = len(text) if end < 0 else end + 3
                else:
                    i += 1
                    while i < len(text):
                        if text[i] == "\\":
                            i += 2
                        elif text[i] == quote:
                            i += 1
                            break
                        else:
                            i += 1
                self.code.tag_add(
                    "syntax_string", f"{line_number}.{start}",
                    f"{line_number}.{min(i, len(text))}")
                continue
            is_comment = (
                language == "python" and char == "#"
            ) or (
                language in {"javascript", "typescript", "css", "java", "c", "cpp"}
                and text.startswith("//", i)
            )
            if is_comment:
                self.code.tag_add(
                    "syntax_comment", f"{line_number}.{i}",
                    f"{line_number}.{len(text)}")
                break
            if char.isdigit():
                start = i
                i += 1
                while i < len(text) and (text[i].isalnum() or text[i] in "._"):
                    i += 1
                self.code.tag_add(
                    "syntax_number", f"{line_number}.{start}",
                    f"{line_number}.{i}")
                continue
            if char.isalpha() or char == "_":
                start = i
                i += 1
                while i < len(text) and (text[i].isalnum() or text[i] == "_"):
                    i += 1
                word = text[start:i]
                tag = None
                if word in KEYWORDS:
                    tag = "syntax_keyword"
                else:
                    j = i
                    while j < len(text) and text[j] in " \t":
                        j += 1
                    if j < len(text) and text[j] == "(":
                        tag = "syntax_function"
                if tag:
                    self.code.tag_add(
                        tag, f"{line_number}.{start}", f"{line_number}.{i}")
                continue
            i += 1


class LiveCodeViewer:
    """One diff window, following one project's edits by a single agent."""

    def __init__(self, root, server, token_store=None, host=None, source="",
                 cascade=0):
        self.root = root
        self.server = server
        self.queue = server.event_queue
        self.host = host
        self.source = source or ""
        self.project = ""
        self.source_label = ""
        self.cascade = cascade
        # The startup window has no process yet; the first agent claims it.
        self.claimed = host is None
        self.states = {}
        self.current = None
        self.session_request = None
        self.session_project = ""
        self.prompt_active = False
        self.closed = False
        self._syncing_scroll = False
        if host is None:
            self.token_store = (Path(token_store) if token_store is not None
                                else token_store_path())
            stored = read_token_store(self.token_store)
            self.token_requests = load_token_requests(
                stored.get("requests"))
            self.request_projects = {
                request_id: record["project"]
                for request_id, record in self.token_requests.items()
                if record.get("project")
            }
        else:
            # Windows share one store: token totals belong to a project, not a
            # window, so two agents in one repo add up to the same figure.
            self.token_store = host.token_store
            stored = host.stored
            self.token_requests = host.requests
            self.request_projects = host.request_projects
        self.last_project = stored.get("last_project", "")
        self.last_file = stored.get("last_file", "")
        if not isinstance(self.last_project, str):
            self.last_project = ""
        if not isinstance(self.last_file, str):
            self.last_file = ""
        self.last_path = stored.get("last_path", "")
        if (not isinstance(self.last_path, str) or not self.last_path
                or is_scratch(self.last_path)):
            self.last_path = self.last_project = self.last_file = ""
        if host is not None and source:
            # A window opened for a second agent starts empty: the file another
            # process was editing is not this window's history.
            self.last_path = self.last_project = self.last_file = ""
        self.current_path = self.last_path
        self.current_project = self.last_project
        self.current_file = self.last_file
        self.file_text = tk.StringVar(value=self._header_text())
        self.title_text = tk.StringVar(value="LiveCode")
        self.added_text = tk.StringVar(value="+0")
        self.removed_text = tk.StringVar(value="-0")
        self.tool_text = tk.StringVar(value="IDLE")
        self.status_text = tk.StringVar(value="READY")
        self.token_text = tk.StringVar(value="Tokens: —")
        self.status_dots = []
        self.status_labels = []
        self.empty_labels = []
        self.empty_bodies = []
        self.maximized = False
        self.restore_geometry = None
        self.drag_offset = None
        self._region_job = None
        self._region_size = None
        self._poll_job = None
        root.withdraw()
        try:
            self.logo_photo = tk.PhotoImage(file=str(LOGO_PNG))
            self.logo_image = self.logo_photo.subsample(8, 8)
        except tk.TclError:
            self.logo_photo = None
            self.logo_image = None
        self.window = self._make_window("LiveCode")
        self.windows = (self.window,)
        self.hwnds = []
        self._build_ui()
        self._reset()
        self.visible = False
        self._prepare()
        if host is None:
            # Standalone: this window reads the relay itself.  Under LiveCodeApp
            # the app polls once and routes each event to the right window.
            self._poll_job = self.root.after(50, self._poll)

    def _read_token_store(self):
        return read_token_store(self.token_store)

    @staticmethod
    def _load_token_requests(value):
        return load_token_requests(value)

    def _save_token_store(self):
        host = getattr(self, "host", None)
        if host is not None:
            # One writer, one file: the app keeps the shared records in memory.
            host.save(self.last_project, self.last_file, self.last_path)
            return
        write_token_store(self.token_store, self.token_requests,
                          self.last_project, self.last_file, self.last_path)

    def _header_text(self):
        """Project/folder/file, with "..." standing for any folders in between."""
        name = file_name(self.current_file)
        if not self.current_project:
            return name or "LiveCode"
        parts = [project_name(self.current_project)]
        if name:
            folder = os.path.dirname(self.current_path)
            if folder and os.path.normcase(folder) != os.path.normcase(self.current_project):
                if (os.path.normcase(os.path.dirname(folder))
                        != os.path.normcase(self.current_project)):
                    parts.append("...")
                parts.append(os.path.basename(folder))
            parts.append(name)
        return "/".join(parts)

    def _summary_for_project(self, project):
        if not project:
            return None
        key = os.path.normcase(project)
        records = [
            record for record in self.token_requests.values()
            if record.get("project")
            and os.path.normcase(record["project"]) == key
        ]
        if not records:
            return None
        return (
            sum(record["total"] for record in records),
            any(not record["exact"] for record in records),
        )

    def _make_window(self, title):
        window = tk.Toplevel(self.root, takefocus=0)
        window.withdraw()
        window.title(title)
        if self.logo_photo is not None:
            try:
                window.iconphoto(True, self.logo_photo)
            except tk.TclError:
                pass
        try:
            window.iconbitmap(str(LOGO_ICO))
        except (OSError, tk.TclError):
            pass
        window.configure(bg=BG)
        # The native frame is replaced by a Windows 11-style title bar below.
        window.overrideredirect(True)
        # Normal z-order lets the app the user clicks come to the front.
        window.attributes("-topmost", False)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Alt-F4>", lambda event: self.close())
        window.bind("<Configure>", self._window_configured)
        return window

    def _build_ui(self):
        self._build_title_bar(self.window)
        self._build_header(self.window)
        self.footer_label = tk.Label(
            self.window, bg=BG, fg=MUTED, font=UI_FONT, anchor="e",
            text="© 2027 Melior Industries", takefocus=0)
        self.footer_label.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        body = tk.Frame(self.window, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        panel = tk.Frame(body, bg=BG)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        panel.columnconfigure(1, weight=1)

        self.old_pane = DiffPane(panel, "old", self._scroll_from_pane)
        self.new_pane = DiffPane(panel, "new", self._scroll_from_pane)
        self.old_pane.frame.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.new_pane.frame.grid(row=0, column=1, sticky="nsew", padx=(4, 0))

        self.empty_label = tk.Label(
            panel, bg=SURFACE_RAISED, fg=MUTED, font=UI_FONT,
            text="Waiting for code...", takefocus=0, padx=12, pady=6)
        self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.empty_labels.append(self.empty_label)
        self.empty_bodies.append(body)

    def _build_title_bar(self, window):
        title_bar = tk.Frame(window, bg=SURFACE, height=38)
        title_bar.pack(fill="x")
        title_bar.pack_propagate(False)
        self.title_bar = title_bar
        left = tk.Frame(title_bar, bg=SURFACE)
        left.pack(side="left", fill="both", expand=True)
        if self.logo_image is not None:
            icon = tk.Label(
                left, bg=ACCENT_BG, image=self.logo_image, padx=8, pady=2)
        else:
            icon = tk.Label(
                left, bg=ACCENT_BG, fg=ACCENT, font=UI_BOLD,
                text="◇", padx=8, pady=3)
        icon.pack(side="left", padx=(10, 7), pady=2)
        title = tk.Label(
            left, bg=SURFACE, fg=FG, font=TITLE_FONT,
            textvariable=self.title_text, anchor="w")
        title.pack(side="left", fill="x")

        controls = tk.Frame(title_bar, bg=SURFACE, width=138, height=38)
        controls.pack(side="right", fill="y")
        controls.pack_propagate(False)
        self.minimize_button = self._window_button(
            controls, "–", self.minimize)
        self.maximize_button = self._window_button(
            controls, "□", self.toggle_maximize)
        self.close_button = self._window_button(
            controls, "✕", self.close, close=True)
        for widget in (title_bar, left, icon, title):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)
            widget.bind(
                "<Double-Button-1>", lambda event: self.toggle_maximize())

    def _window_button(self, parent, text, command, close=False):
        button = tk.Button(
            parent, text=text, command=command, takefocus=0,
            bg=SURFACE, fg=FG,
            activebackground=CLOSE_HOVER if close else HOVER,
            activeforeground="#ffffff" if close else FG,
            font=WINDOW_BUTTON_FONT, relief="flat", bd=0,
            highlightthickness=0, width=3, height=1, padx=0, pady=0)
        button.pack(side="left", fill="both", expand=True)

        def enter(event):
            button.configure(bg=CLOSE_HOVER if close else HOVER,
                             fg="#ffffff" if close else FG)

        def leave(event):
            button.configure(bg=SURFACE, fg=FG)

        button.bind("<Enter>", enter)
        button.bind("<Leave>", leave)
        return button

    def _build_header(self, window):
        header = tk.Frame(window, bg=SURFACE)
        header.pack(fill="x", padx=12, pady=(8, 10))
        right = tk.Frame(header, bg=SURFACE)
        right.pack(side="right", padx=(12, 0))
        status_dot = tk.Label(
            right, text="●", bg=SURFACE, fg=ACCENT, font=("Segoe UI", 9))
        status_dot.pack(side="left")
        self.status_dots.append(status_dot)
        status_label = tk.Label(
            right, bg=SURFACE, fg=MUTED, font=UI_FONT,
            textvariable=self.status_text, padx=8)
        status_label.pack(side="left")
        self.status_labels.append(status_label)
        tool_label = tk.Label(
            right, bg=ACCENT_BG, fg=ACCENT,
            font=("Segoe UI Semibold", 8), padx=8, pady=3,
            textvariable=self.tool_text)
        tool_label.pack(side="left", padx=(8, 0))

        file_box = tk.Frame(header, bg=SURFACE)
        file_box.pack(side="left", fill="x", expand=True)
        file_label = tk.Label(
            file_box, bg=SURFACE, fg=FG, font=UI_BOLD, anchor="w",
            textvariable=self.file_text)
        file_label.pack(side="left")
        added_label = tk.Label(
            file_box, bg=SURFACE, fg=GREEN, font=UI_BOLD,
            textvariable=self.added_text)
        added_label.pack(side="left", padx=(14, 0))
        removed_label = tk.Label(
            file_box, bg=SURFACE, fg=RED, font=UI_BOLD,
            textvariable=self.removed_text)
        removed_label.pack(side="left", padx=(8, 0))
        self.token_label = tk.Label(
            file_box, bg=SURFACE, fg=MUTED, font=UI_FONT,
            textvariable=self.token_text)
        self.token_label.pack(side="left", padx=(14, 0))
        tk.Frame(window, bg=BORDER, height=1).pack(fill="x")

    def _scroll_from_pane(self, pane, event):
        if event.num == 4:
            direction = -1
        elif event.num == 5:
            direction = 1
        elif getattr(event, "delta", 0):
            direction = -1 if event.delta > 0 else 1
        else:
            return "break"
        horizontal = bool(getattr(event, "state", 0) & 0x0001)
        self._syncing_scroll = True
        try:
            if horizontal:
                # Shift+wheel reaches long lines without adding scrollbars.
                for item in (self.old_pane, self.new_pane):
                    item.code.xview_scroll(direction * 3, "units")
            else:
                source = pane.gutter if event.widget is pane.gutter else pane.code
                source.yview_scroll(direction, "units")
                first, _ = source.yview()
                for item in (self.old_pane, self.new_pane):
                    item.code.yview_moveto(first)
                    item.gutter.yview_moveto(first)
        finally:
            self._syncing_scroll = False
        return "break"

    def _follow_end(self):
        self._syncing_scroll = True
        try:
            for pane in (self.old_pane, self.new_pane):
                pane.code.see("end")
                pane.gutter.see("end")
            first, _ = self.new_pane.code.yview()
            for pane in (self.old_pane, self.new_pane):
                pane.code.yview_moveto(first)
                pane.gutter.yview_moveto(first)
        finally:
            self._syncing_scroll = False

    def _follow_change(self, rows):
        """Keep the changed lines in view rather than the end of the text.

        The region view places the edit inside real file context, so the
        bottom of the pane is ordinary trailing code; follow the last
        changed row instead, which tracks typing without hiding context.
        """
        line = 1
        for index, row in enumerate(rows):
            if row.kind != "same":
                line = index + 1
        self._syncing_scroll = True
        try:
            for pane in (self.old_pane, self.new_pane):
                pane.code.see(f"{line}.0")
                pane.gutter.see(f"{line}.0")
            first, _ = self.new_pane.code.yview()
            for pane in (self.old_pane, self.new_pane):
                pane.code.yview_moveto(first)
                pane.gutter.yview_moveto(first)
        finally:
            self._syncing_scroll = False

    def _source_prefix(self):
        """Name the agent process once the screen holds more than one window."""
        host = getattr(self, "host", None)
        label = getattr(self, "source_label", "")
        if host is None or len(host.windows) < 2 or not label:
            return ""
        return f"{os.path.splitext(label)[0]} \u00b7 "

    def _update_header(self):
        self.file_text.set(self._source_prefix() + self._header_text())
        self.title_text.set("LiveCode")
        self.window.title("LiveCode")

    def _associate_project(self, request_id, project):
        """Assign a request to the project of its most recent file path."""
        if not request_id or not project:
            return
        previous = self.request_projects.get(request_id, "")
        changed = (
            not previous
            or os.path.normcase(previous) != os.path.normcase(project)
        )
        self.request_projects[request_id] = project
        record = self.token_requests.get(request_id)
        if record is not None and (changed or not record.get("project")):
            record["project"] = project
            self._save_token_store()
        if request_id == getattr(self, "session_request", None):
            self.session_project = project
            self.current_project = project
            self._update_token_label()

    def _set_file(self, path):
        """Show the actual project folder and filename, retaining empty updates."""
        if not path:
            self._update_header()
            return
        name = file_name(path)
        if not name:
            self._update_header()
            return
        root = project_root(path)
        full = normalize_path(path)
        changed = (
            full != getattr(self, "current_path", "") or
            name != self.current_file
            or os.path.normcase(root) != os.path.normcase(self.current_project)
        )
        self.current_file = name
        self.current_path = self.last_path = full
        self.current_project = root
        self.last_file = name
        self.last_project = root
        request_id = getattr(self, "session_request", None)
        if request_id:
            self._associate_project(request_id, root)
        self._update_header()
        self._update_token_label()
        if changed:
            self._save_token_store()

    def _set_status(self, text, color=MUTED, dot=ACCENT):
        self.status_text.set(text)
        for status_label in self.status_labels:
            status_label.configure(fg=color)
        for status_dot in self.status_dots:
            status_dot.configure(fg=dot)

    def _update_token_label(self):
        # While a new request has no path yet, do not put its usage in the last
        # project's bucket. The last project is shown again after it reopens.
        project = (
            self.session_project
            if getattr(self, "session_request", None) is not None
            else self.current_project
        )
        summary = self._summary_for_project(project)
        if summary is None:
            self.token_text.set("Tokens: —")
            return
        total, has_estimate = summary
        prefix = "~" if has_estimate else ""
        self.token_text.set(f"Tokens: {prefix}{total:,}")

    def _set_tokens(self, request_id, total):
        if (not isinstance(request_id, str) or not request_id
                or not isinstance(total, int) or isinstance(total, bool)
                or total < 0):
            return
        record = self.token_requests.get(request_id)
        project = self.request_projects.get(request_id, "")
        if not project and record is not None:
            project = record.get("project", "")
        if record is None or not record.get("exact"):
            self.token_requests[request_id] = {
                "project": project, "total": total, "exact": True,
            }
        else:
            # A repeated exact event may correct the total, but a late estimate
            # must never add to or replace exact usage.
            record["total"] = total
            if project:
                record["project"] = project
        self._save_token_store()
        self._update_token_label()

    def _set_token_estimate(self, request_id, total):
        if (not isinstance(request_id, str) or not request_id
                or not isinstance(total, int) or isinstance(total, bool)
                or total < 0):
            return
        record = self.token_requests.get(request_id)
        if record is not None and record.get("exact"):
            return
        project = self.request_projects.get(request_id, "")
        if not project and record is not None:
            project = record.get("project", "")
        self.token_requests[request_id] = {
            "project": project, "total": total, "exact": False,
        }
        self._save_token_store()
        self._update_token_label()

    def _reset(self):
        self.old_pane.render([], "text")
        self.new_pane.render([], "text")
        # Keep the last project/file visible until a new path arrives. Clearing
        # it here made the filename disappear between prompts and tool calls.
        self._update_header()
        self.added_text.set("+0")
        self.removed_text.set("-0")
        self.tool_text.set("IDLE")
        self._update_token_label()
        self._set_status("READY")
        for empty_label in self.empty_labels:
            empty_label.place(relx=0.5, rely=0.5, anchor="center")
            empty_label.lift()
        self._follow_end()

    def _configure_win32(self):
        """Set 64-bit-safe prototypes before using window handles."""
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_int
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        user32.SetWindowRgn.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowRgn.restype = ctypes.c_int
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

    def _style_window(self, hwnd):
        try:
            dark = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            corner = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
        except Exception:
            pass
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        extended = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd, GWL_STYLE,
            style | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
        # A tool window has no taskbar button.  Keep the window in the
        # taskbar. It activates normally when clicked; showing and raising it
        # never takes the coding app's focus (SWP_NOACTIVATE).
        extended = (
            (extended | WS_EX_APPWINDOW)
            & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        )
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, extended)
        self._set_window_region()

    def _set_window_region(self):
        if self.closed or not hasattr(self, "hwnd"):
            return
        try:
            width = self.window.winfo_width()
            height = self.window.winfo_height()
            if width < 2 or height < 2 or (width, height) == self._region_size:
                return
            self._region_size = (width, height)
            region = ctypes.windll.gdi32.CreateRoundRectRgn(
                0, 0, width, height, 16, 16)
            if region:
                # The system owns the region after a successful SetWindowRgn.
                ctypes.windll.user32.SetWindowRgn(self.hwnd, region, True)
        except (OSError, tk.TclError):
            pass

    def _window_configured(self, event):
        if event.widget is not self.window or self.closed:
            return
        if self._region_job is not None:
            try:
                self.root.after_cancel(self._region_job)
            except tk.TclError:
                pass
        self._region_job = self.root.after_idle(self._region_changed)

    def _region_changed(self):
        self._region_job = None
        self._set_window_region()

    def _work_area(self):
        """Return the current monitor's work area, excluding its taskbar."""
        user32 = ctypes.windll.user32
        monitor = user32.MonitorFromWindow(self.hwnd, 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            area = info.rcWork
        else:
            area = wintypes.RECT()
            user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        return area.left, area.top, area.right, area.bottom

    def _set_bounds(self, x, y, width, height):
        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        # HWND_NOTOPMOST also clears any topmost state left by Tk or Windows.
        # Do not use SWP_NOZORDER here: the insert-after value must take effect.
        flags = SWP_NOACTIVATE | SWP_FRAMECHANGED
        user32.SetWindowPos(
            self.hwnd, wintypes.HWND(HWND_NOTOPMOST),
            x, y, width, height, flags)
        if front and front != self.hwnd:
            user32.SetForegroundWindow(front)
        self.window.update_idletasks()
        self._set_window_region()

    def _prepare(self):
        self._configure_win32()
        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        window = self.window
        window.minsize(640, 400)
        window.geometry("1100x700+-32000+-32000")
        window.deiconify()
        window.update()
        hwnd = int(window.wm_frame(), 16)
        self.hwnds.append(hwnd)
        self.hwnd = hwnd
        self._style_window(hwnd)
        # The taskbar only notices the new style when the window is shown again.
        user32.ShowWindow(hwnd, 0)  # SW_HIDE
        user32.ShowWindow(hwnd, 8)  # SW_SHOWNA: show without taking focus
        self._show()
        if front:
            user32.SetForegroundWindow(front)

    def _show(self):
        if self.closed:
            return
        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        if user32.IsIconic(self.hwnd):
            # ShowWindow(SW_RESTORE) can activate a window; put focus straight
            # back on the app that was using the coding session.
            user32.ShowWindow(self.hwnd, SW_RESTORE)
            self.visible = True
            self.window.update_idletasks()
            self._set_window_region()
            if front and front != self.hwnd:
                user32.SetForegroundWindow(front)
            return
        if self.visible:
            return
        left, top, right, bottom = self._work_area()
        width = max(320, min(1100, right - left - 40))
        height = max(240, min(700, bottom - top - 40))
        # Extra windows step up and left from the corner so every process and
        # its title bar stay reachable.
        step = max(0, getattr(self, "cascade", 0)) * CASCADE_STEP
        x = max(left, right - width - 20 - step)
        y = max(top, bottom - height - 20 - step)
        # SWP_NOACTIVATE preserves the coding app's keyboard focus, while
        # HWND_NOTOPMOST lets another application take priority when clicked.
        self._set_bounds(x, y, width, height)
        self.visible = True

    def _raise(self):
        """Bring the window above other apps without taking keyboard focus."""
        user32 = ctypes.windll.user32
        # HWND_TOPMOST then HWND_NOTOPMOST: on top now, coverable afterwards.
        # NOSIZE | NOMOVE | NOACTIVATE | SHOWWINDOW
        for above in (-1, -2):
            user32.SetWindowPos(
                wintypes.HWND(self.hwnd), wintypes.HWND(above), 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0010 | 0x0040)

    def minimize(self):
        if self.closed or not hasattr(self, "hwnd"):
            return
        self.drag_offset = None
        ctypes.windll.user32.ShowWindow(self.hwnd, SW_MINIMIZE)

    def toggle_maximize(self):
        if self.closed or not hasattr(self, "hwnd"):
            return
        self.drag_offset = None
        if self.maximized:
            geometry = self.restore_geometry or "1100x700"
            self.maximized = False
            self.restore_geometry = None
            self.maximize_button.configure(text="□")
            self.window.geometry(geometry)
            self.window.update_idletasks()
            self._set_window_region()
            return
        self.window.update_idletasks()
        self.restore_geometry = (
            f"{self.window.winfo_width()}x{self.window.winfo_height()}"
            f"{self.window.winfo_x():+d}{self.window.winfo_y():+d}")
        left, top, right, bottom = self._work_area()
        self.maximized = True
        self.maximize_button.configure(text="❐")
        self._set_bounds(left, top, right - left, bottom - top)

    def _start_drag(self, event):
        if self.closed or self.maximized:
            return "break"
        self.drag_offset = (
            event.x_root - self.window.winfo_x(),
            event.y_root - self.window.winfo_y())
        return "break"

    def _drag(self, event):
        if self.drag_offset is None or self.maximized:
            return "break"
        x = event.x_root - self.drag_offset[0]
        y = event.y_root - self.drag_offset[1]
        self.window.geometry(f"{x:+d}{y:+d}")
        return "break"

    def _end_drag(self, event):
        self.drag_offset = None
        return "break"

    def close(self):
        if self.closed:
            return
        self._save_token_store()
        self.closed = True
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        host = getattr(self, "host", None)
        if host is not None:
            # Other agents keep their windows; the app quits with the last one.
            host.window_closed(self)
            return
        try:
            # A cancelled poll stops Tk calling back into a dead window.
            if getattr(self, "_poll_job", None) is not None:
                self.root.after_cancel(self._poll_job)
            self.root.destroy()
        except tk.TclError:
            pass

    def _start_session(self, request_id):
        if request_id == self.session_request:
            return
        self.session_request = request_id
        self.current = None
        self.states = {}
        # A request is not assigned to the previous project merely because its
        # first token event arrived before the first file path.
        self.session_project = self.request_projects.get(request_id, "")
        if self.session_project:
            if (os.path.normcase(self.session_project)
                    != os.path.normcase(self.last_project)):
                self.current_file = ""
            self.current_project = self.session_project
        self.prompt_active = True
        self._reset()
        self._set_status("PROMPT ACTIVE", ACCENT, ACCENT)
        self._show()

    def _start(self, key, tool):
        request_id = key.split(":", 1)[0]
        if request_id != self.session_request:
            self._start_session(request_id)
        new_call = key != self.current
        if new_call:
            self.current = key
            self.states[key] = {
                "tool": tool, "path": "", "old": "", "new": "",
                "signature": None, "source": "", "source_path": "",
                "streaming": True,
            }
        state = self.states[key]
        self.tool_text.set(tool.replace("_", " ").upper())
        if state["tool"] in {"write", "edit", "apply_patch"}:
            self._set_file(state["path"])
        self._update_token_label()
        self._set_status("STREAMING", ACCENT, ACCENT)
        self._show()
        if new_call:
            self._raise()

    @staticmethod
    def _merge_text(seen, value):
        if value.startswith(seen):
            return value
        if not value or seen.startswith(value):
            return seen
        return value

    def _update(self, key, file_path, old_text, new_text):
        if key != self.current:
            return
        state = self.states.get(key)
        if state is None or state.get("scratch"):
            return
        if file_path and file_path != state["path"]:
            state["path"] = file_path
            state["source"] = ""
            state["source_path"] = ""
        if not (old_text or new_text):
            return
        if state["tool"] == "apply_patch" and not state["path"]:
            state["path"] = patch_path(new_text)
        # The path decides everything: a throwaway Temp file is never shown,
        # and no content renders until its file is known, so a snippet from a
        # scratch file or an unknown one never fakes line numbers.
        state_kind = path_state(state["path"])
        if state_kind == "pending":
            return
        if state_kind == "scratch":
            state["scratch"] = True
            return
        state["old"] = self._merge_text(state["old"], old_text or "")
        state["new"] = self._merge_text(state["new"], new_text or "")
        signature = (state["path"], state["old"], state["new"], state["tool"])
        if signature != state.get("signature"):
            state["signature"] = signature
            if state["tool"] in {"write", "edit", "apply_patch"}:
                self._set_file(state["path"])
            self._render_current()
        self._set_status("STREAMING", ACCENT, ACCENT)

    def _source_starts(self, state, old_text, new_text):
        """Locate an edit in the file it changes, numbering from line 1.

        The snapshot is cached for the lifetime of one tool call.  When the
        cached text no longer contains the snippet - the file moved on since it
        was read - the file is re-read once and the cache is refreshed.
        """
        path = state["path"]
        source = ""
        if state.get("source_path") == path:
            source = state.get("source", "")
        else:
            state["source_path"] = path
            source = read_source(path)
            state["source"] = source
        starts = source_line_starts(source, old_text, new_text)
        if starts is None and not state.get("streaming", False):
            source = read_source(path)
            state["source"] = source
            starts = source_line_starts(source, old_text, new_text)
        return starts or (1, 1)

    def _render_current(self):
        state = self.states.get(self.current)
        if state is None or state.get("scratch"):
            return
        path = state["path"]
        old_text = state["old"]
        new_text = state["new"]
        if state["tool"] == "apply_patch":
            path = path or patch_path(new_text)
            state["path"] = path
            rows = build_patch_rows(new_text)
        else:
            old_start = new_start = 1
            if state["tool"] == "edit":
                old_start, new_start = self._source_starts(
                    state, old_text, new_text)
                rows = build_region_rows(
                    state["source"], old_text, new_text,
                    streaming=state.get("streaming", False),
                )
                if rows is None:
                    # Until the change is located in the file, show nothing
                    # rather than a snippet whose line numbers would lie.
                    rows = ([] if state.get("streaming", False)
                            else build_rows(old_text, new_text,
                                            old_start, new_start))
            else:
                rows = build_rows(old_text, new_text, old_start, new_start)
        language = language_for_path(path)
        self._syncing_scroll = True
        try:
            self.old_pane.render(rows, language)
            self.new_pane.render(rows, language)
        finally:
            self._syncing_scroll = False
        added, removed = diff_counts(rows)
        self.added_text.set(f"+{added}")
        self.removed_text.set(f"-{removed}")
        if state["tool"] in {"write", "edit", "apply_patch"}:
            self._set_file(path)
        for empty_label in self.empty_labels:
            if rows:
                empty_label.place_forget()
            else:
                empty_label.place(relx=0.5, rely=0.5, anchor="center")
                empty_label.lift()
        self._follow_change(rows)

    def _end(self, key):
        state = self.states.get(key)
        if state is not None:
            # The tool has run: the file on disk is now the current truth.
            state["streaming"] = False
        if key != self.current:
            return
        if (state is not None and state["tool"] == "edit"
                and not state.get("scratch")):
            # Finalise the live region: a pending deletion now applies.
            self._render_current()
        if not self.prompt_active:
            return
        # A prompt can contain several tool calls. Keep the current diff and
        # session visible until the request's prompt_end event arrives.
        self._set_status("PROMPT ACTIVE", ACCENT, ACCENT)

    def _end_prompt(self, request_id):
        if request_id != self.session_request:
            return
        self.prompt_active = False
        self._set_status("PROMPT COMPLETE", GREEN, GREEN)
        self._show()

    def _event(self, event):
        if not event:
            return
        if event[0] == "prompt_start":
            self._start_session(event[1])
        elif event[0] == "prompt_end":
            self._end_prompt(event[1])
        elif event[0] == "start":
            self._start(event[1], event[2])
        elif event[0] == "update":
            self._update(event[1], event[2], event[3], event[4])
        elif event[0] == "end":
            self._end(event[1])
        elif event[0] == "tokens":
            self._set_tokens(event[1], event[2])
        elif event[0] == "token_estimate":
            self._set_token_estimate(event[1], event[2])

    def _poll(self):
        if self.closed:
            return
        try:
            while True:
                self._event(self.queue.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self._poll_job = self.root.after(50, self._poll)
        except tk.TclError:
            pass


class LiveCodeApp:
    """Route relay events to one diff window per project and agent process.

    Several agents and several projects can be active at the same time.  A
    window belongs to the process that opened the relay connection and to the
    project its first file path revealed, so one process serving several
    projects (a shared agent server) still gets one window per project.  The
    window that opens with the app belongs to nobody yet and is handed to
    whichever agent arrives first, then named for the first project it edits.
    """

    def __init__(self, root, server, token_store=None, window_factory=None):
        self.root = root
        self.server = server
        self.queue = server.event_queue
        self.token_store = (Path(token_store) if token_store is not None
                            else token_store_path())
        self.stored = read_token_store(self.token_store)
        self.requests = load_token_requests(self.stored.get("requests"))
        self.request_projects = {
            request_id: record["project"]
            for request_id, record in self.requests.items()
            if record.get("project")
        }
        self.last_project = self.stored.get("last_project", "")
        self.last_file = self.stored.get("last_file", "")
        self.last_path = self.stored.get("last_path", "")
        if (not isinstance(self.last_path, str) or not self.last_path
                or is_scratch(self.last_path)):
            self.last_path = self.last_project = self.last_file = ""
        self.windows = []
        self.lobbies = {}       # process -> its default window
        self.by_project = {}    # (process, normalised project) -> window
        self.source_projects = {}  # process -> projects it has worked in
        self.sources = {}       # request -> process key
        self.labels = {}
        self.dismissed = set()  # (process, project) pairs the user closed
        self.closed = False
        self.quitting = False
        self._factory = window_factory or self._make_viewer
        self._poll_job = None
        # Every app opens one window before any agent arrives; the first agent
        # claims it, so a single running agent needs only one window.
        self._window("", "")
        if root is not None:
            root.withdraw()
            self._poll_job = root.after(50, self._poll)

    def _make_viewer(self, source, cascade):
        return LiveCodeViewer(self.root, self.server, host=self,
                              source=source, cascade=cascade)

    def save(self, last_project, last_file, last_path):
        """Persist the shared records and the most recent real file."""
        if last_path and not is_scratch(last_path):
            self.last_project = last_project or ""
            self.last_file = last_file or ""
            self.last_path = last_path
        write_token_store(self.token_store, self.requests,
                          self.last_project, self.last_file, self.last_path)

    @staticmethod
    def source_key(pid):
        """Identity of an agent process; unknown processes share one window."""
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            return f"pid:{pid}"
        return UNKNOWN_SOURCE

    @staticmethod
    def project_key(project):
        return os.path.normcase(project or "")

    def _window(self, source, project=""):
        """Window for a process and project: its own, its lobby, or a new one.

        The first window a process gets (its lobby) is renamed to the first
        project it edits; further projects opened by that same process get a
        window of their own.
        """
        if project:
            key = (source, self.project_key(project))
            self.source_projects.setdefault(source, set()).add(key[1])
            window = self.by_project.get(key)
            if window is not None:
                return window
            if key in self.dismissed:
                return None
            lobby = self.lobbies.get(source)
            if (lobby is not None and not lobby.closed
                    and not getattr(lobby, "project", "")):
                lobby.project = project
                self.by_project[key] = lobby
                self._refresh_headers()
                return lobby
        else:
            window = self.lobbies.get(source)
            if window is not None:
                return window
            if (source, "") in self.dismissed:
                return None
            known = self.source_projects.get(source)
            if known and all((source, key) in self.dismissed
                             for key in known):
                # The user closed every window this process has worked in.
                return None
        for free in self.windows:
            if not free.claimed and not free.closed:
                return self._claim(free, source, project)
        return self._add(source, project)

    def _next_cascade(self):
        """Lowest free slot in the corner cascade, so windows never overlap."""
        used = {window.cascade for window in self.windows if not window.closed}
        step = 0
        while step in used:
            step += 1
        return step

    def _claim(self, window, source, project=""):
        window.source = source
        window.project = project
        window.source_label = self.labels.get(source, "")
        window.claimed = True
        if project:
            self.by_project[(source, self.project_key(project))] = window
        else:
            self.lobbies[source] = window
        self._refresh_headers()
        return window

    def _add(self, source, project=""):
        window = self._factory(source, self._next_cascade())
        window.source = source
        window.project = project
        window.source_label = self.labels.get(source, "")
        window.claimed = bool(source)
        self.windows.append(window)
        if project:
            self.by_project[(source, self.project_key(project))] = window
        elif source:
            self.lobbies[source] = window
        self._refresh_headers()
        return window

    def _refresh_headers(self):
        for window in self.windows:
            if not window.closed:
                window._update_header()

    def _refresh_token_labels(self, changed):
        # Token totals follow the project, so a second window on the same
        # project shows the same running figure.
        for window in self.windows:
            if window is not changed and not window.closed:
                window._update_token_label()

    def window_closed(self, window):
        """Close one project window; the app quits when none are left."""
        if self.quitting:
            return
        self.dismissed.add((window.source,
                            self.project_key(getattr(window, "project", ""))))
        if window in self.windows:
            self.windows.remove(window)
        for key, other in list(self.by_project.items()):
            if other is window:
                del self.by_project[key]
        for source, other in list(self.lobbies.items()):
            if other is window:
                del self.lobbies[source]
        self.save(window.last_project, window.last_file, window.last_path)
        if not self.windows:
            self.close()
            return
        # A window that is on its own again stops naming its process.
        self._refresh_headers()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.quitting = True
        for window in list(self.windows):
            window.close()
        self.windows.clear()
        self.by_project.clear()
        self.lobbies.clear()
        self.save(self.last_project, self.last_file, self.last_path)
        if self.root is not None:
            try:
                # A cancelled poll stops Tk calling back into a dead app.
                self.root.after_cancel(self._poll_job)
                self.root.destroy()
            except tk.TclError:
                pass

    @staticmethod
    def _request_id(event):
        kind = event[0]
        if kind in ("start", "update", "end"):
            return str(event[1]).split(":", 1)[0]
        if kind in ("prompt_start", "prompt_end", "tokens", "token_estimate"):
            return event[1]
        return None

    def _source(self, request_id, pid, process):
        source = self.source_key(pid)
        self.sources[request_id] = source
        if process:
            self.labels[source] = process
        window = self._window(source, self.request_projects.get(request_id,
                                                                ""))
        if window is not None and process and window.source_label != process:
            # A window opened before its process name was known learns it here.
            window.source_label = process
            window._update_header()
        return window

    def _note_project(self, request_id, file_path):
        """Learn a request's project from the first real path it streams.

        Routing happens before the window sees the update, so the window a
        request belongs to is chosen by its project, not just its process.
        """
        if not file_path or is_scratch(file_path):
            return
        if self.request_projects.get(request_id):
            return
        root = project_root(file_path)
        if not root:
            return
        self.request_projects[request_id] = root
        record = self.requests.get(request_id)
        if record is not None and not record.get("project"):
            record["project"] = root

    def _event(self, event):
        if not event or self.closed:
            return
        if event[0] == "source":
            self._source(event[1], event[2],
                         event[3] if len(event) > 3 else "")
            return
        request_id = self._request_id(event)
        if request_id is None:
            return
        source = self.sources.get(request_id, UNKNOWN_SOURCE)
        if event[0] == "update":
            self._note_project(request_id, event[2])
        window = self._window(source, self.request_projects.get(request_id,
                                                                ""))
        if window is None or window.closed:
            return
        window._event(event)
        if event[0] in TOKEN_EVENTS:
            self._refresh_token_labels(window)

    def _poll(self):
        if self.closed:
            return
        try:
            while True:
                self._event(self.queue.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self._poll_job = self.root.after(50, self._poll)
        except tk.TclError:
            pass


def main():
    try:
        server = relay.create_server()
    except OSError:
        # Already running: opening the app again brings its window forward.
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "LiveCode")
        if hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if os.environ.get("LIVECODE_RELOAD") == "1":
        reload.start(server)
    user32 = ctypes.windll.user32
    # Its own taskbar entry and icon instead of being grouped under Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    try:
        # Per-monitor V2 makes GetMonitorInfo work areas DPI-correct.
        if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()
    try:
        root = tk.Tk()
        LiveCodeApp(root, server)
        root.mainloop()
    except tk.TclError:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
