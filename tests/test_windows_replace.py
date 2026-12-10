"""Review r5 (Gemini): on Windows os.replace is refused while another OrcaSlicer window reads the same file. Every
shared file's write retries it (filmatch._replace), not only the pins and addresses (review r4)."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import bridge  # noqa: E402
import certs  # noqa: E402
import settings  # noqa: E402
import usage  # noqa: E402


class RefusedOnce(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="replace-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        real, self.refused = os.replace, []

        def replace(src, dst):
            if os.path.basename(dst) not in self.refused:   # each file refused once, as while a reader has it open
                self.refused.append(os.path.basename(dst))
                raise PermissionError(13, "in use by another process")
            return real(src, dst)
        for patch in (mock.patch.object(os, "replace", replace), mock.patch.object(os, "name", "nt")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_every_shared_file_is_written(self):
        store = settings.Store(os.path.join(self.folder, "settings.json"), log=lambda *_: None)
        store.update({"bridge_port": 8765})
        usage.LedgerStore(os.path.join(self.folder, "usage_ledger.json")).save([], [{"id": "u1"}])
        bridge.write_key(self.folder, "k" * 32)
        certs.save(os.path.join(self.folder, "tls"), "CERT", "KEY")
        self.assertEqual(sorted(self.refused), sorted(["settings.json.bak", "settings.json", "usage_ledger.json",
                                                       bridge.KEY_FILE] + [os.path.basename(p) for p in
                                                                           certs.paths(os.path.join(self.folder, "tls"))]))
        self.assertEqual(settings.Store(os.path.join(self.folder, "settings.json")).effective()["bridge_port"], 8765)
        self.assertEqual(bridge.read_key(self.folder), "k" * 32)


if __name__ == "__main__":
    unittest.main()
