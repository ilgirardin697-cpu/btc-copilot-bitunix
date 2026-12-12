"""Contract tests; synthetic inputs are not market evidence."""
import unittest
try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Numerical research CI requires NumPy") from error

from ....maths import Frame, H, M
from .rsi_paper import check_overlap, profile_series, plan_for_signal, replay_profile


def fixture():
    x = np.arange(400)
    c = 100 + 3*np.sin(x/11) + .01*x
    m = np.column_stack((x*M, c, c+.2, c-.2, c, np.ones(len(x))))
    h = np.asarray([[a[0,0], a[0,1], a[:,2].max(), a[:,3].min(),
                     a[-1,4], a[:,5].sum()] for a in m.reshape(-1,4,6)])
    return h, m


class RSIPaper(unittest.TestCase):
    def test_overlap(self):
        h,m = fixture()
        self.assertEqual(check_overlap(h,m), 100)
        bad=h.copy(); bad[5,4] += .01
        with self.assertRaisesRegex(ValueError,"MISMATCH"):
            check_overlap(bad,m)

    def test_anchor_prefix(self):
        h,_=fixture()
        for length, method in ((27,"SMA"),(27,"ALMA"),(29,"EMA")):
            full=profile_series(h,79,length,method)
            prefix=profile_series(h[:90],79,length,method)
            for a,b in zip(full,prefix):
                np.testing.assert_array_equal(a[:90], b)

    def test_plan_rejects_future_pivot_and_misaligned_frame(self):
        r=dict(available_at=H, record_hash="a"*64)
        h=dict(available_at=H, atr=1.)
        m=dict(available_at=H, known_low=dict(price=90.,known_at=H+M), close=100.)
        with self.assertRaisesRegex(ValueError,"FUTURE"):
            plan_for_signal(r,h,m,1)
        m["known_low"]["known_at"]=H
        self.assertEqual(plan_for_signal(r,h,m,1)["at"],H)
        h["available_at"]+=H
        with self.assertRaisesRegex(ValueError,"ALIGNMENT"):
            plan_for_signal(r,h,m,1)

    def test_replay_closed_hours_and_prefix(self):
        h,m=fixture()
        frames={"1h":Frame(h,"1h",100*H),"15m":Frame(m,"15m",100*H)}
        for length,method in ((27,"SMA"),(27,"ALMA"),(29,"EMA")):
            ledger,broker=replay_profile(frames,80*H,100*H,79,length,method)
            prefix,_=replay_profile(frames,80*H,90*H,79,length,method)
            self.assertEqual(ledger.rows[:len(prefix.rows)],prefix.rows)
            decisions=[r for r in ledger.rows if r["kind"]=="RSI_DECISION"]
            self.assertEqual([r["available_at"] for r in decisions],
                             list(range(81*H,101*H,H)))
            self.assertEqual(len(broker.curve),80)
            for r in ledger.rows:
                if r["kind"]=="SIM_ENTRY":
                    self.assertTrue(r["not_a_real_fill"])
                    self.assertGreaterEqual(r["available_at"],81*H)


if __name__=="__main__":
    unittest.main()
