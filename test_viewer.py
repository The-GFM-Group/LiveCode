import unittest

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


def bare_viewer():
    live = viewer.LiveCodeViewer.__new__(viewer.LiveCodeViewer)
    live.file_text = Variable()
    live.title_text = Variable("LiveCode")
    live.window = Window()
    live.token_text = Variable("Tokens: —")
    live.tokens = {}
    live.token_estimates = {}
    live.exact_tokens = set()
    live.session_request = None
    live.prompt_active = False
    live._reset = lambda: None
    live._set_status = lambda *args, **kwargs: None
    live._show = lambda: None
    return live


class ViewerDisplayTests(unittest.TestCase):
    def test_header_contains_project_and_filename(self):
        live = bare_viewer()
        live._set_file(r"C:\project\main.js")
        self.assertEqual(live.file_text.get(), "LiveCode / main.js")
        self.assertEqual(live.title_text.get(), "LiveCode")
        self.assertEqual(live.window.title_value, "LiveCode")

        live._set_file("/project/styles/site.css")
        self.assertEqual(live.file_text.get(), "LiveCode / site.css")
        live._set_file("")
        self.assertEqual(live.file_text.get(), "LiveCode")

    def test_tokens_total_all_requests_and_replace_estimates(self):
        live = bare_viewer()
        live._start_session("first")
        live._set_token_estimate("first", 2)
        self.assertEqual(live.token_text.get(), "Tokens: ~2")
        live._set_tokens("first", 42)
        self.assertEqual(live.token_text.get(), "Tokens: 42")

        live._start_session("second")
        self.assertEqual(live.token_text.get(), "Tokens: 42")
        live._set_token_estimate("second", 3)
        self.assertEqual(live.token_text.get(), "Tokens: ~45")
        live._set_tokens("second", 50)
        self.assertEqual(live.token_text.get(), "Tokens: 92")

        # Late estimates must not add to or replace exact usage.
        live._set_token_estimate("second", 999)
        self.assertEqual(live.token_text.get(), "Tokens: 92")
        self.assertEqual(live.tokens, {"first": 42, "second": 50})

    def test_empty_usage_has_no_token_count(self):
        live = bare_viewer()
        self.assertEqual(live.token_text.get(), "Tokens: —")
        live._update_token_label()
        self.assertEqual(live.token_text.get(), "Tokens: —")


if __name__ == "__main__":
    unittest.main()
