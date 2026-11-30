"""The client script's behaviour, checked under node where it is installed."""

import os
import shutil
import subprocess
import unittest


class ClientBehaviourTests(unittest.TestCase):
    def test_the_client_script_behaves(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "client_behaviour.mjs")
        done = subprocess.run([node, script], capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, "\n" + done.stdout.decode() + done.stderr.decode())


if __name__ == "__main__":
    unittest.main()
