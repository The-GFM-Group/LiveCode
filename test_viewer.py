import json
import tempfile
import unittest
from pathlib import Path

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
        self.assertEqual(live.file_text.get(), "project / main.js")
        self.assertEqual(live.title_text.get(), "LiveCode")
        self.assertEqual(live.window.title_value, "LiveCode")

        # Empty path fragments and new prompts must not erase the last name.
        live._set_file("")
        self.assertEqual(live.file_text.get(), "project / main.js")
        live._start_session("next")
        self.assertEqual(live.file_text.get(), "project / main.js")
        live._set_file(r"C:\project\site.css")
        self.assertEqual(live.file_text.get(), "project / site.css")
        live._set_file("")
        self.assertEqual(live.file_text.get(), "project / site.css")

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
            self.assertEqual(live.file_text.get(), "project / main.js")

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
            self.assertEqual(reopened.file_text.get(), "project / other.js")
            reopened._update_token_label()
            self.assertEqual(reopened.token_text.get(), "Tokens: 50")
            reopened._set_file(r"C:\other\main.py")
            self.assertEqual(reopened.file_text.get(), "other / main.py")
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
            self.assertEqual(live.file_text.get(), "other / new.py")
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
            self.assertEqual(live.file_text.get(), "project / first.py")

            reopened = bare_viewer(store)
            self.assertEqual(reopened.file_text.get(), "project / first.py")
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


if __name__ == "__main__":
    unittest.main()
