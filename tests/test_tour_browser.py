"""v2.1.1 TEST findings F02 to F04 and the phone card, in a real Chromium: runs scripts/tour_regress.js against a demo site
(scripts/ui_seed.py) served by uvicorn. Skipped when node, the Playwright package or a Chromium build is missing."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def node_env():
    node = shutil.which("node")
    if not node:
        return None, "node is not installed"
    env = dict(os.environ)
    roots = [env.get("NODE_PATH", ""), str(Path.home() / ".npm-global/lib/node_modules"), "/usr/local/lib/node_modules", "/usr/lib/node_modules"]
    env["NODE_PATH"] = os.pathsep.join(r for r in roots if r)
    probe = subprocess.run([node, "-e", "const {chromium}=require('playwright');process.exit(require('fs').existsSync(chromium.executablePath())?0:3)"],
                           env=env, capture_output=True)
    if probe.returncode != 0:
        return None, "Playwright or its Chromium build is missing"
    return (node, env), ""


class TourInABrowser(unittest.TestCase):
    def test_a4_a6_f02_f03_f04_the_tour_in_chromium(self):
        found, why = node_env()
        if not found:
            self.skipTest(why)
        node, env = found
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "demo"
        subprocess.run([sys.executable, "scripts/ui_seed.py", str(data)], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
                       check=True, capture_output=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "hasc.web.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT), "HASC_DB_PATH": str(data / "hasc.db"), "HASC_HTTPS": "0"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.terminate)
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{base}/login", timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        else:
            self.fail("the demo site did not start")
        run = subprocess.run([node, "scripts/tour_regress.js", base], cwd=ROOT, env=env, capture_output=True, text=True, timeout=400)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("tour regress: no problems", run.stdout)


if __name__ == "__main__":
    unittest.main()
