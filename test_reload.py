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

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import reload


class ReloadTests(unittest.TestCase):
    def test_waits_for_working_code_and_idle_relay(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "viewer.py").write_text("x = 1\n")
            server = SimpleNamespace(active=1)
            broken = {"value": "NameError"}
            real = reload.check
            reload.check = lambda _: broken["value"]
            done = threading.Event()

            def run():
                reload.wait_for_change(server, folder, 0.02, 0, folder / "error.log")
                done.set()

            try:
                threading.Thread(target=run, daemon=True).start()
                time.sleep(0.1)
                (folder / "viewer.py").write_text("x = 2\n")
                self.assertFalse(done.wait(0.2), "restarted during a request")
                server.active = 0
                self.assertFalse(done.wait(0.2), "accepted broken code")
                self.assertTrue((folder / "error.log").exists())
                broken["value"] = ""
                (folder / "other.py").write_text("y = 1\n")
                self.assertTrue(done.wait(2))
                self.assertFalse((folder / "error.log").exists())
            finally:
                reload.check = real


if __name__ == "__main__":
    unittest.main()
