"""Historical continuation preserves the sealed prefix without changing the model."""
from copy import deepcopy
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Historical continuation dependencies are installed and required by the paper CI") from error
from . import test_pilot as fx
from . import extend
from .build import ROOT
from ..rsi_v0 import rsi_paper
from ..rsi_v0.rsi_stream import export_account


class Continuation(unittest.TestCase):
    def test_exact_checkpoint_resume_equals_uninterrupted_original_model(self):
        h,m = fx.arrays(100)
        old = {"1h":fx.Frame(h[:90],"1h",90*fx.H),"15m":fx.Frame(m[:360],"15m",90*fx.H)}
        full = {"1h":fx.Frame(h,"1h",100*fx.H),"15m":fx.Frame(m,"15m",100*fx.H)}
        def fixed(bars,anchor,length,method):
            values,thresholds,signs = fx.force_cross(bars,anchor,length,method)
            signs[:] = 0
            for index in (82,88,95):
                if index < len(signs):
                    signs[index] = 1
            return values,thresholds,signs
        with patch.object(rsi_paper,"profile_series",side_effect=fixed):
            log,broker = rsi_paper.replay_profile(old,80*fx.H,90*fx.H,79,27,"ALMA")
            frozen = export_account(log,broker)
            prefix = deepcopy(log.rows)
            continued,resumed = extend.continue_profile(full,80*fx.H,100*fx.H,79,27,"ALMA",frozen,prefix)
            direct,uninterrupted = rsi_paper.replay_profile(full,80*fx.H,100*fx.H,79,27,"ALMA")
        self.assertEqual(continued.rows,direct.rows)
        self.assertEqual(resumed.summary(),uninterrupted.summary())
        self.assertEqual(continued.rows[:len(prefix)],prefix)
        self.assertEqual(frozen["ledger"],prefix)

    def test_corrupt_frozen_prefix_is_rejected(self):
        h,m = fx.arrays(100)
        frames = {"1h":fx.Frame(h,"1h",100*fx.H),"15m":fx.Frame(m,"15m",100*fx.H)}
        log,broker = rsi_paper.replay_profile(frames,80*fx.H,100*fx.H,79,27,"ALMA")
        account = export_account(log,broker)
        with self.assertRaisesRegex(ValueError,"ORIGINAL_CHECKPOINT_PREFIX"):
            extend.continue_profile(frames,80*fx.H,101*fx.H,79,27,"ALMA",account,[])

    def test_exported_original_initializer_matches_git_bytes_across_crlf_checkout(self):
        original = ROOT/"research/__init__.py"
        expected = subprocess.check_output(["git","-c","safe.directory="+str(ROOT),"show","HEAD:research/__init__.py"],cwd=ROOT)
        self.assertEqual(original.read_bytes().replace(b"\r\n",b"\n"),expected)
