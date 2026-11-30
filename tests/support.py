"""Shared helpers for the tests: build app folders in a temporary directory."""

import json
import os
import tempfile
import unittest

from corkboard import db

db.SYNCHRONOUS = "OFF"  # tests assert nothing about surviving power loss


def write_app(apps_dir, name, manifest, files=None):
    """Create apps_dir/name with an app.json and the given www/ files."""
    app_dir = os.path.join(apps_dir, name)
    os.makedirs(os.path.join(app_dir, "www"), exist_ok=True)
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        with open(os.path.join(app_dir, "app.json"), "w", encoding="utf-8") as handle:
            handle.write(text)
    for rel, content in (files or {"index.html": "<h1>hello</h1>"}).items():
        path = os.path.join(app_dir, "www", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        with open(path, mode) as handle:
            handle.write(content)
    return app_dir


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.apps = os.path.join(self.root, "apps")
        self.data = os.path.join(self.root, "data")
        os.makedirs(self.apps)
        os.makedirs(self.data)
