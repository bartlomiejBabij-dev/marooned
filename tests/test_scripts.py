"""The scripts in scripts/, because a release and the README depend on them."""

import os
import runpy
import subprocess
import sys

from marooned import __version__
from tests.world import WorldTest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


class ScriptsTest(WorldTest):
    def run_python(self, *args):
        return subprocess.run(
            [sys.executable, *args], cwd=self.base, capture_output=True, encoding="utf-8"
        )

    def test_build_one_file(self):
        """It works on its own, and the same source always gives the same bytes."""
        build = runpy.run_path(os.path.join(SCRIPTS, "build_pyz.py"))["build"]
        first = os.path.join(self.base, "one", "marooned.pyz")
        second = os.path.join(self.base, "two", "marooned.pyz")
        self.assertEqual(build(first), build(second))
        done = self.run_python("-I", first, "--version")
        self.assertEqual((done.stdout, done.stderr), (f"marooned {__version__}\n", ""))

    def test_demo(self):
        picture = os.path.join(self.base, "demo.svg")
        temp = os.environ["TMPDIR"] = os.path.join(self.base, "temp")
        os.mkdir(temp)
        done = self.run_python(os.path.join(SCRIPTS, "demo.py"), "--svg", picture)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(os.listdir(temp), [], "it has to clean up after itself")
        with open(picture, encoding="utf-8") as file:
            drawn = file.read()
        for text in ("If this machine died right now", "agent/queue +7", "8 branches that already"):
            self.assertIn(text, drawn)
