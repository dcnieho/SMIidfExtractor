"""Compare output of read_idf to that of SMI's own reader, for all IDF files in data/,
and that of export_idf to that of SMI's IDF Converter.

Run with: python tests/test_read_idf.py
See smi_reference.cs for how to make the reference (.json) for further IDF files. The
.txt files are made with: IDFConverter.exe <file.idf> --output-file=<file.txt>
In its ConverterSettings/settings.xml, postCommaDigits is 4 and triggerHexa is false.
"""
import json
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
from idf_exporter.reader import (_UNITS, IDFError, _export_header, _parse, _round_like_smi,  # noqa: E402
                                 export_idf, read_idf)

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


class TestExport(unittest.TestCase):
    def export(self, file, **kwargs):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out.txt"
            export_idf(file, out, **kwargs)
            with self.assertRaises(FileExistsError):
                export_idf(file, out)
            return out.read_bytes().decode("utf-8")

    def lines(self, text):
        # SMI adds spaces to some lines
        lines = [line.rstrip(" ") if line.startswith("##") else line for line in text.splitlines()]
        for i, line in enumerate(lines):
            if line.startswith(("## Converted from:", "## Version:")):
                lines[i] = line.partition("\t")[0]
            elif "\tMSG\t" in line:
                # SMI does not always use the trial number that is in the file for messages
                time, kind, _, msg = line.split("\t", 3)
                lines[i] = f"{time} {kind} {msg}"
        return lines

    def test_files(self):
        self.assertTrue(FILES)
        for file in FILES:
            with self.subTest(file.name):
                text = self.export(file)
                self.assertEqual(text.count("\r\n"), text.count("\n"))
                self.assertEqual(self.lines(text), self.lines(file.with_suffix(".txt").read_text("utf-8")))

    def test_decimals(self):
        text = self.export(HERE / "data" / "v9_right.idf", decimals=2)
        self.assertIn("4294927295\tSMP\t1\t999.47\t1368.32\t689.90\t1058.20\t934.23\t", text)

    def test_rounding(self):
        # what SMI's converter makes of these
        values = [.125, -.125, 1.005, 2.675, .00001, -.00001, -.00499, -.0049999999999,
                  123456789.12345678, 1e17, .5, 1e15 + .3]
        expected = ["0.13", "-0.13", "1.01", "2.68", "0.00", "0.00", "0.00", "0.00", "123456789.12",
                    "100000000000000000.00", "0.50", "1000000000000000.00"]
        self.assertEqual([f"{x:.2f}" for x in _round_like_smi(np.array(values), 2)], expected)

    def test_not_finite(self):
        data = bytearray((HERE / "data" / "v9_right.idf").read_bytes())
        first = _parse(bytes(data))["samples"]["R"]["rawPup"][0].tobytes()
        i = data.index(first)
        data[i:i + 16] = np.array([np.nan, -np.inf]).tobytes()
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "a.idf"
            file.write_bytes(data)
            self.assertIn("\tSMP\t1\tNaN\t-\u221e\t689.9", self.export(file))

    def test_messages(self):
        # messages are put in order of time, also if they are elsewhere in the file. None are lost
        rec = read_idf(HERE / "data" / "v7_left.idf")
        time = rec["samples"]["timestamp"]
        rec["msgs"] = {"timeStamp": np.array([time[0] - 5, time[3] + 1, time[3] + 2, time[-1] + 9], np.uint64),
                       "setNum": np.ones(4, np.uint32), "msg": list("abcd")}
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out.txt"
            with mock.patch("idf_exporter.reader._parse", return_value=rec):
                export_idf(HERE / "data" / "v7_left.idf", out)
            rows = [line.split("\t") for line in out.read_text("utf-8").splitlines() if line[0] != "#"][1:]
        self.assertEqual(len(rows), 45 + 4)
        self.assertEqual([i for i, row in enumerate(rows) if row[1] == "MSG"], [0, 5, 6, 48])
        self.assertEqual([int(row[0]) for row in rows], sorted(int(row[0]) for row in rows))

    def test_header(self):
        rec = read_idf(HERE / "data" / "v9_right.idf")
        rec["subject"] = ""
        for mirrored, expected in (([0, 0], "none"), ([0, 1], "y"), ([1, 1], "x\ty")):
            rec["mirrored"] = np.array(mirrored) != 0
            header = list(_export_header(rec, "folder/name.idf"))
            self.assertIn(f"Reversed:\t{expected}", header)
            self.assertIn("Subject:\tname", header)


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
