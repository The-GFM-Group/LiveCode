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

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import launcher


class FakeProcess:
    def __init__(self, pid):
        self.pid = pid
        self.running = True

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.running = False

    def kill(self):
        self.running = False

    def wait(self, timeout=None):
        return 0


class FakePopen:
    def __init__(self):
        self.calls = []
        self.processes = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        process = FakeProcess(5000 + len(self.processes))
        self.processes.append(process)
        return process


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        pid_patch = mock.patch.object(
            launcher, "PID_PATH", Path(self.tempdir.name) / "viewer.pid"
        )
        pid_patch.start()
        self.addCleanup(pid_patch.stop)
        python_patch = mock.patch.object(
            launcher, "resolve_python", return_value="pythonw.exe"
        )
        python_patch.start()
        self.addCleanup(python_patch.stop)
        self.processes = []
        self.port_in_use = False
        self.factory = FakePopen()
        self.killed = []

    def make_supervisor(self, mode="auto"):
        config = dict(launcher.DEFAULT_CONFIG)
        config["apps"] = ["opencode"]
        config["mode"] = mode
        return launcher.Supervisor(
            config,
            process_reader=lambda: self.processes,
            port_check=lambda: self.port_in_use,
            popen=self.factory,
            kill_pid=self.killed.append,
        )

    def test_detects_supported_apps_and_filters_selection(self):
        processes = [
            {"Name": "opencode.exe", "ProcessId": "1"},
            {"Name": "LM Studio.exe", "ProcessId": "2"},
            {"Name": "claude-code.exe", "ProcessId": "3"},
        ]
        self.assertEqual(
            launcher.detect_apps(processes), ["opencode", "claude", "lmstudio"]
        )
        self.assertEqual(launcher.detect_apps(processes, ["opencode"]), ["opencode"])

    def test_ignores_own_process_query(self):
        processes = [{
            "Name": "powershell.exe",
            "CommandLine": "Get-CimInstance Win32_Process; opencode",
        }]
        self.assertEqual(launcher.detect_apps(processes), [])

    def test_ignores_app_names_in_unrelated_paths(self):
        processes = [
            {
                "Name": "blender.exe",
                "CommandLine": "blender.exe --python C:\\Users\\Ishan\\.config\\opencode\\blender-mcp-setup.py",
            },
            {
                "Name": "gufo.exe",
                "CommandLine": "gufo.exe --model C:\\Users\\Ishan\\.lmstudio\\models\\model.gguf",
            },
            {
                "Name": "python.exe",
                "CommandLine": "python.exe C:\\Users\\Ishan\\Claude-Data\\extension\\blender-mcp.exe",
            },
        ]
        self.assertEqual(launcher.detect_apps(processes), [])

    def test_does_not_match_lookalike_executable_names(self):
        processes = [
            {"Name": "notopencode.exe"},
            {"Name": "opencode2.exe"},
            {"Name": "claude-helper.exe"},
            {"Name": "my-lmstudio.exe"},
        ]
        self.assertEqual(launcher.detect_apps(processes), [])

    def test_finds_only_this_installations_viewer(self):
        processes = [
            {
                "Name": "pythonw.exe",
                "CommandLine": f'pythonw.exe "{launcher.VIEWER_PATH}"',
                "ProcessId": "10",
            },
            {
                "Name": "pythonw.exe",
                "CommandLine": "pythonw.exe C:\\other\\viewer.py",
                "ProcessId": "11",
            },
        ]
        found = launcher.find_viewer_processes(processes)
        self.assertEqual([item["ProcessId"] for item in found], ["10"])

    def test_config_round_trip_and_validation(self):
        config_path = Path(self.tempdir.name) / "config.json"
        with mock.patch.object(launcher, "CONFIG_PATH", config_path):
            saved = launcher.save_config({
                "mode": "auto",
                "apps": ["lmstudio", "unknown", "opencode"],
                "python": "C:\\Python\\pythonw.exe",
                "startup": True,
                "start_menu": False,
                "private_note": "not saved",
            })
            self.assertNotIn("private_note", saved)
            loaded = launcher.load_config()
            self.assertEqual(loaded["mode"], "auto")
            self.assertEqual(loaded["apps"], ["opencode", "lmstudio"])
            self.assertTrue(loaded["startup"])
            self.assertFalse(loaded["start_menu"])
            config_path.write_text('{"mode": "invalid", "apps": "bad"}', encoding="utf-8")
            loaded = launcher.load_config()
            self.assertEqual(loaded["mode"], "manual")
            self.assertEqual(loaded["apps"], list(launcher.APP_ORDER))

    def test_auto_starts_when_app_appears_and_stops_when_it_leaves(self):
        self.processes = [{"Name": "opencode.exe", "ProcessId": "20"}]
        supervisor = self.make_supervisor("auto")
        snapshot = supervisor.poll_once()
        self.assertEqual(len(self.factory.calls), 1)
        self.assertTrue(snapshot["running"])
        self.assertEqual(snapshot["apps"], ["opencode"])

        self.processes = []
        snapshot = supervisor.poll_once()
        self.assertFalse(snapshot["running"])
        self.assertFalse(self.factory.processes[0].running)

    def test_auto_keeps_viewer_while_another_selected_app_runs(self):
        self.processes = [{"Name": "opencode.exe", "ProcessId": "20"}]
        supervisor = self.make_supervisor("auto")
        supervisor.poll_once()
        self.processes = [
            {"Name": "opencode.exe", "ProcessId": "20"},
            {"Name": "claude.exe", "ProcessId": "21"},
        ]
        # Claude is not selected in this test configuration.
        snapshot = supervisor.poll_once()
        self.assertTrue(snapshot["running"])
        self.assertEqual(snapshot["apps"], ["opencode"])
        self.assertEqual(len(self.factory.calls), 1)

    def test_manual_mode_does_not_start_automatically(self):
        self.processes = [{"Name": "opencode.exe", "ProcessId": "20"}]
        supervisor = self.make_supervisor("manual")
        snapshot = supervisor.poll_once()
        self.assertEqual(self.factory.calls, [])
        self.assertFalse(snapshot["running"])
        self.assertEqual(snapshot["status"], "Manual control")

    def test_disabled_mode_stops_an_existing_viewer(self):
        supervisor = self.make_supervisor("manual")
        self.assertTrue(supervisor.start_viewer(processes=[]))
        supervisor.config["mode"] = "disabled"
        self.processes = []
        snapshot = supervisor.poll_once()
        self.assertFalse(snapshot["running"])
        self.assertFalse(self.factory.processes[0].running)
        self.assertEqual(snapshot["status"], "Disabled")

    def test_unavailable_process_list_does_not_stop_viewer(self):
        supervisor = self.make_supervisor("manual")
        self.assertTrue(supervisor.start_viewer(processes=[]))
        supervisor.config["mode"] = "auto"
        self.processes = None
        snapshot = supervisor.poll_once()
        self.assertTrue(self.factory.processes[0].running)
        self.assertIn("unavailable", snapshot["status"])

    def test_port_conflict_does_not_launch_another_viewer(self):
        self.processes = [{"Name": "opencode.exe", "ProcessId": "20"}]
        self.port_in_use = True
        supervisor = self.make_supervisor("auto")
        snapshot = supervisor.poll_once()
        self.assertEqual(self.factory.calls, [])
        self.assertFalse(snapshot["running"])
        self.assertIn("in use", snapshot["status"])

    def test_disabled_mode_rejects_manual_start(self):
        supervisor = self.make_supervisor("disabled")
        self.assertFalse(supervisor.start_viewer(processes=[]))
        self.assertEqual(self.factory.calls, [])

    def test_startup_and_start_menu_shortcuts_open_the_app(self):
        self.assertFalse(launcher.DEFAULT_CONFIG["startup"])
        with mock.patch.dict(launcher.os.environ, {"APPDATA": self.tempdir.name}):
            with mock.patch.object(launcher, "create_shortcut") as create:
                launcher.set_startup_enabled(True, "pythonw.exe")
                launcher.set_start_menu_enabled(True, "pythonw.exe")
        self.assertEqual(create.call_count, 2)
        for call in create.call_args_list:
            self.assertIn("--start", call.args[2])
            self.assertNotIn("--hidden", call.args[2])
            self.assertNotIn("--gui", call.args[2])

    def test_hidden_supervisor_matching(self):
        processes = [{
            "Name": "pythonw.exe",
            "CommandLine": f'pythonw.exe "{launcher.LAUNCHER_PATH}" --hidden',
        }]
        self.assertEqual(len(launcher.find_hidden_supervisor_processes(processes)), 1)

    def test_process_reader_errors_do_not_escape(self):
        supervisor = self.make_supervisor("manual")

        def fail_reader():
            raise OSError("process query failed")

        supervisor.process_reader = fail_reader
        self.addCleanup(supervisor.stop_viewer, processes=[])
        self.assertFalse(supervisor.viewer_running())
        self.assertTrue(supervisor.start_viewer())
        self.assertEqual(len(self.factory.calls), 1)

    def test_port_check_error_does_not_launch_viewer(self):
        supervisor = self.make_supervisor("manual")

        def fail_port_check():
            raise OSError("port check failed")

        supervisor.port_check = fail_port_check
        self.assertFalse(supervisor.start_viewer(processes=[]))
        self.assertEqual(self.factory.calls, [])
        self.assertIn("Could not check", supervisor.snapshot()["status"])


if __name__ == "__main__":
    unittest.main()
