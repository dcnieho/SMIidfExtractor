"""Compare output of read_idf to that of SMI's own reader, for all IDF files in data/.

Run with: python tests/test_read_idf.py
See smi_reference.cs for how to make the reference (.json) for further IDF files.
"""
import json
import sys
import unittest
import warnings
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
from idf_exporter.reader import _UNITS, IDFError, _parse, read_idf  # noqa: E402

FILES = sorted((HERE / "data").glob("*.idf"))


def flatten(samples):
    out = {}
    for k, v in samples.items():
        if isinstance(v, dict):
            out.update({f"{k}_{k2}": v2 for k2, v2 in v.items()})
        else:
            out[k] = v
    return out


class TestAgainstSMI(unittest.TestCase):
    def check(self, value, ref, name):
        value, ref = np.asarray(value), np.asarray(ref)
        self.assertEqual(value.shape, ref.shape if ref.size else value.shape, name)
        self.assertTrue(np.array_equal(value, ref) if ref.size else not value.size, name)

    def test_files(self):
        self.assertTrue(FILES)
        for file in FILES:
            with self.subTest(file.name), warnings.catch_warnings():
                warnings.simplefilter("error")
                self.compare(read_idf(file), json.loads(file.with_suffix(".json").read_text("utf-8")))

    def compare(self, rec, ref):
        h = ref["header"]
        for k in ("idfVersion", "scrPix", "subject", "description", "sampleInterval",
                  "stimulusPath", "mirrored", "diameterFactor"):
            self.check(rec[k], h[k], k)
        self.assertEqual(str(rec["datetime"]), h["datetime"])
        self.check(rec["geom"]["headDist"], h["headDist"], "headDist")
        self.check(rec["geom"]["scrSz"], h["scrSz"], "scrSz")
        self.assertEqual(list(rec["units"].values()), [_UNITS[u] for u in h["units"]])
        cal = rec["calibration"]
        self.assertEqual(cal["method"], h["calMethod"])
        self.assertEqual(cal["quality"], h["calQuality"])
        if h["idfVersion"] < 9:
            self.assertEqual(cal["points"], h["calPoints"])
        else:
            for k in ("computerName", "osVersion", "iViewVersion"):
                self.assertEqual(rec[k], h[k])
            acq = list(rec["acquisition"].values())
            self.assertEqual(acq[:6], h["filters"])
            self.assertEqual(acq[6], ("unknown", "trial", "message")[h["separatorType"]])
            self.assertEqual(acq[7:], [h["trialCount"], h["needsPlaneFile"]])
            details = np.hstack([cal[k] for k in ("position", "rawL", "rawR", "deviationL", "deviationR")])
            self.check(details.ravel(), h["calDetails"], "calDetails")
            self.check(cal["coeffL"], h["calCoeffL"], "calCoeffL")
            self.check(cal["coeffR"], h["calCoeffR"], "calCoeffR")

        samples = flatten(rec["samples"])
        self.assertEqual(set(samples), set(ref["samples"]))
        for k, v in ref["samples"].items():
            value = samples[k]
            if k == "aux":
                value = value.tolist() if h["idfVersion"] >= 9 else value[:, 0].tolist()
                self.assertEqual(value, v)
            else:
                self.check(value, v, k)
        self.check(rec["msgs"]["timeStamp"], ref["msgs"]["timeStamp"], "timeStamp")
        self.check(rec["msgs"]["setNum"], ref["msgs"]["setNum"], "msg setNum")
        self.assertEqual(rec["msgs"]["msg"], ref["msgs"]["msg"])


class TestDamagedFiles(unittest.TestCase):
    def test_truncated(self):
        # wherever the file is cut off, all complete records should be returned
        for name in ("v9_bino_trig", "v9_remote", "v7_bino_aux_trig"):
            data = (HERE / "data" / f"{name}.idf").read_bytes()
            full = _parse(data)["samples"]["timestamp"]
            last = -1
            for n in range(len(data) - 900, len(data)):
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    t = _parse(data[:n])["samples"]["timestamp"]
                self.assertTrue(np.array_equal(t, full[:len(t)]))
                self.assertGreaterEqual(len(t), last)
                last = len(t)
            self.assertEqual(last, len(full))
            with self.assertWarnsRegex(UserWarning, "middle of a record"):
                _parse(data[:-1])

    def test_unknown_record(self):
        data = (HERE / "data" / "v9_left_aux.idf").read_bytes()
        end = data.rindex(b"E\tsubject 1")
        with self.assertWarnsRegex(UserWarning, "Unknown record"):
            rec = _parse(data[:end] + b"\0" + data[end:])
        self.assertEqual(len(rec["samples"]["timestamp"]), 45)

    def test_not_idf(self):
        for data in (b"", b"abc", b"\x04\0\0\0" + bytes(100), b"\x01\0\0\0" + bytes(100), b"\x09\0\0\0"):
            with self.assertRaises(IDFError):
                _parse(data)


if __name__ == "__main__":
    unittest.main()
