"""Test reading files from SMI's Eye Tracking Glasses, and timing of samples in video.

Run with: python tests/test_read_etg.py
Uses files made here, with the same layout as real ones.
"""
import base64
import gzip
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np
from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
from cryptography.hazmat.primitives.ciphers import Cipher, modes

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from idf_exporter import reader as ri  # noqa: E402

PERIOD = 41.683     # ms
LATENCY = 104.2     # ms


def encrypt(text):
    data = gzip.compress(text.encode("latin-1"))
    n_pad = 8 - len(data) % 8
    enc = Cipher(Blowfish(ri._ETG_KEY), modes.CBC(ri._ETG_IV)).encryptor()
    return ri._ETG_HEADER + base64.b64encode(enc.update(data + bytes([n_pad]) * n_pad) + enc.finalize())


def make_idf(time_us, scene_frame, message=False):
    lines = ["## [iView]", "## Date:\t4.4.2022 10:29:15", "## Sample Rate:\t60", "## Revision:\tr1 a:b",
             "## Subject:\ts1", "## Description:\tOVR", "## Calibration Area:\t1280\t960",
             "## Stimulus Dimension [mm]:\t1280\t960", "## Head Distance [mm]:\t1450", "##"]
    eye = ["Raw X", "Raw Y", "PupRad", "POR X [px]", "POR Y [px]", "GD X", "GD Y", "GD Z", "EBU", "valid"]
    lines.append("\t".join(["Time", "Type", "Trial", *(f"L {c}" for c in eye), "B POR X [px]", "B POR Y [px]",
                            "Frame", "EyeFrame", "SynchronizedDate", "SynchronizedTime", "GrabSceneIndex"]))
    for i, (t, f) in enumerate(zip(time_us, scene_frame)):
        data = ["NAN"] * 9 + ["0"] if i == 1 else ["320.5", "218", "1.93", f"{i}.25", "-7", "0", "0", "1", "-2.5", "1"]
        lines.append("\t".join([str(t), "SMP", "1", *data, f"{i}.5", "3", str(f - 100), str(7000 + i),
                                "2022.04.04", "10:29:15.445", str(f)]))
        if message and i == 1:
            lines.append(f"{t + 5}\tMSG\t1\t# Message: hello")
    return "\n".join(lines) + "\n"


def make_rmf(time_ns, first=100):
    lines = ["## Recording Metadata File", '## FileName="D:\\a=b/x.avi"', "## Desired Codec Framerate=24.000",
             '## Column Format="GrabFrameIndex\tGrabTimestampNanosec\tIsKeyFrame={yES,nO,uNKNOWN)"']
    lines += [f"{first + i}\t{t}\t{'y' if i % 15 == 8 else 'n'}" for i, t in enumerate(time_ns)]
    return "\n".join([*lines, f"## FrameCount={len(time_ns) - 1}"]) + "\n"


def simulate(n_frame=3000, lost_at=(), seed=1):
    """Returns true time of each frame, when each arrived, time of samples and SMI's frame for them."""
    rng = np.random.default_rng(seed)
    number = np.arange(n_frame) + sum((np.arange(n_frame) >= f).astype(int) for f in lost_at)
    true = 5e5 + number * PERIOD
    # arrival times are in steps of about 16 ms, and sometimes frames get stuck
    arrive = np.ceil((true + rng.uniform(-8, 8, n_frame)) / 16) * 16 + rng.normal(0, .2, n_frame)
    arrive[rng.random(n_frame) < .01] += 45
    arrive = np.maximum.accumulate(arrive + np.arange(n_frame) * 1e-3)
    sample = np.arange(true[0], true[-1] - 200, 16.637)
    smi = np.searchsorted(arrive, sample, "right") - 1 + 3
    return true, arrive, sample, smi


class TestRead(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, text):
        (self.dir / name).write_bytes(encrypt(text))
        return self.dir / name

    def test_idf(self):
        rec = ri.read_idf(self.write("a.idf", make_idf([10**10, 10**10 + 16637, 10**10 + 33274], [102, 102, 103], True)))
        s = rec["samples"]
        self.assertEqual(rec["idfVersion"], 10)
        self.assertEqual((rec["subject"], rec["iViewVersion"], rec["fs"]), ("s1", "r1 a:b", 60))
        self.assertEqual(rec["scrPix"].tolist(), [1280, 960])
        self.assertEqual(s["timestamp"].tolist(), [10**10, 10**10 + 16637, 10**10 + 33274])
        self.assertEqual(s["L"]["gaze"][[0, 2]].tolist(), [[0.25, -7], [2.25, -7]])
        self.assertTrue(np.isnan(s["L"]["gaze"][1]).all())
        self.assertEqual(s["L"]["valid"].tolist(), [True, False, True])
        self.assertEqual(s["L"]["pupRadius"].shape, (3,))
        self.assertNotIn("R", s)
        self.assertEqual(s["B"]["gaze"][:, 0].tolist(), [.5, 1.5, 2.5])
        self.assertEqual(s["sceneFrame"].tolist(), [102, 102, 103])
        self.assertEqual(str(s["syncTime"][0]), "2022-04-04T10:29:15.445")
        self.assertEqual(list(s["other"]), ["L EBU"])
        self.assertEqual(rec["msgs"]["msg"], ["hello"])
        self.assertEqual(rec["msgs"]["timeStamp"].tolist(), [10**10 + 16642])

    def test_rmf(self):
        text = make_rmf([1234567890123456789, 1234567890123456790])
        file = self.write("a.avi.rmf", text)
        rmf = ri.read_rmf(file)
        # must be exact, does not fit in a double
        self.assertEqual(rmf["GrabTimestampNanosec"].tolist(), [1234567890123456789, 1234567890123456790])
        self.assertEqual(rmf["GrabFrameIndex"].tolist(), [100, 101])
        self.assertEqual(rmf["IsKeyFrame"].tolist(), [False, False])
        self.assertEqual(rmf["header"]["FileName"], "D:\\a=b/x.avi")
        self.assertEqual(rmf["header"]["FrameCount"], 1)
        out = self.dir / "a.txt"
        ri.export_rmf(file, out)
        self.assertEqual(out.read_bytes(), text.encode())
        with self.assertRaises(FileExistsError):
            ri.export_rmf(file, out)

    def test_damaged(self):
        data = encrypt(make_idf(range(10**6, 10**6 + 500), range(100, 600)))
        n_full = 500
        with self.assertWarnsRegex(UserWarning, "cut off"):
            t = ri._parse(data[:-200])["samples"]["timestamp"]
        self.assertTrue(0 < len(t) < n_full)
        self.assertEqual(t.tolist(), list(range(10**6, 10**6 + len(t))))
        for bad in (data[:300] + b"!" + data[300:], data[:16], data[:16] + base64.b64encode(bytes(800))):
            with self.assertRaises(ri.IDFError), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ri._parse(bad)
        file = self.dir / "b.rmf"
        file.write_bytes(b"\x09\0\0\0")
        with self.assertRaises(ri.IDFError):
            ri.read_rmf(file)

    def test_export_synced(self):
        _, arrive, sample, smi = simulate(300)
        idf = self.write("1-1-recording.idf", make_idf(np.round(sample * 1e3).astype(int), smi + 100))
        self.write("1-1-recording.avi.rmf", make_rmf(np.round(arrive * 1e6).astype(int)))
        sync = ri.export_synced(idf, self.dir / "o.tsv")
        lines = (self.dir / "o.tsv").read_text().splitlines()
        self.assertEqual(len(lines), len(sample) + 1)
        first = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
        self.assertEqual(first["timestamp_us"], str(round(sample[0] * 1e3)))
        self.assertAlmostEqual(float(first["video_time_s"]), sync["videoTime"][0], 5)
        self.assertEqual(first["L_pupil_diameter_mm"], "3.86")
        self.assertEqual(sync["firstKeyFrame"], 8)


class TestSync(unittest.TestCase):
    def sync(self, arrive, sample, smi, keep=slice(None), **kwargs):
        rec = {"samples": {"timestamp": np.round(sample * 1e3).astype(np.uint64), "sceneFrame": smi + 100}}
        scene = {"header": {"Desired Codec Framerate": 24.}, "GrabFrameIndex": np.arange(len(arrive)) + 100,
                 "GrabTimestampNanosec": np.round(arrive * 1e6).astype(np.int64),
                 "IsKeyFrame": np.arange(len(arrive)) % 15 == 8}
        scene.update({k: scene[k][keep] for k in ("GrabFrameIndex", "GrabTimestampNanosec", "IsKeyFrame")})
        return ri.sync_to_video(rec, scene, **kwargs)

    def test_clock(self):
        for lost_at in ((), (700,), (400, 410, 1500, 2500)):
            for seed in range(3):
                with self.subTest(lost_at=lost_at, seed=seed):
                    true, arrive, sample, smi = simulate(lost_at=lost_at, seed=seed)
                    out = self.sync(arrive, sample, smi)
                    self.assertAlmostEqual(out["framePeriod"], PERIOD, delta=.002)
                    self.assertAlmostEqual(out["latency"], 2.5 * PERIOD, delta=2)
                    # all frames should have a constant offset from the truth, except those
                    # within a few of a lost frame, as jitter hides which one was lost
                    err = out["frameClock"] - true
                    err -= np.median(err)
                    near = np.zeros(len(true), bool)
                    for f in lost_at:
                        near[max(f - 15, 0):f + 15] = True
                    self.assertLess(np.abs(err[~near]).max(), 2)
                    self.assertEqual(len(out["lostBefore"]), len(lost_at))

    def test_video_time(self):
        true, arrive, sample, smi = simulate()
        out = self.sync(arrive, sample, smi, latency=LATENCY)
        ok = out["frame"] >= 0
        # frame shown at videoTime is the reported one, and the closest one in time
        self.assertTrue(np.array_equal(np.floor(out["videoTime"][ok] * 24).astype(int), out["frame"][ok]))
        self.assertTrue(np.array_equal(np.floor(out["framePos"][ok] + .5).astype(int), out["frame"][ok]))
        dist = np.abs(out["frameClock"][out["frame"][ok]] - sample[ok] - LATENCY)
        self.assertLessEqual(dist.max(), out["framePeriod"] / 2 + .01)
        # samples are evenly spaced in time, so should also be in the video
        step = np.diff(out["videoTime"]) * 1e3
        self.assertLess(np.ptp(step), .01)

    def test_outside_video(self):
        true, arrive, _, _ = simulate(500)
        sample = np.array([true[0] - 1000, true[100], true[-1] + 1000])
        out = self.sync(arrive, sample, np.array([-20, 103, 520]))
        self.assertEqual((out["frame"] < 0).tolist(), [True, False, True])
        self.assertEqual((out["smiFrame"] < 0).tolist(), [True, False, True])
        self.assertLess(out["videoTime"][0], 0)
        self.assertGreater(out["videoTime"][2], 500 / 24)

    def test_missing_numbers(self):
        # frames that were numbered, but are not in the video
        true, arrive, sample, smi = simulate()
        keep = np.ones(len(arrive), bool)
        keep[[50, 1000, 1001, 1002, 2990]] = False
        full = self.sync(arrive, sample, smi)
        out = self.sync(arrive, sample, smi, keep)
        numbers = np.flatnonzero(keep)
        self.assertEqual(out["lostBefore"].tolist(), [50, 999, 2986])
        self.assertAlmostEqual(out["latency"], full["latency"], delta=.2)
        self.assertLess(np.abs(out["frameClock"] - full["frameClock"][keep]).max(), .2)
        self.assertTrue(np.array_equal(out["smiFrame"] >= 0, keep[smi]))
        ok = out["smiFrame"] >= 0
        self.assertTrue(np.array_equal(numbers[out["smiFrame"][ok]], smi[ok]))
        ok = (out["frame"] >= 0) & keep[full["frame"]]
        self.assertGreater((numbers[out["frame"][ok]] == full["frame"][ok]).mean(), .98)
        with self.assertRaisesRegex(ValueError, "do not increase"):
            self.sync(arrive, sample, smi, np.arange(len(arrive))[::-1])

    def test_smi_delay(self):
        _, arrive, sample, smi = simulate()
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            for delay in (2, 3):
                out = self.sync(arrive, sample, smi - 3 + delay)
                self.assertEqual(out["smiDelay"], delay)
                self.assertAlmostEqual(out["latency"], (delay - .5) * PERIOD, delta=2)
            # direct gaze mode: no warning if user provides latency
            self.assertEqual(self.sync(arrive, sample, smi - 3, latency=LATENCY)["smiDelay"], 0)
        with self.assertWarnsRegex(UserWarning, "direct gaze"):
            self.sync(arrive, sample, smi - 3)

    def test_wrong_files(self):
        _, arrive, sample, smi = simulate(500)
        with self.assertRaisesRegex(ValueError, "same recording"):
            self.sync(arrive, sample, smi + 10000)
        with self.assertRaisesRegex(ValueError, "scene video"):
            ri.sync_to_video({"samples": {"sceneFrame": smi}}, {"header": {}})


if __name__ == "__main__":
    unittest.main()
