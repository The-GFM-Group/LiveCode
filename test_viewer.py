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

import json
import os
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import relay
import viewer


class Variable:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Window:
    def __init__(self):
        self.title_value = None

    def title(self, value):
        self.title_value = value


def header(project, name):
    """Expected header for a file directly in a project."""
    return f"{project}/{name}"


def bare_viewer(token_store=None):
    live = viewer.LiveCodeViewer.__new__(viewer.LiveCodeViewer)
    live.token_store = Path(token_store) if token_store is not None else None
    stored = live._read_token_store()
    live.token_requests = live._load_token_requests(stored.get("requests"))
    live.request_projects = {
        request_id: record["project"]
        for request_id, record in live.token_requests.items()
        if record.get("project")
    }
    live.last_project = stored.get("last_project", "")
    live.last_file = stored.get("last_file", "")
    live.current_project = live.last_project
    live.current_file = live.last_file
    live.last_path = live.current_path = stored.get("last_path", "")
    live.session_project = ""
    live.file_text = Variable(live._header_text())
    live.title_text = Variable("LiveCode")
    live.window = Window()
    live.token_text = Variable("Tokens: —")
    live.session_request = None
    live.prompt_active = False
    live._reset = lambda: (live._update_header(), live._update_token_label())
    live._set_status = lambda *args, **kwargs: None
    live._show = lambda: None
    return live


class ViewerDisplayTests(unittest.TestCase):
    def test_header_uses_project_folder_and_retains_filename(self):
        live = bare_viewer()
        live._set_file(r"C:\project\main.js")
        self.assertEqual(live.file_text.get(), header("project", "main.js"))
        self.assertEqual(live.title_text.get(), "LiveCode")
        self.assertEqual(live.window.title_value, "LiveCode")

        # Empty path fragments and new prompts must not erase the last name.
        live._set_file("")
        self.assertEqual(live.file_text.get(), header("project", "main.js"))
        live._start_session("next")
        self.assertEqual(live.file_text.get(), header("project", "main.js"))
        live._set_file(r"C:\project\site.css")
        self.assertEqual(live.file_text.get(), header("project", "site.css"))
        live._set_file("")
        self.assertEqual(live.file_text.get(), header("project", "site.css"))

    def test_header_shortens_folders_between_project_and_file(self):
        live = bare_viewer()
        for path, expected in (
                (r"server.py", "Airy/server.py"),
                (r"js\app.js", "Airy/js/app.js"),
                (r"web\js\app.js", "Airy/.../js/app.js"),
                (r"a\b\c\d.js", "Airy/.../c/d.js")):
            live._set_file(r"C:\Users\me\Desktop\Projects\Airy" + "\\" + path)
            self.assertEqual(live.file_text.get(), expected)

    def test_temp_folder_scripts_do_not_replace_the_project_file(self):
        live = bare_viewer()
        live.current = "one:0"
        live.states = {"one:0": {"tool": "write", "path": "", "old": "", "new": ""}}
        live._render_current = lambda: None
        live._update("one:0", r"C:\Users\me\Desktop\Projects\Airy\js\app.js", "", "a = 1")
        self.assertEqual(live.file_text.get(), "Airy/js/app.js")
        scratch = os.path.join(tempfile.gettempdir(), "opencode", "airy-mobile-check.cjs")
        live.states["one:0"] = {"tool": "write", "path": "", "old": "", "new": ""}
        for piece in (scratch[:10], scratch[:25], scratch):
            live._update("one:0", piece, "", "")
        live._update("one:0", scratch, "", "throwaway")
        self.assertEqual(live.file_text.get(), "Airy/js/app.js")
        self.assertEqual(live.states["one:0"]["new"], "")

    def test_temp_content_is_held_back_until_its_file_is_known(self):
        # Some tools stream the code first and the path last; a throwaway
        # Temp script must never reach the panes, even mid-stream.
        live = bare_viewer()
        live.current = "one:0"
        live.states = {"one:0": {"tool": "write", "path": "", "old": "",
                                 "new": "", "signature": None, "source": "",
                                 "source_path": ""}}
        live._set_file = lambda path: None
        renders = []
        live._render_current = lambda: renders.append(
            dict(live.states["one:0"]))
        scratch = os.path.join(tempfile.gettempdir(), "throwaway.md")
        live._update("one:0", "", "", "print('scratch')")
        live._update("one:0", scratch[:15], "", "print('scratch')")
        self.assertEqual(renders, [])
        live._update("one:0", scratch, "", "print('scratch')")
        self.assertEqual(renders, [])
        self.assertTrue(live.states["one:0"]["scratch"])
        live._update("one:0", scratch, "", "print('more')")
        self.assertEqual(live.states["one:0"]["new"], "")

    def test_content_waits_for_its_path_before_the_panes_change(self):
        real_scratch = viewer.is_scratch
        viewer.is_scratch = lambda path: False
        try:
            live = bare_viewer()
            live.current = "one:0"
            live.states = {"one:0": {"tool": "edit", "path": "", "old": "",
                                     "new": "", "signature": None,
                                     "source": "", "source_path": "",
                                     "streaming": True}}
            live._set_file = lambda path: None
            renders = []
            live._render_current = lambda: renders.append(
                live.states["one:0"]["path"])
            live._update("one:0", "", "old text here", "new text")
            self.assertEqual(renders, [])
            live._update("one:0", r"C:\Users\me\Projects\Airy\app.js",
                         "old text here", "new text")
            self.assertEqual(renders, [r"C:\Users\me\Projects\Airy\app.js"])
        finally:
            viewer.is_scratch = real_scratch

    def test_relay_reads_either_name_for_the_file_argument(self):
        self.assertEqual(relay.extract_path('{"path": "C:/a/b.py"}'), "C:/a/b.py")
        self.assertEqual(relay.extract_path('{"filePath": "C:/a/c.py"}'), "C:/a/c.py")

    def test_project_root_uses_nearest_project_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            nested = root / "src"
            nested.mkdir(parents=True)
            (root / ".git").mkdir()
            path = nested / "main.js"
            self.assertEqual(viewer.project_root(str(path)), str(root))
            live = bare_viewer()
            live._set_file(str(path))
            self.assertEqual(live.file_text.get(), "project/src/main.js")

    def test_tokens_total_all_requests_for_one_project(self):
        live = bare_viewer()
        live._start_session("first")
        live._set_file(r"C:\project\main.js")
        live._set_token_estimate("first", 2)
        self.assertEqual(live.token_text.get(), "Tokens: ~2")
        live._set_tokens("first", 42)
        self.assertEqual(live.token_text.get(), "Tokens: 42")

        live._start_session("second")
        live._set_file(r"C:\project\other.js")
        self.assertEqual(live.token_text.get(), "Tokens: 42")
        live._set_token_estimate("second", 3)
        self.assertEqual(live.token_text.get(), "Tokens: ~45")
        live._set_tokens("second", 50)
        self.assertEqual(live.token_text.get(), "Tokens: 92")

        # Late estimates must not add to or replace exact usage.
        live._set_token_estimate("second", 999)
        self.assertEqual(live.token_text.get(), "Tokens: 92")
        self.assertEqual(
            live.token_requests,
            {
                "first": {
                    "project": live.request_projects["first"],
                    "total": 42,
                    "exact": True,
                },
                "second": {
                    "project": live.request_projects["second"],
                    "total": 50,
                    "exact": True,
                },
            },
        )

    def test_projects_have_separate_totals_and_survive_reopening(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            live = bare_viewer(store)
            live._start_session("project-one")
            live._set_file(r"C:\project\main.js")
            live._set_tokens("project-one", 42)
            live._start_session("other")
            live._set_file(r"C:\other\main.py")
            live._set_tokens("other", 70)
            self.assertEqual(live.token_text.get(), "Tokens: 70")

            live._start_session("project-two")
            live._set_file(r"C:\project\other.js")
            live._set_tokens("project-two", 8)
            self.assertEqual(live.token_text.get(), "Tokens: 50")

            reopened = bare_viewer(store)
            self.assertEqual(reopened.file_text.get(), header("project", "other.js"))
            reopened._update_token_label()
            self.assertEqual(reopened.token_text.get(), "Tokens: 50")
            reopened._set_file(r"C:\other\main.py")
            self.assertEqual(reopened.file_text.get(), header("other", "main.py"))
            self.assertEqual(reopened.token_text.get(), "Tokens: 70")

    def test_estimated_usage_survives_reload_until_exact_usage(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            live = bare_viewer(store)
            live._start_session("estimated")
            live._set_file(r"C:\project\main.js")
            live._set_token_estimate("estimated", 3)
            reopened = bare_viewer(store)
            reopened._set_file(r"C:\project\main.js")
            self.assertEqual(reopened.token_text.get(), "Tokens: ~3")
            reopened._set_tokens("estimated", 42)
            self.assertEqual(reopened.token_text.get(), "Tokens: 42")
            reopened_again = bare_viewer(store)
            reopened_again._set_file(r"C:\project\main.js")
            self.assertEqual(reopened_again.token_text.get(), "Tokens: 42")

    def test_usage_before_a_path_is_not_assigned_to_the_previous_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            live = bare_viewer(store)
            live._start_session("old")
            live._set_file(r"C:\project\old.py")
            live._set_tokens("old", 10)

            live._start_session("new")
            live._set_token_estimate("new", 5)
            live._set_tokens("new", 20)
            self.assertEqual(live.token_text.get(), "Tokens: —")
            self.assertEqual(live.token_requests["new"]["project"], "")

            live._set_file(r"C:\other\new.py")
            self.assertEqual(live.file_text.get(), header("other", "new.py"))
            self.assertEqual(live.token_text.get(), "Tokens: 20")
            self.assertEqual(live.token_requests["new"]["project"],
                             live.request_projects["new"])

            reopened = bare_viewer(store)
            reopened._set_file(r"C:\project\old.py")
            self.assertEqual(reopened.token_text.get(), "Tokens: 10")
            reopened._set_file(r"C:\other\new.py")
            self.assertEqual(reopened.token_text.get(), "Tokens: 20")

    def test_saved_request_switch_does_not_pair_old_filename(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            live = bare_viewer(store)
            live._start_session("first")
            live._set_file(r"C:\project\first.py")
            live._set_tokens("first", 10)
            live._start_session("second")
            live._set_file(r"C:\other\second.py")
            live._set_tokens("second", 20)

            live._start_session("first")
            self.assertEqual(live.file_text.get(), "project")
            self.assertEqual(live.token_text.get(), "Tokens: 10")
            live._set_file("")
            self.assertEqual(live.file_text.get(), "project")
            live._set_file(r"C:\project\first.py")
            self.assertEqual(live.file_text.get(), header("project", "first.py"))

            reopened = bare_viewer(store)
            self.assertEqual(reopened.file_text.get(), header("project", "first.py"))
            reopened._update_token_label()
            self.assertEqual(reopened.token_text.get(), "Tokens: 10")

    def test_unassigned_usage_survives_restart_until_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            live = bare_viewer(store)
            live._start_session("old")
            live._set_file(r"C:\project\old.py")
            live._set_tokens("old", 10)
            live._start_session("new")
            live._set_tokens("new", 20)

            reopened = bare_viewer(store)
            reopened._start_session("new")
            self.assertEqual(reopened.token_text.get(), "Tokens: —")
            reopened._set_file(r"C:\other\new.py")
            self.assertEqual(reopened.token_text.get(), "Tokens: 20")
            self.assertEqual(reopened._summary_for_project(r"C:\project"),
                             (10, False))
            self.assertEqual(reopened._summary_for_project(r"C:\other"),
                             (20, False))

    def test_empty_and_damaged_token_stores_are_safe(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "tokens.json"
            store.write_text("", encoding="utf-8")
            empty = bare_viewer(store)
            self.assertEqual(empty.token_requests, {})
            self.assertEqual(empty.file_text.get(), "LiveCode")
            self.assertEqual(empty.token_text.get(), "Tokens: —")

            store.write_text("{not json", encoding="utf-8")
            damaged = bare_viewer(store)
            self.assertEqual(damaged.token_requests, {})
            self.assertEqual(damaged.file_text.get(), "LiveCode")

            store.write_text(json.dumps({
                "requests": {
                    "valid": {
                        "project": r"C:\project", "total": 12, "exact": True,
                    },
                    "negative": {"project": r"C:\project", "total": -1},
                    "boolean": {"project": r"C:\project", "total": True},
                    "not-a-record": 4,
                    "": {"project": r"C:\project", "total": 99},
                },
                "last_project": r"C:\project",
                "last_file": "main.js",
            }), encoding="utf-8")
            loaded = bare_viewer(store)
            self.assertEqual(loaded.token_requests, {
                "valid": {
                    "project": r"C:\project", "total": 12, "exact": True,
                },
            })
            loaded._update_token_label()
            self.assertEqual(loaded.token_text.get(), "Tokens: 12")

    def test_project_marker_is_not_hidden_by_an_earlier_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            nested = root / "src"
            nested.mkdir(parents=True)
            path = nested / "new.py"
            self.assertEqual(viewer.project_root(str(path)), str(nested))
            (root / ".git").mkdir()
            self.assertEqual(viewer.project_root(str(path)), str(root))

    def test_empty_usage_has_no_token_count(self):
        live = bare_viewer()
        self.assertEqual(live.token_text.get(), "Tokens: —")
        live._update_token_label()
        self.assertEqual(live.token_text.get(), "Tokens: —")


class DiffRenderingTests(unittest.TestCase):
    class FakePane:
        def __init__(self, side):
            self.side = side
            self.rows = None
            self.language = None

        def render(self, rows, language):
            self.rows = rows
            self.language = language

    def render_state(self, live, tool, path, old_text, new_text,
                     streaming=False):
        live.current = "one:0"
        live.states = {
            "one:0": {
                "tool": tool, "path": str(path), "old": old_text,
                "new": new_text, "signature": None, "source": "",
                "source_path": "", "streaming": streaming,
            }
        }
        live.old_pane = self.FakePane("old")
        live.new_pane = self.FakePane("new")
        live.added_text = Variable()
        live.removed_text = Variable()
        live.source_status = "IDLE"
        live.empty_labels = []
        live._follow_end = lambda: None
        live._follow_change = lambda rows: None
        live._set_file = lambda path: None
        live._render_current()
        return live

    def test_build_rows_accepts_source_line_offsets(self):
        rows = viewer.build_rows("a\nold\nz", "a\nnew\nz", 10, 12)
        self.assertEqual([(row.old_number, row.new_number, row.kind)
                          for row in rows], [
                              (10, 12, "same"),
                              (11, 13, "replace"),
                              (12, 14, "same"),
                          ])

    def test_edit_line_numbers_come_from_the_file_before_the_edit(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"one\ntwo\nold\nfour\n")
            source = viewer.read_source(str(path))
            self.assertEqual(viewer.source_line_starts(source, "old", "new"),
                             (3, 3))

    def test_edit_line_numbers_remain_correct_after_the_file_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"one\r\ntwo\r\nnew\r\nfour\r\n")
            source = viewer.read_source(str(path))
            self.assertEqual(viewer.source_line_starts(source, "old", "new"),
                             (3, 3))

    def test_edit_line_numbers_report_an_unlocatable_snippet(self):
        self.assertIsNone(viewer.source_line_starts("one\ntwo\n", "x", "y"))
        self.assertIsNone(viewer.source_line_starts("", "old", "new"))

    def test_edit_reads_the_file_again_when_the_snapshot_is_stale(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"a\nb\nold\nd\n")
            live = self.render_state(
                bare_viewer(), "edit", path, "old", "new")
            self.assertEqual(
                [(row.old_number, row.kind) for row in live.old_pane.rows
                 if row.kind != "same"], [(3, "replace")])
            # A second tool call on the same file locates the moved snippet.
            path.write_bytes(b"a\nb\nnew\nc\nold\nd\n")
            live.states["two:0"] = dict(live.states["one:0"],
                                        source="", source_path="")
            live.current = "two:0"
            live._render_current()
            self.assertEqual(
                [(row.old_number, row.kind) for row in live.old_pane.rows
                 if row.kind != "same"], [(5, "replace")])

    def test_pane_line_numbers_follow_multiple_hunk_offsets(self):
        patch = (
            "--- a/source.py\n"
            "+++ b/source.py\n"
            "@@ -10,2 +20,3 @@\n"
            " context\n"
            "-old\n"
            "+new one\n"
            "+new two\n"
            "@@ -40 +50 @@\n"
            "-second\n"
            "+replacement\n"
        )
        rows = viewer.build_patch_rows(patch)
        self.assertEqual(
            [(row.old_number, row.new_number, row.kind) for row in rows],
            [
                (10, 20, "same"),
                (11, 21, "replace"),
                (None, 22, "insert"),
                (40, 50, "replace"),
            ])

    def test_original_and_modified_panes_receive_actual_line_numbers(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"one\ntwo\nold\nfour\n")
            live = self.render_state(
                bare_viewer(), "edit", path, "old", "new\ninserted")
            expected = [
                (row.old_text, row.new_text, row.old_number, row.new_number,
                 row.kind)
                for row in live.old_pane.rows
            ]
            self.assertEqual(expected, [
                ("one", "one", 1, 1, "same"),
                ("two", "two", 2, 2, "same"),
                ("old", "new", 3, 3, "replace"),
                ("", "inserted", None, 4, "insert"),
                ("four", "four", 4, 5, "same"),
            ])
            self.assertEqual(live.new_pane.rows, live.old_pane.rows)
            self.assertEqual(live.added_text.get(), "+2")
            self.assertEqual(live.removed_text.get(), "-1")

    def test_pane_line_numbers_find_the_edit_after_it_is_applied(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"one\ntwo\nnew\nfour\n")
            live = self.render_state(
                bare_viewer(), "edit", path, "old", "new")
            self.assertEqual(
                [(row.old_text, row.new_text, row.old_number,
                  row.new_number, row.kind)
                 for row in live.old_pane.rows],
                [("one", "one", 1, 1, "same"),
                 ("two", "two", 2, 2, "same"),
                 ("old", "new", 3, 3, "replace"),
                 ("four", "four", 4, 4, "same")])
            self.assertEqual(live.new_pane.rows, live.old_pane.rows)

    def test_region_rows_anchor_both_panes_on_the_real_file(self):
        source = "one\ntwo\nold\nfour\nfive\nsix\nseven\n"
        rows = viewer.build_region_rows(source, "old", "new", context=1)
        self.assertEqual(
            [(row.old_text, row.new_text, row.old_number, row.new_number,
              row.kind) for row in rows],
            [("two", "two", 2, 2, "same"),
             ("old", "new", 3, 3, "replace"),
             ("four", "four", 4, 4, "same")])

    def test_region_rows_locate_a_pending_edit_while_streaming(self):
        # newString has not arrived: both panes show the untouched file.
        rows = viewer.build_region_rows("one\nold\n", "old", "",
                                        context=0, streaming=True)
        self.assertEqual([(row.old_text, row.new_text, row.kind)
                          for row in rows], [("old", "old", "same")])
        # Once the call ends, the empty new side is the finished deletion.
        rows = viewer.build_region_rows("one\nold\n", "old", "",
                                        context=0, streaming=False)
        self.assertEqual([(row.old_text, row.new_text, row.kind)
                          for row in rows], [("old", "", "delete")])

    def test_region_rows_show_partial_typing_inside_the_file(self):
        source = "def f():\n    return 1\n    # end\n"
        rows = viewer.build_region_rows(source, "return 1", "retu",
                                        context=0)
        self.assertEqual(
            [(row.old_text, row.new_text, row.old_number, row.new_number,
              row.kind) for row in rows],
            [("    return 1", "    retu", 2, 2, "replace")])

    def test_region_rows_decline_to_guess_a_location(self):
        self.assertIsNone(viewer.build_region_rows("", "old", "new"))
        self.assertIsNone(viewer.build_region_rows("one\nold\n", "x", "y"))
        # A two-character partial could match anywhere: keep the snippet.
        self.assertIsNone(viewer.build_region_rows("a\nbc\nd\n", "bc", "bd"))

    def test_streaming_edits_show_nothing_until_the_region_is_located(self):
        # A snippet that cannot be found in the file yet must not pretend
        # to start at line 1: the panes stay empty until it can be placed.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_text("one\ntwo\nthree\n", encoding="utf-8")
            real_scratch = viewer.is_scratch
            viewer.is_scratch = lambda p: False
            try:
                live = self.render_state(bare_viewer(), "edit", path, "x",
                                         "y", streaming=True)
                self.assertEqual(live.old_pane.rows, [])
                self.assertEqual(live.new_pane.rows, [])
                state = live.states["one:0"]
                state["old"] = "two"
                state["new"] = "2"
                live._render_current()
                self.assertEqual(
                    [(row.old_text, row.new_text, row.old_number,
                      row.new_number, row.kind) for row in live.old_pane.rows],
                    [("one", "one", 1, 1, "same"),
                     ("two", "2", 2, 2, "replace"),
                     ("three", "three", 3, 3, "same")])
            finally:
                viewer.is_scratch = real_scratch

    def test_both_panes_stream_the_same_file_region_at_once(self):
        # Cline style: the panes show the real file while the arguments
        # stream, so the Original is never typed after the Modified side.
        with tempfile.TemporaryDirectory() as temporary:
            source_file = Path(temporary) / "app.py"
            source_file.write_text("head\nmid\nold_value\nend\n",
                                   encoding="utf-8")
            other = Path(temporary) / "util.py"
            other.write_text("import os\n\nPATH = os.getcwd()\n",
                             encoding="utf-8")
            real_scratch = viewer.is_scratch
            viewer.is_scratch = lambda path: False
            try:
                live = bare_viewer()
                live.current = "one:0"
                live.states = {"one:0": {
                    "tool": "edit", "path": "", "old": "", "new": "",
                    "signature": None, "source": "", "source_path": "",
                    "streaming": True,
                }}
                live.old_pane = self.FakePane("old")
                live.new_pane = self.FakePane("new")
                live.added_text = Variable()
                live.removed_text = Variable()
                live.empty_labels = []
                live._follow_change = lambda rows: None
                # oldString arrives: both panes already show the whole file.
                live._update("one:0", str(source_file), "old_value", "")
                self.assertEqual(
                    [(row.old_text, row.new_text, row.kind)
                     for row in live.old_pane.rows],
                    [("head", "head", "same"), ("mid", "mid", "same"),
                     ("old_value", "old_value", "same"),
                     ("end", "end", "same")])
                # newString streams: typing lands inside the file, right side.
                live._update("one:0", str(source_file), "old_value",
                             "new_val")
                self.assertEqual(
                    [(row.old_text, row.new_text, row.old_number,
                      row.new_number, row.kind)
                     for row in live.old_pane.rows],
                    [("head", "head", 1, 1, "same"),
                     ("mid", "mid", 2, 2, "same"),
                     ("old_value", "new_val", 3, 3, "replace"),
                     ("end", "end", 4, 4, "same")])
                self.assertEqual(live.new_pane.rows, live.old_pane.rows)
                # The next call re-anchors on ITS file, not the last one.
                live.states["one:1"] = {
                    "tool": "edit", "path": "", "old": "", "new": "",
                    "signature": None, "source": "", "source_path": "",
                    "streaming": True,
                }
                live.current = "one:1"
                live._update("one:1", str(other), "PATH = os.getcwd()",
                             "PATH = os.environ['PWD']")
                self.assertEqual(
                    [row.old_text for row in live.old_pane.rows],
                    ["import os", "", "PATH = os.getcwd()"])
                self.assertTrue(live.file_text.get().replace("\\", "/")
                                .endswith("util.py"))
            finally:
                viewer.is_scratch = real_scratch


class FakeWindow:
    """One viewer window, recording what the app routes to it."""

    def __init__(self, source, cascade):
        self.source = source
        self.cascade = cascade
        self.source_label = ""
        self.claimed = False
        self.closed = False
        self.host = None
        self.events = []
        self.headers = 0
        self.token_labels = 0
        self.last_project = ""
        self.last_file = ""
        self.last_path = ""

    def _event(self, event):
        self.events.append(event)

    def _update_header(self):
        self.headers += 1

    def _update_token_label(self):
        self.token_labels += 1

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.host is not None:
            self.host.window_closed(self)


def make_app(test):
    """App with fake windows and a throwaway settings file."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    made = {}
    windows = []

    def make(source, cascade):
        window = FakeWindow(source, cascade)
        window.host = made.get("app")
        windows.append(window)
        return window

    app = viewer.LiveCodeApp(
        None, SimpleNamespace(event_queue=queue.Queue()),
        token_store=Path(folder.name) / "tokens.json", window_factory=make)
    made["app"] = app
    for window in windows:
        window.host = app
    return app, windows


class MultiWindowTests(unittest.TestCase):
    def test_the_first_agent_claims_the_window_the_app_opened(self):
        app, windows = make_app(self)
        self.assertEqual(len(windows), 1)
        self.assertFalse(windows[0].claimed)
        app._event(("source", "one", 111, "opencode.exe"))
        self.assertEqual(len(windows), 1)
        self.assertEqual(app.windows[0].source, "pid:111")
        self.assertEqual(app.windows[0].source_label, "opencode.exe")
        self.assertTrue(app.windows[0].claimed)

    def test_each_process_gets_its_own_window(self):
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app._event(("source", "two", 222, "codex.exe"))
        self.assertEqual([window.source for window in app.windows],
                         ["pid:111", "pid:222"])
        # Extra windows step away from the corner so all of them stay visible.
        self.assertEqual([window.cascade for window in app.windows], [0, 1])
        app._event(("start", "one:0", "edit"))
        app._event(("update", "two:0", r"C:\project\main.js", "", "a = 1"))
        self.assertEqual(app.windows[0].events, [("start", "one:0", "edit")])
        self.assertEqual(
            app.windows[1].events,
            [("update", "two:0", r"C:\project\main.js", "", "a = 1")])

    def test_one_process_editing_two_projects_gets_a_window_each(self):
        # A shared agent server (one process, several projects) still gets
        # one window per project, not one merged feed.
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app._event(("prompt_start", "one"))
        app._event(("update", "one:0", r"C:\Users\me\Projects\Alpha\app.js",
                    "", "a = 1"))
        self.assertEqual(len(windows), 1)
        self.assertEqual(app.windows[0].project, r"C:\Users\me\Projects\Alpha")
        app._event(("prompt_start", "two"))
        app._event(("update", "two:0", r"C:\Users\me\Projects\Beta\app.js",
                    "", "b = 2"))
        self.assertEqual(len(windows), 2)
        first, second = app.windows
        self.assertEqual(first.project, r"C:\Users\me\Projects\Alpha")
        self.assertEqual(second.project, r"C:\Users\me\Projects\Beta")
        self.assertEqual([event[1] for event in first.events
                          if event[0] == "update"], ["one:0"])
        self.assertEqual([event[1] for event in second.events
                          if event[0] == "update"], ["two:0"])

    def test_a_closed_project_window_stays_closed_for_that_project(self):
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app._event(("update", "one:0", r"C:\project\main.js", "", "a = 1"))
        app._event(("source", "two", 222, "codex.exe"))
        app._event(("update", "two:0", r"C:\other\main.js", "", "b = 2"))
        self.assertEqual(len(app.windows), 2)
        app.windows[0].close()
        app._event(("update", "one:0", r"C:\project\main.js", "", "a = 2"))
        self.assertEqual(len(app.windows), 1)
        self.assertEqual(app.windows[0].events,
                         [("update", "two:0", r"C:\other\main.js", "",
                           "b = 2")])

    def test_requests_without_a_process_share_one_window(self):
        app, windows = make_app(self)
        app._event(("prompt_start", "one"))
        app._event(("prompt_start", "two"))
        self.assertEqual(len(windows), 1)
        self.assertEqual(app.windows[0].source, viewer.UNKNOWN_SOURCE)
        self.assertEqual(app.windows[0].events,
                         [("prompt_start", "one"), ("prompt_start", "two")])
        # A process identified later still gets a window of its own.
        app._event(("source", "three", 333, "opencode.exe"))
        self.assertEqual(len(app.windows), 2)

    def test_a_closed_window_stays_closed_for_that_process(self):
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app._event(("source", "two", 222, "codex.exe"))
        first = app.windows[0]
        first.close()
        self.assertNotIn(first, app.windows)
        app._event(("start", "one:0", "edit"))
        self.assertEqual(first.events, [])
        self.assertEqual(len(app.windows), 1)
        # The other agent keeps its window and its diffs.
        app._event(("start", "two:0", "write"))
        self.assertEqual(app.windows[0].events, [("start", "two:0", "write")])

    def test_closing_the_last_window_quits_the_app(self):
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app.windows[0].close()
        self.assertTrue(app.closed)
        self.assertEqual(app.windows, [])

    def test_token_events_refresh_the_other_windows(self):
        app, windows = make_app(self)
        app._event(("source", "one", 111, "opencode.exe"))
        app._event(("source", "two", 222, "codex.exe"))
        first, second = app.windows
        app._event(("tokens", "one", 42))
        self.assertEqual(second.token_labels, 1)
        self.assertIn(("tokens", "one", 42), first.events)
        # Streaming and lifecycle events change no totals.
        app._event(("update", "one:0", r"C:\project\main.js", "", "a = 1"))
        app._event(("prompt_end", "one"))
        self.assertEqual(second.token_labels, 1)

    def test_the_app_keeps_one_last_file_for_every_window(self):
        app, windows = make_app(self)
        app.save(r"C:\project", "main.js", r"C:\project\main.js")
        app.windows[0].close()
        saved = json.loads(app.token_store.read_text(encoding="utf-8"))
        self.assertEqual(saved["last_project"], r"C:\project")
        self.assertEqual(saved["last_file"], "main.js")

    def test_headers_name_the_process_once_two_windows_are_open(self):
        live = bare_viewer()
        live._set_file(r"C:\project\main.js")
        self.assertEqual(live.file_text.get(), header("project", "main.js"))
        live.source_label = "opencode.exe"
        # One window needs no label; two windows say which agent each shows.
        live.host = SimpleNamespace(windows=[live])
        live._update_header()
        self.assertEqual(live.file_text.get(), header("project", "main.js"))
        live.host.windows.append(FakeWindow("pid:222", 1))
        live._update_header()
        self.assertEqual(
            live.file_text.get(), f"opencode \u00b7 {header('project', 'main.js')}")
        self.assertEqual(live.window.title_value, "LiveCode")


if __name__ == "__main__":
    unittest.main()
