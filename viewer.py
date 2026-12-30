import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import difflib
import os
import queue
import threading
import tkinter as tk

import relay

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


def build_rows(old_text, new_text):
    """Align complete/partial lines into a line-by-line old/new diff."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    rows = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for operation, i1, i2, j1, j2 in matcher.get_opcodes():
        if operation == "equal":
            for offset in range(i2 - i1):
                rows.append(DiffRow(
                    old_lines[i1 + offset], new_lines[j1 + offset],
                    i1 + offset + 1, j1 + offset + 1, "same"))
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
                old_index + 1 if old_index is not None else None,
                new_index + 1 if new_index is not None else None, kind))
    return rows


def diff_counts(rows):
    added = sum(
        row.new_number is not None and row.kind in {"insert", "replace"}
        for row in rows)
    removed = sum(
        row.old_number is not None and row.kind in {"delete", "replace"}
        for row in rows)
    return added, removed


def patch_to_texts(patch):
    """Turn a unified patch into old/new text for the split diff panes."""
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


def file_icon(path):
    extension = os.path.splitext(path)[1].lower().lstrip(".")
    return {
        "py": "Py", "js": "JS", "ts": "TS", "css": "#",
        "html": "<>", "json": "{}", "md": "M", "txt": "Txt",
    }.get(extension, "•")


def language_for_path(path):
    extension = os.path.splitext(path)[1].lower().lstrip(".")
    return {
        "py": "python", "js": "javascript", "ts": "typescript",
        "css": "css", "html": "html", "json": "json", "java": "java",
        "c": "c", "cpp": "cpp", "md": "markdown",
    }.get(extension, "text")


class DiffPane:
    def __init__(self, parent, side):
        self.side = side
        self.frame = tk.Frame(
            parent, bg=SURFACE_RAISED, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=BORDER)
        self.frame.rowconfigure(0, weight=1)
        self.frame.columnconfigure(1, weight=1)
        self.gutter = tk.Text(
            self.frame, width=7, bg=SURFACE_RAISED, fg=GUTTER_FG,
            font=FONT, wrap="none", state="disabled", takefocus=0,
            highlightthickness=0, bd=0, padx=8, pady=8)
        self.gutter.grid(row=0, column=0, sticky="nsew")
        self.code = tk.Text(
            self.frame, bg=SURFACE_RAISED, fg=FG, font=FONT, wrap="none",
            state="disabled", takefocus=0, highlightthickness=0, bd=0,
            padx=6, pady=8, insertbackground=FG,
            selectbackground=ACCENT_BG, selectforeground=FG)
        self.code.grid(row=0, column=1, sticky="nsew")
        self.hscrollbar = tk.Scrollbar(
            self.frame, orient="horizontal", command=self.code.xview,
            bg=SURFACE_RAISED, troughcolor=SURFACE_RAISED,
            activebackground=BORDER, width=12, bd=0,
            highlightthickness=0, relief="flat")
        self.hscrollbar.grid(row=1, column=1, sticky="ew")
        self.code.configure(xscrollcommand=self.hscrollbar.set)
        self._configure_tags()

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
    def __init__(self, root, server):
        self.root = root
        self.server = server
        self.queue = server.event_queue
        self.states = {}
        self.current = None
        self.hide_job = None
        self.user_hidden = False
        self._syncing_scroll = False
        root.withdraw()
        self.window = tk.Toplevel(root, takefocus=0)
        self.window.withdraw()
        self.window.title("LiveCode")
        self.window.configure(bg=BG)
        self.window.attributes("-topmost", True)
        try:
            self.window.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.window.protocol("WM_DELETE_WINDOW", self.hide)
        self._build_ui()
        self._reset()
        self.visible = False
        self._prepare()
        self.root.after(50, self._poll)

    def _build_ui(self):
        header = tk.Frame(self.window, bg=SURFACE)
        header.pack(fill="x")
        tk.Frame(header, bg=ACCENT, width=3).pack(side="left", fill="y")
        self.icon_label = tk.Label(
            header, bg=ACCENT_BG, fg=ACCENT, font=UI_BOLD,
            padx=8, pady=4, text="•")
        self.icon_label.pack(side="left", padx=(12, 8), pady=10)

        right = tk.Frame(header, bg=SURFACE)
        right.pack(side="right", padx=(12, 14), pady=10)
        self.status_dot = tk.Label(
            right, text="●", bg=SURFACE, fg=ACCENT, font=("Segoe UI", 9))
        self.status_dot.pack(side="left")
        self.status_label = tk.Label(
            right, bg=SURFACE, fg=MUTED, font=UI_FONT, text="READY", padx=8)
        self.status_label.pack(side="left")
        self.tool_label = tk.Label(
            right, bg=ACCENT_BG, fg=ACCENT,
            font=("Segoe UI Semibold", 8), padx=8, pady=3, text="IDLE")
        self.tool_label.pack(side="left", padx=(8, 0))

        file_box = tk.Frame(header, bg=SURFACE)
        file_box.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.file_label = tk.Label(
            file_box, bg=SURFACE, fg=FG, font=UI_BOLD, anchor="w",
            text="Waiting for file...")
        self.file_label.pack(side="left")
        self.added_label = tk.Label(
            file_box, bg=SURFACE, fg=GREEN, font=UI_BOLD, text="+0")
        self.added_label.pack(side="left", padx=(14, 0))
        self.removed_label = tk.Label(
            file_box, bg=SURFACE, fg=RED, font=UI_BOLD, text="-0")
        self.removed_label.pack(side="left", padx=(8, 0))
        tk.Frame(self.window, bg=BORDER, height=1).pack(fill="x")

        body = tk.Frame(self.window, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        panel = tk.Frame(body, bg=BG)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        panel.columnconfigure(1, weight=1)

        self.old_pane = DiffPane(panel, "old")
        self.new_pane = DiffPane(panel, "new")
        self.old_pane.frame.grid(row=0, column=0, sticky="nsew", padx=(0, 1))
        self.new_pane.frame.grid(row=0, column=1, sticky="nsew", padx=(1, 0))
        self.scrollbar = tk.Scrollbar(
            panel, orient="vertical", command=self._scroll_all,
            bg=SURFACE_RAISED, troughcolor=BG, activebackground=BORDER,
            width=12, bd=0, highlightthickness=0, relief="flat")
        self.scrollbar.grid(row=0, column=2, sticky="ns", padx=(4, 0))
        for pane in (self.old_pane, self.new_pane):
            pane.code.configure(yscrollcommand=self._code_scrolled)

        self.empty_label = tk.Label(
            panel, bg=SURFACE_RAISED, fg=MUTED, font=UI_FONT,
            text="Waiting for code...", takefocus=0)
        self.empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def _scroll_all(self, *args):
        self._syncing_scroll = True
        try:
            for pane in (self.old_pane, self.new_pane):
                pane.code.yview(*args)
                pane.gutter.yview(*args)
        finally:
            self._syncing_scroll = False
        first, last = self.new_pane.code.yview()
        self.scrollbar.set(first, last)

    def _code_scrolled(self, first, last):
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            self.scrollbar.set(first, last)
            for pane in (self.old_pane, self.new_pane):
                pane.code.yview_moveto(first)
                pane.gutter.yview_moveto(first)
        finally:
            self._syncing_scroll = False

    def _follow_end(self):
        self._syncing_scroll = True
        try:
            for pane in (self.old_pane, self.new_pane):
                pane.code.see("end")
                pane.gutter.see("end")
        finally:
            self._syncing_scroll = False
        first, last = self.new_pane.code.yview()
        self.scrollbar.set(first, last)
        for pane in (self.old_pane, self.new_pane):
            pane.gutter.yview_moveto(first)

    def _set_status(self, text, color=MUTED, dot=ACCENT):
        self.status_label.configure(text=text, fg=color)
        self.status_dot.configure(fg=dot)

    def _reset(self):
        self.old_pane.render([], "text")
        self.new_pane.render([], "text")
        self.file_label.configure(text="Waiting for file...")
        self.icon_label.configure(text="•")
        self.added_label.configure(text="+0")
        self.removed_label.configure(text="-0")
        self.tool_label.configure(text="IDLE")
        self._set_status("READY")
        self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.empty_label.lift()
        self._follow_end()

    def _style_window(self):
        try:
            dark = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                self.hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            corner = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                self.hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
        except Exception:
            pass

    def _prepare(self):
        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        self.window.minsize(720, 440)
        self.window.geometry("1100x700+-32000+-32000")
        self.window.deiconify()
        self.window.update()
        self.hwnd = int(self.window.wm_frame(), 16)
        self._style_window()
        style = user32.GetWindowLongW(self.hwnd, -20)
        user32.SetWindowLongW(self.hwnd, -20, style | 0x08000000)
        user32.ShowWindow(self.hwnd, 0)
        if front:
            user32.SetForegroundWindow(front)

    def _show(self):
        if self.visible:
            return
        user32 = ctypes.windll.user32
        area = wintypes.RECT()
        user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        width = min(1100, area.right - area.left - 40)
        height = min(700, area.bottom - area.top - 40)
        user32.SetWindowPos(
            self.hwnd, wintypes.HWND(-1), area.right - width - 20,
            area.bottom - height - 20, width, height, 0x0010 | 0x0040)
        self.visible = True

    def _conceal(self):
        ctypes.windll.user32.ShowWindow(self.hwnd, 0)
        self.visible = False

    def hide(self):
        self.user_hidden = True
        if self.hide_job is not None:
            self.window.after_cancel(self.hide_job)
            self.hide_job = None
        self._conceal()

    def _start(self, key, tool):
        self.user_hidden = False
        if self.hide_job is not None:
            self.window.after_cancel(self.hide_job)
            self.hide_job = None
        if key != self.current:
            self.current = key
            self.states[key] = {
                "tool": tool, "path": "", "old": "", "new": "",
                "signature": None,
            }
            self._reset()
        state = self.states[key]
        self.tool_label.configure(text=tool.replace("_", " ").upper())
        self.file_label.configure(
            text=file_name(state["path"]) if state["path"] else "Preparing...")
        self.icon_label.configure(text=file_icon(state["path"]))
        self._set_status("STREAMING", ACCENT, ACCENT)
        self._show()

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
        if state is None:
            return
        if file_path:
            state["path"] = file_path
        state["old"] = self._merge_text(state["old"], old_text or "")
        state["new"] = self._merge_text(state["new"], new_text or "")
        signature = (state["path"], state["old"], state["new"], state["tool"])
        if signature != state.get("signature"):
            state["signature"] = signature
            self._render_current()
        self._set_status("STREAMING", ACCENT, ACCENT)

    def _render_current(self):
        state = self.states.get(self.current)
        if state is None:
            return
        path = state["path"]
        old_text = state["old"]
        new_text = state["new"]
        if state["tool"] == "apply_patch":
            path = path or patch_path(new_text)
            state["path"] = path
            old_text, new_text = patch_to_texts(new_text)
        rows = build_rows(old_text, new_text)
        language = language_for_path(path)
        self._syncing_scroll = True
        try:
            self.old_pane.render(rows, language)
            self.new_pane.render(rows, language)
        finally:
            self._syncing_scroll = False
        added, removed = diff_counts(rows)
        self.added_label.configure(text=f"+{added}")
        self.removed_label.configure(text=f"-{removed}")
        self.file_label.configure(
            text=file_name(path) if path else
            ("Untitled" if rows else "Waiting for file..."))
        self.icon_label.configure(text=file_icon(path))
        if rows:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
            self.empty_label.lift()
        self._follow_end()

    def _end(self, key):
        if key != self.current or self.hide_job is not None:
            return
        self._set_status("FINISHED", GREEN, GREEN)
        self.hide_job = self.window.after(1500, lambda: self._hide_if_current(key))

    def _hide_if_current(self, key):
        self.hide_job = None
        if key == self.current and not self.user_hidden:
            self.user_hidden = True
            self._conceal()

    def _event(self, event):
        if not event:
            return
        if event[0] == "start":
            self._start(event[1], event[2])
        elif event[0] == "update":
            self._update(event[1], event[2], event[3], event[4])
        elif event[0] == "end":
            self._end(event[1])

    def _poll(self):
        try:
            while True:
                self._event(self.queue.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self.root.after(50, self._poll)
        except tk.TclError:
            pass


def main():
    try:
        server = relay.create_server()
    except OSError:
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ctypes.windll.user32.SetProcessDPIAware()
    try:
        root = tk.Tk()
        LiveCodeViewer(root, server)
        root.mainloop()
    except tk.TclError:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
