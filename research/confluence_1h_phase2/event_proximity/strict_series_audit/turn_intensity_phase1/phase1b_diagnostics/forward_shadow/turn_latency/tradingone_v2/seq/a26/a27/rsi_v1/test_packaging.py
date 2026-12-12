"""The exported production launcher must not write source bytecode before guards."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class ProductionLaunch(unittest.TestCase):
    def test_isolated_launch_keeps_exported_runtime_inventory_unchanged(self):
        here = Path(__file__).resolve().parent
        root = next(p for p in here.parents if (p/".git").exists())
        rel = here.relative_to(root)
        env = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","USERPROFILE","TEMP","TMP") if k in os.environ}
        with tempfile.TemporaryDirectory(prefix="ip-") as folder:
            target = Path(folder)
            with zipfile.ZipFile(here/"source-bundle.zip") as archive:
                for name in archive.namelist():
                    if not (target/name).resolve().is_relative_to(target.resolve()):
                        raise ValueError("ZIP_PATH")
                    archive.extract(name,target)
            before = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
            command = [sys.executable,"-I",str(target/rel/"launch.py"),"--isolation-check"]
            if os.name == "posix" and os.geteuid() != 0 and os.geteuid() != 10001:
                # The application guard itself is exercised by other tests.
                # A non-container CI user cannot assume the production UID.
                self.skipTest("Production UID drop is verified by Docker build/run")
            result = subprocess.run(command,env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse(any(target.rglob("*.pyc")))
            self.assertEqual(before,{p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()})
            self.assertEqual(set(json.loads(result.stdout)["checks"].values()),{"DENIED_BEFORE_IO"})
