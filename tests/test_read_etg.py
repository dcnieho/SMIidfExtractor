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


def make_timestamp_xml(time_ns, first=100, kind="scene"):
    lines = ['<?xml version="1.0" encoding="iso-8859-1"?>', '<Server VersionString="2013 (CPU=core2),  revision 9" />',
             '<MetaDataBegin FileName="D:\\a=b c/x.avi" codec="CODEC_ID_H264" FrameWidth=960 FrameHeight=720 '
             'DesiredFramerate=24.000 CodecBitrate=10000000 />']
    for i, t in enumerate(time_ns):
        if kind == "sound":
            lines.append(f"\t<Frame InFileIndex={i} WaveChunkByteSize=2048 GrabTimestampNanosec={t} "
                         f"AudioFrameIndex={50 + i} VideoFrameIndex={first + i} KeyFrame=no />")
        else:
            key = "unknown" if kind == "eye" else "yes" if i % 15 == 8 else "no"
            lines.append(f"\t<Frame AviIndex={i} GrabIndex={first + i} GrabTimestampNanosec={t} "
                         f"AssociatedGrabSceneIndex={first + i} KeyFrame={key} />")
    return "\n".join([*lines, f'<MetaDataEnd FileName="D:\\a=b c/x.avi" FrameCount={len(time_ns) - 1} />']) + "\n"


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
        idf = make_idf([10**10, 10**10 + 16637, 10**10 + 33274], [102, 102, 103], True)
        rec = ri.read_idf(self.write("a.idf", idf))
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

    def test_timestamp_xml(self):
        time = [1234567890123456789 + i for i in range(10)]
        file = self.write("a.avi.timestamp.xml", make_timestamp_xml(time))
        out = ri.read_timestamp_xml(file)
        # same as .rmf file
        rmf = ri.read_rmf(self.write("b.avi.rmf", make_rmf(time)))
        for name in ("GrabFrameIndex", "GrabTimestampNanosec", "IsKeyFrame"):
            self.assertEqual(out[name].tolist(), rmf[name].tolist())
            self.assertEqual(out[name].dtype, rmf[name].dtype)
        for name in ("Desired Codec Framerate", "FrameCount"):
            self.assertEqual(out["header"][name], rmf["header"][name])
        self.assertEqual(out["header"]["FileName"], "D:\\a=b c/x.avi")
        self.assertEqual(out["header"]["Frame Width"], 960)

        self.assertEqual(list(ri.read_timestamp_xml(self.write("c.xml", make_timestamp_xml(time, kind="eye")))),
                         ["header", "GrabFrameIndex", "GrabTimestampNanosec", "AssociatedSceneGrabFrameIndex"])
        self.assertEqual(list(ri.read_timestamp_xml(self.write("d.xml", make_timestamp_xml(time, kind="sound")))),
                         ["header", "WaveChunkByteSize", "GrabTimestampNanosec", "DaVinciAudioFrameIndex",
                          "AssociatedSceneGrabFrameIndex"])
        with self.assertRaisesRegex(ri.IDFError, "Not a .timestamp.xml"):
            ri.read_timestamp_xml(self.dir / "b.avi.rmf")
        with self.assertRaisesRegex(ri.IDFError, "Not an .rmf"):
            ri.read_rmf(file)

    def test_read_timestamps(self):
        video = self.dir / "a.avi"
        self.assertIsNone(ri.read_timestamps(video))
        xml = self.write("a.avi.timestamp.xml", make_timestamp_xml([1, 2, 3]))
        self.assertEqual(ri.read_timestamps(video)["GrabTimestampNanosec"].tolist(), [1, 2, 3])
        rmf = self.write("a.avi.rmf", make_rmf([4, 5]))
        self.assertEqual(ri.read_timestamps(str(video))["GrabTimestampNanosec"].tolist(), [4, 5])
        self.assertEqual(len(ri.read_timestamps(xml)["IsKeyFrame"]), 3)
        self.assertEqual(len(ri.read_timestamps(rmf)["IsKeyFrame"]), 2)
        with self.assertRaises(FileNotFoundError):
            ri.read_timestamps(self.dir / "b.avi.rmf")

    def test_export(self):
        # text should be exactly that in the file
        time = [10**9, 2 * 10**9]
        files = {"a.avi.rmf": make_rmf(time), "b.avi.timestamp.xml": make_timestamp_xml(time),
                 "a.idf": make_idf([10**6, 10**6 + 16637], [102, 102], True)}
        files = {self.write(name, text): text for name, text in files.items()}
        rmf, xml, idf = files
        out = rmf.with_name("out.txt")
        for func, file, source in ((ri.export_rmf, rmf, rmf), (ri.export_timestamp_xml, xml, xml),
                                   (ri.export_idf, idf, idf), (ri.export_timestamps, rmf, rmf),
                                   (ri.export_timestamps, xml, xml),
                                   (ri.export_timestamps, rmf.with_name("a.avi"), rmf),
                                   (ri.export_timestamps, rmf.with_name("b.avi"), xml)):
            func(file, out, overwrite=True)
            self.assertEqual(out.read_bytes(), files[source].encode("latin-1"))
            with self.assertRaises(FileExistsError):
                func(file, out)
        with self.assertRaisesRegex(FileNotFoundError, "c.avi"):
            ri.export_timestamps(rmf.with_name("c.avi"), out, overwrite=True)

    def test_scene_camera(self):
        text = "\n".join("## " + line for line in (
            "[MiiSimulation]", "SceneCamWidth:\t1280", "SceneCamHeight:\t960", "SceneCamFOV:\t60",
            "SceneCamPos:\t0\t10.5\t12.5", "SceneCamOrX:\t10", "SceneCamOrY:\t0", "SceneCamOrZ:\t0",
            "SceneCamSensorOffsetX:\t-8", "SceneCamSensorOffsetY:\t4", "SceneCamRadialDistortion:\t.1\t.2\t.3",
            "SceneCamTangentialDistortion:\t.4\t.5", "DeviceSerialNumber:\tETG-1", "", "[Other]", "a:\t1"))
        file = self.dir / "codec1.bin"
        file.write_text(text)
        cam = ri.read_scene_camera(file)
        self.assertEqual(cam["serialNumber"], "ETG-1")
        self.assertEqual(cam["resolution"].tolist(), [1280, 960])
        self.assertEqual(cam["distCoeff"].tolist(), [.1, .2, .4, .5, .3])
        f = 640 / np.tan(np.radians(30))
        np.testing.assert_allclose(cam["cameraMatrix"], [[f, 0, 632], [0, f, 484], [0, 0, 1]])
        # a point straight in front of the camera, that looks 10 deg down, and one to its right and one below it.
        # The glasses have x to the left and y up
        angle = np.radians(10)
        forward, down = np.array([0, -np.sin(angle), np.cos(angle)]), np.array([0, -np.cos(angle), -np.sin(angle)])
        points = np.array([0, 10.5, 12.5]) + 100 * np.array([forward, forward + [-1, 0, 0], forward + down])
        np.testing.assert_allclose(points @ cam["rotation"].T + cam["position"],
                                   [[0, 0, 100], [100, 0, 100], [0, 100, 100]], atol=1e-9)

        # smaller video
        with self.assertWarnsRegex(UserWarning, "960x720.*1280x960.*scaled"):
            small = ri.read_scene_camera(file, (960, 720))
        np.testing.assert_allclose(small["cameraMatrix"], cam["cameraMatrix"] * [[.75], [.75], [1]])
        for name in ("rotation", "position", "distCoeff", "FOV"):
            np.testing.assert_array_equal(small[name], cam[name])
        with self.assertRaisesRegex(ValueError, "aspect ratio"):
            ri.read_scene_camera(file, (1280, 720))
        file.write_text(text.replace("SceneCamFOV", "x"))
        with self.assertRaisesRegex(ri.IDFError, "SceneCamFOV"):
            ri.read_scene_camera(file)

    def test_zero_is_missing(self):
        text = make_idf([10**6, 10**6 + 1, 10**6 + 2], [102, 102, 103])
        # pupil not found, although the eye is valid
        text = text.replace("320.5\t218\t1.93\t0.25", "0.00\t0.00\t0.00\t0.25")
        # no gaze for third sample. x or y alone can be 0
        for old, new in (("2.25\t-7", "0.00\t0.00"), ("0.5\t3\t", "0\t3\t"), ("2.5\t3\t", "0.00\t0.00\t")):
            text = text.replace(old, new)
        s = ri.read_idf(self.write("a.idf", text))["samples"]
        for name in ("rawPup", "pupRadius"):
            self.assertEqual(np.isnan(s["L"][name].reshape(3, -1)).all(1).tolist(), [True, True, False])
        self.assertEqual(np.isnan(s["L"]["gaze"]).all(1).tolist(), [False, True, True])
        self.assertEqual(s["B"]["gaze"][:2].tolist(), [[0, 3], [1.5, 3]])
        self.assertTrue(np.isnan(s["B"]["gaze"][2]).all())
        self.assertEqual(s["L"]["gazeVec"][0].tolist(), [0, 0, 1])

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

    def test_export_synced_gaze(self):
        _, arrive, sample, smi = simulate(300)
        idf = self.write("1-1-recording.idf", make_idf(np.round(sample * 1e3).astype(int), smi + 100))
        self.write("1-1-recording.avi.rmf", make_rmf(np.round(arrive * 1e6).astype(int)))
        sync = ri.export_synced_gaze(idf, self.dir / "o.tsv")
        lines = (self.dir / "o.tsv").read_text().splitlines()
        self.assertEqual(len(lines), len(sample) + 1)
        first = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
        self.assertEqual(first["timestamp_us"], str(round(sample[0] * 1e3)))
        self.assertAlmostEqual(float(first["video_time_s"]), sync["videoTime"][0], 5)
        self.assertEqual(first["L_pupil_diameter_mm"], "3.86")
        self.assertEqual(sync["firstKeyFrame"], 8)

        # same with the other kind of file
        (self.dir / "1-1-recording.avi.rmf").unlink()
        self.write("1-1-recording.avi.timestamp.xml", make_timestamp_xml(np.round(arrive * 1e6).astype(int)))
        ri.export_synced_gaze(idf, self.dir / "o2.tsv")
        self.assertEqual((self.dir / "o2.tsv").read_text(), (self.dir / "o.tsv").read_text())

        # and without
        (self.dir / "1-1-recording.avi.timestamp.xml").unlink()
        with self.assertWarnsRegex(UserWarning, "no file with the times"):
            out = ri.export_synced_gaze(idf, self.dir / "o3.tsv")
        self.assertIsNone(out["firstKeyFrame"])
        self.assertLess(np.abs(out["framePos"] - sync["framePos"]).max(), .15)


class TestSync(unittest.TestCase):
    def sync(self, arrive, sample, smi, keep=slice(None), **kwargs):
        rec = {"samples": {"timestamp": np.round(sample * 1e3).astype(np.uint64), "sceneFrame": smi + 100}}
        scene = {"header": {"Desired Codec Framerate": 24.}, "GrabFrameIndex": np.arange(len(arrive)) + 100,
                 "GrabTimestampNanosec": np.round(arrive * 1e6).astype(np.int64),
                 "IsKeyFrame": np.arange(len(arrive)) % 15 == 8}
        scene.update({k: scene[k][keep] for k in ("GrabFrameIndex", "GrabTimestampNanosec", "IsKeyFrame")})
        return ri.sync_gaze_to_video(rec, scene, **kwargs)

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
            # no warning if user provides latency
            self.assertEqual(self.sync(arrive, sample, smi - 3, latency=LATENCY)["smiDelay"], 0)
        # delay not corrected by SMI's software
        with self.assertWarnsRegex(UserWarning, "adding 2 frames.*may still be"):
            out = self.sync(arrive, sample, smi - 3)
        self.assertEqual(out["smiDelay"], 0)
        self.assertAlmostEqual(out["latency"], 1.5 * PERIOD, delta=2)

    def test_without_scene_file(self):
        for lost_at in ((), (400, 410, 1500, 2500)):
            for delay in (0, 2, 3):
                with self.subTest(lost_at=lost_at, delay=delay), warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    _, arrive, sample, smi = simulate(lost_at=lost_at)
                    smi = smi - 3 + delay
                    sample = np.r_[arrive[0] - 1, sample]
                    # frame before the video is 0 if SMI adds no frames, else first frame of the video is
                    smi = np.r_[delay - 1, smi]
                    full = self.sync(arrive, sample, smi)
                    n_warn = len(caught)
                    samples = {"timestamp": np.round(sample * 1e3).astype(np.uint64), "frame": smi + (delay == 0)}
                    out = ri.sync_gaze_to_video({"samples": samples})
                    messages = [str(w.message) for w in caught[n_warn:]]
                    self.assertRegex(messages[0], "one frame too early or late")
                    self.assertEqual(len(messages), 2 if delay == 0 else 1)
                    self.assertEqual((out["smiDelay"], out["frameRate"]), (0 if delay == 0 else None, 24))
                    self.assertAlmostEqual(out["framePeriod"], PERIOD, delta=.002)
                    self.assertEqual(len(out["lostBefore"]), len(lost_at))
                    error = np.abs(out["framePos"] - full["framePos"])
                    self.assertLess(np.percentile(error, 95), .05)
                    if delay == 0:
                        self.assertAlmostEqual(ri.sync_gaze_to_video({"samples": samples}, latency=50)["latency"], 50)
                    else:
                        with self.assertRaisesRegex(ValueError, "Cannot use latency"):
                            ri.sync_gaze_to_video({"samples": samples}, latency=50)

    def test_without_scene_file_frame_rate(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for period, fps in ((33.305, 30), (50, None)):
                time = np.arange(0, 20000, 16.637)
                samples = {"timestamp": np.round(time * 1e3).astype(np.uint64), "frame": (time // period).astype(int)}
                if fps is None:
                    with self.assertRaisesRegex(ValueError, "20.00 Hz"):
                        ri.sync_gaze_to_video({"samples": samples})
                else:
                    self.assertEqual(ri.sync_gaze_to_video({"samples": samples})["frameRate"], fps)
        with self.assertRaisesRegex(ValueError, "Too few"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ri.sync_gaze_to_video({"samples": {"timestamp": np.array([1, 2], np.uint64), "frame": np.array([2, 2])}})

    def test_wrong_files(self):
        _, arrive, sample, smi = simulate(500)
        with self.assertRaisesRegex(ValueError, "same recording"):
            self.sync(arrive, sample, smi + 10000)
        with self.assertRaisesRegex(ValueError, "scene video"):
            ri.sync_gaze_to_video({"samples": {"sceneFrame": smi}}, {"header": {}})


if __name__ == "__main__":
    unittest.main()
