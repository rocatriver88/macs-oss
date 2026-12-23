"""Run the new-track Antigravity collab-relay sidecar node tests under tools/collab/tests."""
import shutil
import subprocess
import unittest
from pathlib import Path

TEST = Path(__file__).resolve().parents[1] / "antigravity-sidecar/sidecars/collab_relay/relay.test.mjs"


class AntigravityCollabSidecarTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_relay(self):
        result = subprocess.run(["node", "--test", str(TEST)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
