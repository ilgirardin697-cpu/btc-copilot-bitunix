"""Exercise the actual guard in a new venv whose stdlib lives outside it."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class VirtualEnvironment(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"),"Numerical research requires NumPy")
    def test_external_stdlib_allowed_and_arbitrary_venv_files_denied(self):
        root = next(p for p in Path(__file__).resolve().parents if (p/".git").exists())
        env = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","USERPROFILE","TEMP","TMP") if k in os.environ}
        env.update(PYTHONDONTWRITEBYTECODE="1",OPENBLAS_NUM_THREADS="1")
        with tempfile.TemporaryDirectory(prefix="ig-") as folder:
            folder = Path(folder)
            venv = folder/"venv"
            subprocess.run([sys.executable,"-m","venv","--without-pip","--system-site-packages",str(venv)],
                           env=env,capture_output=True,text=True,check=True)
            python = next((venv/name for name in ("Scripts/python.exe","bin/python.exe","bin/python","bin/python3")
                           if (venv/name).is_file()),None)
            self.assertIsNotNone(python,"The new venv did not create a Python executable")
            data = folder/"data"
            data.mkdir()
            manifest = folder/"source_manifest.json"
            manifest.write_text('{"files":{}}',encoding="utf-8")
            arbitrary = venv/"outside.txt"
            arbitrary.write_text("NOT_AN_ALLOWED_PYTHON_LIBRARY",encoding="ascii")
            code = (
                "import sys,json; from pathlib import Path; sys.path.insert(0,"+repr(str(root))+"); "
                "from "+__package__+".safety import install; "
                "install("+repr(str(data))+","+repr(str(manifest))+"); "
                "import argparse,fractions,numpy; "
                "assert sys.prefix != sys.base_prefix; "
                "assert not Path(argparse.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); "
                "\ntry:\n Path("+repr(str(arbitrary))+").read_bytes()"
                "\nexcept PermissionError as e:\n assert str(e)=='READ_OUTSIDE_ALLOWLIST_DISABLED'"
                "\nelse:\n raise AssertionError('ARBITRARY_VENV_FILE_ALLOWED')"
                "\nprint(json.dumps(dict(stdlib_outside_venv=True,private_file_denied=True,numpy=numpy.__version__)))")
            result = subprocess.run([str(python),"-I","-c",code],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            proof = json.loads(result.stdout)
            self.assertTrue(proof["stdlib_outside_venv"])
            self.assertTrue(proof["private_file_denied"])
