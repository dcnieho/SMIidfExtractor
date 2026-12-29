"""Read SMI data files (.idf): iView X format versions 7, 8 and 9, and the
encrypted files of SMI's Eye Tracking Glasses (ETG).

    from idf_exporter import read_idf
    recording = read_idf("file.idf")

For ETG recordings, there are also functions to read the .rmf or .timestamp.xml files
that go with the videos, to export the encrypted files to text, and to express the
time of gaze samples in time of the scene video:

    read_timestamps("1-1-recording.avi")
    export_rmf("1-1-recording.avi.rmf", "1-1-recording.avi.rmf.txt")
    sync_to_video(read_idf("1-1-recording.idf"), read_timestamps("1-1-recording.avi"))
    export_synced("1-1-recording.idf", "1-1-synced.tsv")

or from the command line:

    python -m idf_exporter text -o outdir *.rmf *.idf
    python -m idf_exporter sync -o outdir *-recording.idf

For iView X files, the output of read_idf has the same contents and names as that of
readIDF.m, as nested dicts:

    idfVersion, datetime (datetime.datetime), scrPix [w h], subject, description,
    computerName, osVersion, iViewVersion, fs (Hz), sampleInterval (microseconds),
    stimulusPath, columns
    geom            headDist (mm), scrSz [w h] (mm)
    mirrored        [horizontal vertical]
    units           unit of each kind of data in the file
    diameterFactor  scale factor for pupil diameter given in the file. It is NOT
                    applied: pupil diameters are returned as stored
    calibration     method, quality and, depending on version, points (v7, v8) or
                    position, raw data, deviation per calibration point and
                    coefficients (v9)
    acquisition     filter settings and trial separation info (v9 only)
    msgs            timeStamp (uint64, microseconds), msg (list of str), setNum
    samples         numpy arrays with one row per sample:
        timestamp (uint64, microseconds), setNum (trial number), quality, latency,
        validity [L R] (v9), pupConf (v9)
        L and/or R, dicts with data per eye:
            rawPup [x y], pupDiam [x y], rawCR1, rawCR2, ... [x y], gaze [x y],
            plane, mappedDiam (v9), eyePos [x y z], gazeVec [x y z]
        headPos [x y z], headOri [a b c], aux (array of str), trigger

Keys for data that are not in the file are absent (strings: empty).

For ETG files the same names are used where the data are the same. Differences:
    idfVersion is 10 (what BeGaze calls it), header has all header fields as text
    samples.L and samples.R further have pupRadius (mm), pupConf, valid,
    corneaCenter and pupCenter [x y z], and rawCR1 to rawCR6. Zeros in the latter
    mean that the reflection was not found
    samples.B has gaze [x y] for both eyes together
    samples.frame, eyeFrame, sceneFrame: frame numbers, see readme.md
    samples.syncTime (datetime64, not in all files): time of day
    samples.other: all further columns, by their name in the file
    msgs.setNum is the trial number
Missing data are NaN.

The file formats are described in readme.md.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import re
import struct
import sys
import warnings
import zlib
from datetime import datetime, timedelta
from os import PathLike
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["IDFError", "export_rmf", "export_synced", "read_idf", "read_rmf", "read_timestamp_xml",
           "read_timestamps", "sync_to_video"]

_SUPPORTED_VERSIONS = (7, 8, 9)
_UNITS = ("px", "mm", "px^2", "mm^2", "deg")
_UNIT_NAMES = ("eyeX", "eyeY", "diameterX", "diameterY",
               "gazeX", "gazeY", "headPosition", "headOrientation")
_SEPARATORS = ("unknown", "trial", "message")


# ETG files: this header, then Base64(Blowfish-CBC(gzip(text))). The key and IV are
# fixed, they are defaults in SMI's iView NG library, see readme.md
_ETG_HEADER = b"\x01" + bytes(15)
_ETG_KEY = bytes.fromhex("1b0a4c3b2a19084a3928170648372615")
_ETG_IV = bytes.fromhex("4a102d4a102d4a10")

# name in output: columns in file, without the L or R they start with
_ETG_EYE_COLUMNS = {
    "rawPup": ("Raw X", "Raw Y"),
    "pupDiam": ("Dia X [px]", "Dia Y [px]"),
    "pupRadius": ("PupRad",),
    "pupConf": ("PupCfd",),
    **{f"rawCR{i}": (f"CR{i} X", f"CR{i} Y") for i in range(1, 7)},
    "gaze": ("POR X [px]", "POR Y [px]"),
    "eyePos": ("GBP X", "GBP Y", "GBP Z"),
    "gazeVec": ("GD X", "GD Y", "GD Z"),
    "corneaCenter": ("CCx", "CCy", "CCz"),
    "pupCenter": ("PCx", "PCy", "PCz"),
    "valid": ("valid",),
}
_ETG_FRAME_COLUMNS = {"frame": "Frame", "eyeFrame": "EyeFrame", "sceneFrame": "GrabSceneIndex"}
# number of frames to add when SMI's software did not correct for the delay of the scene camera
_DEFAULT_DELAY = 2
# these are never really all 0. A 0 means missing in these, even if the eye is marked as valid
_ETG_ZERO_IS_MISSING = ("rawPup", "pupDiam", "pupRadius", "gaze")

# names in .timestamp.xml files: name for the same in .rmf files
_XML_COLUMNS = {
    "GrabIndex": "GrabFrameIndex",
    "KeyFrame": "IsKeyFrame",
    "AssociatedGrabSceneIndex": "AssociatedSceneGrabFrameIndex",
    "AudioFrameIndex": "DaVinciAudioFrameIndex",
    "VideoFrameIndex": "AssociatedSceneGrabFrameIndex",
}
_XML_HEADER = {
    "VersionString": "Server VersionString",
    "codec": "CodecName",
    "FrameWidth": "Frame Width",
    "FrameHeight": "Frame Height",
    "DesiredFramerate": "Desired Codec Framerate",
    "CodecBitrate": "Bitrate",
}


class IDFError(ValueError):
    """File is not an IDF file, has an unsupported version, or a corrupt header."""


class _Truncated(Exception):
    """File ends in the middle of a record."""


def read_idf(filename: str | PathLike[str]) -> dict[str, Any]:
    """Read an IDF file, see the module documentation for what is returned."""
    return _parse(Path(filename).read_bytes())


def _parse(data: bytes) -> dict[str, Any]:
    if data.startswith(_ETG_HEADER):
        return _parse_etg(*_decrypt(data))
    recording, pos = _read_header(data)
    recording.update(_read_records(data, pos, recording["idfVersion"], recording["columns"]))
    return recording


def _string_at(data: bytes, pos: int) -> tuple[str, int]:
    """Get string stored at pos, and the position just after it."""
    # length byte then text; if length byte is 255, uint16 with length follows
    if pos + 1 > len(data):
        raise _Truncated
    n = data[pos]
    pos += 1
    if n == 255:
        if pos + 2 > len(data):
            raise _Truncated
        n = int.from_bytes(data[pos:pos + 2], "little")
        pos += 2
    if pos + n > len(data):
        raise _Truncated
    return data[pos:pos + n].decode("latin-1"), pos + n


class _HeaderReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def array(self, n: int, dtype: str) -> np.ndarray:
        n_byte = n * np.dtype(dtype).itemsize
        if n < 0 or self.pos + n_byte > len(self.data):
            raise IDFError("Corrupt header: file ends before end of header")
        out = np.frombuffer(self.data, dtype, n, self.pos).copy()
        self.pos += n_byte
        return out

    def ints(self, n: int) -> list[int]:
        return self.array(n, "<i4").tolist()

    def int(self) -> int:
        return self.ints(1)[0]

    def double(self) -> float:
        return float(self.array(1, "<f8")[0])

    def pairs(self, n: int) -> np.ndarray:
        return self.array(2 * n, "<f8").reshape(-1, 2)

    def string(self) -> str:
        try:
            out, self.pos = _string_at(self.data, self.pos)
        except _Truncated:
            raise IDFError("Corrupt header: file ends before end of header") from None
        return out


def _read_header(data: bytes) -> tuple[dict[str, Any], int]:
    """Read the header, also returns the position of the first record after it."""
    h = _HeaderReader(data)
    version = h.int()
    if version not in _SUPPORTED_VERSIONS:
        raise IDFError(f"Not an IDF file, or IDF version not supported "
                       f"(version {version}, supported are 7, 8 and 9)")

    rec: dict[str, Any] = {
        "idfVersion": version,
        "datetime": datetime(1970, 1, 1) + timedelta(seconds=h.int()),
        "scrPix": h.array(2, "<i4"),
        "subject": "",          # at end of file, filled in later
        "description": "",
        "computerName": "",
        "osVersion": "",
        "iViewVersion": "",
    }

    cal: dict[str, Any] = {"method": h.string()}
    if version < 9:
        cal["points"] = h.string()
    else:
        # method is a letter followed by the number of calibration points
        try:
            n_point = int(cal["method"][1:])
        except ValueError:
            raise IDFError(f"Cannot get number of calibration points from "
                           f"calibration method \"{cal['method']}\"") from None
        points = h.array(n_point * 10, "<f8").reshape(-1, 10)
        for i, name in enumerate(("position", "rawL", "rawR", "deviationL", "deviationR")):
            cal[name] = points[:, 2 * i:2 * i + 2]
        cal["coeffL"] = h.pairs(h.int())
        cal["coeffR"] = h.pairs(h.int())
    cal["quality"] = h.double()
    rec["mirrored"] = h.array(2, "<i4") != 0
    rec["sampleInterval"] = h.int()
    rec["fs"] = round(1e6 / rec["sampleInterval"]) if rec["sampleInterval"] else float("inf")
    rec["geom"] = {"headDist": h.int(), "scrSz": h.array(2, "<i4")}
    rec["stimulusPath"] = h.string()
    rec["calibration"] = cal

    if version >= 9:
        rec["computerName"] = h.string()
        rec["osVersion"] = h.string()
        rec["iViewVersion"] = h.string()
        # last value is the position of the 'E' record, not needed
        heur, heur_stage, bilat, cursor, sac_len, depth, sep, n_trial, plane_file, _ = h.ints(10)
        rec["acquisition"] = {
            "heuristicFilter": heur != 0,
            "heuristicStage": heur_stage,
            "bilateralFilter": bilat != 0,
            "gazeCursorFilter": cursor != 0,
            "gazeCursorSaccadeLength": sac_len,
            "gazeCursorFilterDepth": depth,
            "separatorType": _SEPARATORS[sep] if 0 <= sep < len(_SEPARATORS) else "unknown",
            "trialCount": n_trial,
            "needsPlaneFile": plane_file != 0,
        }

    rec["columns"] = h.string().split()
    rec["units"] = {name: _UNITS[u] if 0 <= u < len(_UNITS) else f"unknown ({u})"
                    for name, u in zip(_UNIT_NAMES, h.ints(8))}
    rec["diameterFactor"] = h.double()
    return rec, h.pos


def _sample_dtype(version: int, columns: list[str]) -> np.dtype:
    """Layout of a sample, without the aux strings and trigger that may follow.

    What is in a sample depends on which columns are present, not on their order.
    """
    eyes = [e for e in "LR" if any(c.startswith(e) for c in columns)]
    has_head = any(c.startswith("H") for c in columns)
    has_ball = has_head or any(re.match("[LR]Eyeball", c) for c in columns)
    # columns count from zero. Same number of CRs for both eyes
    cr_nums = [int(m[1]) for c in columns if (m := re.match(r"[LR]Cr(\d+)", c))]
    n_cr = max(cr_nums, default=-1) + 1

    fields: list[tuple] = [("type", "u1"), ("time", "<u4", 2),
                           ("setNum", "<u4"), ("quality", "<u4"), ("latency", "<u4")]
    if version >= 9:
        fields += [("validity", "u1", 2), ("pupConf", "u1")]
    for e in eyes:
        fields += [(f"{e}.rawPup", "<f8", 2), (f"{e}.pupDiam", "<f8", 2)]
        fields += [(f"{e}.rawCR{c + 1}", "<f8", 2) for c in range(n_cr)]
    for e in eyes:
        fields += [(f"{e}.gaze", "<f8", 2), (f"{e}.plane", "<i4")]
        if version >= 9:
            fields += [(f"{e}.mappedDiam", "<f8")]
    if has_head:
        fields += [("headPos", "<f8", 3), ("headOri", "<f8", 3)]
    if has_ball:
        for e in eyes:
            fields += [(f"{e}.eyePos", "<f8", 3), (f"{e}.gazeVec", "<f8", 3)]
    return np.dtype(fields)


def _run_length(data: np.ndarray, pos: int, size: int) -> int:
    """Number of consecutive complete samples, each of given size, from pos onward."""
    n_max = (len(data) - pos) // size
    n, block = 0, 64
    while n < n_max:
        n_next = min(n + block, n_max)
        not_samp = np.flatnonzero(data[pos + n * size:pos + (n_next - 1) * size + 1:size] != ord("S"))
        if not_samp.size:
            return n + int(not_samp[0])
        n, block = n_next, block * 2
    return n


def _time(high_low: np.ndarray) -> np.ndarray:
    # stored as two uint32s, most significant one first
    high_low = high_low.astype(np.uint64)
    return (high_low[:, 0] << np.uint64(32)) + high_low[:, 1]


def _read_records(data: bytes, pos: int, version: int, columns: list[str]) -> dict[str, Any]:
    fixed = _sample_dtype(version, columns)
    has_aux = any(c.startswith("A") for c in columns)
    has_trig = any(c.startswith("Trig") for c in columns)
    n_aux = has_aux * (2 if version >= 9 else 1)
    # without aux strings, all samples have the same size
    whole = np.dtype(fixed.descr + [("trigger", "<u4")]) if has_trig else fixed

    data_arr = np.frombuffer(data, np.uint8)
    runs: list[np.ndarray] = []             # samples, if no aux
    samp_bytes: list[bytes] = []            # samples, if aux
    aux: list[list[str]] = []
    n_samp = 0
    msg_time: list[tuple[int, int]] = []
    msg_text: list[str] = []
    msg_set: list[int] = []
    msg_n_samp: list[int] = []              # number of samples before each message
    subject = description = ""
    try:
        while pos < len(data):
            match data[pos]:
                case 0x53 if not has_aux:   # 'S'
                    n = _run_length(data_arr, pos, whole.itemsize)
                    if n == 0:
                        raise _Truncated
                    runs.append(np.frombuffer(data, whole, n, pos))
                    pos += n * whole.itemsize
                    n_samp += n
                case 0x53:                  # 'S'
                    end = pos + fixed.itemsize
                    strings = []
                    for _ in range(n_aux):
                        text, end = _string_at(data, end)
                        strings.append(text)
                    end_trig = end + 4 * has_trig
                    if end_trig > len(data):
                        raise _Truncated
                    # leave the strings out, so that what remains has fixed size
                    samp_bytes.append(data[pos:pos + fixed.itemsize] + data[end:end_trig])
                    aux.append(strings)
                    pos = end_trig
                    n_samp += 1
                case 0x4D:                  # 'M'
                    text, end = _string_at(data, pos + 9)
                    if version >= 8:
                        if end + 4 > len(data):
                            raise _Truncated
                        msg_set.append(struct.unpack_from("<I", data, end)[0])
                        end += 4
                    msg_time.append(struct.unpack_from("<II", data, pos + 1))
                    msg_text.append(text)
                    msg_n_samp.append(n_samp)
                    pos = end
                case 0x45:                  # 'E', end of data
                    subject, end = _string_at(data, pos + 1)
                    description, end = _string_at(data, end)
                    break
                case other:
                    warnings.warn(f"Unknown record type ({other}) at byte {pos} of {len(data)}. "
                                  f"Returning the data before it", stacklevel=4)
                    break
    except _Truncated:
        warnings.warn(f"File ends in the middle of a record (at byte {pos} of {len(data)}). "
                      f"Returning the data before it", stacklevel=4)

    if has_aux:
        raw = np.frombuffer(b"".join(samp_bytes), whole)
    else:
        raw = np.concatenate(runs) if runs else np.empty(0, whole)

    samples: dict[str, Any] = {"timestamp": _time(raw["time"])}
    for name in raw.dtype.names[2:]:
        # copy, so that arrays are contiguous and don't keep all of raw in memory
        eye, _, field = name.rpartition(".")
        (samples.setdefault(eye, {}) if eye else samples)[field] = raw[name].copy()
    if has_aux:
        samples["aux"] = np.array(aux, dtype=object).reshape(n_samp, n_aux)

    if version >= 8:
        set_num = np.array(msg_set, np.uint32)
    elif n_samp:
        # not stored in the file, use that of the sample before the message
        set_num = samples["setNum"][np.maximum(np.array(msg_n_samp, int) - 1, 0)]
    else:
        set_num = np.zeros(len(msg_text), np.uint32)
    msgs = {
        "timeStamp": _time(np.array(msg_time, np.uint32).reshape(-1, 2)),
        "msg": msg_text,
        "setNum": set_num,
    }
    return {"msgs": msgs, "samples": samples, "subject": subject, "description": description}


# ---------------------------------------------------------------------------
# Eye Tracking Glasses, see readme.md
# ---------------------------------------------------------------------------


def _decrypt(data: bytes) -> tuple[str, bool]:
    """Get the text in an encrypted file, and whether that text is complete."""
    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
        from cryptography.hazmat.primitives.ciphers import Cipher, modes
    except ImportError as err:
        raise ImportError("Reading files from SMI's Eye Tracking Glasses requires the "
                          "cryptography package, version 43 or newer") from err

    if not data.startswith(_ETG_HEADER):
        raise IDFError("Not an encrypted file from SMI's Eye Tracking Glasses")
    data = data[len(_ETG_HEADER):]
    try:
        # if file is cut off, use all that is complete
        encrypted = base64.b64decode(data[:len(data) // 4 * 4], validate=True)
    except binascii.Error as err:
        raise IDFError(f"Corrupt file: not valid Base64 ({err})") from None
    decryptor = Cipher(Blowfish(_ETG_KEY), modes.CBC(_ETG_IV)).decryptor()
    compressed = decryptor.update(encrypted[:len(encrypted) // 8 * 8]) + decryptor.finalize()
    # stops at the end of the gzip data, so there is no need to remove the padding after it
    gz = zlib.decompressobj(wbits=31)
    try:
        text = gz.decompress(compressed)
    except zlib.error as err:
        raise IDFError(f"Corrupt file: decrypted data cannot be decompressed ({err})") from None
    if not gz.eof:
        warnings.warn("File is cut off. Returning the data before that point", stacklevel=4)
    return text.decode("latin-1"), gz.eof


def _split_text(text: str, complete: bool) -> tuple[list[str], list[str]]:
    """Get header lines, without the ## they start with, and the other lines."""
    lines = text.split("\n")
    if not complete:
        lines.pop()     # may be partial
    lines = [line.rstrip("\r") for line in lines]
    return ([line[2:].strip(" ") for line in lines if line.startswith("##")],
            [line for line in lines if line and not line.startswith("##")])


def _parse_etg(text: str, complete: bool = True) -> dict[str, Any]:
    header_lines, lines = _split_text(text, complete)
    header = {}
    for line in header_lines:
        key, sep, value = line.partition(":")
        if sep:
            header[key] = value.strip()
    if not lines or not lines[0].startswith("Time\tType\tTrial"):
        raise IDFError("Corrupt file: no line with column names")

    def numbers(key: str) -> np.ndarray:
        return np.array([int(x) for x in header[key].split()], np.int32)

    rec: dict[str, Any] = {"idfVersion": 10, "header": header, "subject": header.get("Subject", ""),
                           "description": header.get("Description", ""),
                           "iViewVersion": header.get("Revision", "")}
    try:
        rec["datetime"] = datetime.strptime(header["Date"], "%d.%m.%Y %H:%M:%S")
        rec["scrPix"] = numbers("Calibration Area")
        rec["fs"] = float(header["Sample Rate"])
        rec["geom"] = {"headDist": int(header["Head Distance [mm]"]), "scrSz": numbers("Stimulus Dimension [mm]")}
    except (KeyError, ValueError) as err:
        raise IDFError(f"Corrupt header: {err!r}") from None

    columns = lines[0].split("\t")
    rows = [line.split("\t") for line in lines[1:]]
    # no file with anything but samples has been seen. In SMI's other text files,
    # messages are "time MSG trial # Message: text"
    others = [row for row in rows if row[1] != "SMP"]
    rows = [row for row in rows if row[1] == "SMP"]
    if any(len(row) != len(columns) for row in rows):
        raise IDFError("Corrupt file: number of values in a row does not match number of columns")
    values = dict(zip(columns, zip(*rows))) if rows else {c: () for c in columns}
    rec["columns"] = columns
    rec["msgs"] = {
        "timeStamp": np.array([int(row[0]) for row in others], np.uint64),
        "msg": ["\t".join(row[3:]).removeprefix("# Message: ") for row in others],
        "setNum": np.array([int(row[2]) for row in others], np.uint32),
    }

    used = {"Time", "Type", "Trial"}

    def get(names: tuple[str, ...], dtype: type = float, zero_is_missing: bool = False) -> np.ndarray:
        used.update(names)
        out = np.column_stack([np.array(values[c], dtype) for c in names])
        if zero_is_missing:
            out[(out == 0).all(1)] = np.nan
        return out if len(names) > 1 else out[:, 0]

    samples: dict[str, Any] = {"timestamp": np.array(values["Time"], np.uint64),
                               "setNum": np.array(values["Trial"], np.uint32)}
    for eye in "LR":
        for field, names in _ETG_EYE_COLUMNS.items():
            names = tuple(f"{eye} {c}" for c in names)
            if all(c in values for c in names):
                samples.setdefault(eye, {})[field] = get(
                    names, zero_is_missing=field in _ETG_ZERO_IS_MISSING)
        if eye in samples and "valid" in samples[eye]:
            samples[eye]["valid"] = samples[eye]["valid"] == 1
    if "B POR X [px]" in values:
        samples["B"] = {"gaze": get(("B POR X [px]", "B POR Y [px]"), zero_is_missing=True)}
    for field, name in _ETG_FRAME_COLUMNS.items():
        if name in values:
            samples[field] = get((name,), np.int64)
    if "SynchronizedDate" in values and "SynchronizedTime" in values:
        used.update(("SynchronizedDate", "SynchronizedTime"))
        samples["syncTime"] = np.array([f"{d.replace('.', '-')}T{t}" for d, t in zip(
            values["SynchronizedDate"], values["SynchronizedTime"])], "datetime64[ms]")
    samples["other"] = {}
    for name in columns:
        if name not in used:
            try:
                samples["other"][name] = np.array(values[name], float)
            except ValueError:
                samples["other"][name] = np.array(values[name], object)
    rec["samples"] = samples
    return rec


def _header_value(value: str) -> int | float | str:
    value = value.strip('"')
    for kind in (int, float):
        try:
            return kind(value)
        except ValueError:
            pass
    return value


def read_timestamps(filename: str | PathLike[str]) -> dict[str, Any] | None:
    """Read the time of each frame in a video (or of each chunk in a sound file).

    filename: the video or sound file, e.g. 1-1-recording.avi. The .rmf or (from older
              software) .timestamp.xml file that goes with it is read. Can also be that
              file itself

    Returns the same as read_rmf, or None if the video has no such file.
    """
    file = Path(filename)
    readers = {".rmf": read_rmf, ".timestamp.xml": read_timestamp_xml}
    for ext, reader in readers.items():
        if file.name.endswith(ext):
            return reader(file)
    for ext, reader in readers.items():
        timestamp_file = file.with_name(file.name + ext)
        if timestamp_file.is_file():
            return reader(timestamp_file)
    return None


def read_rmf(filename: str | PathLike[str]) -> dict[str, Any]:
    """Read an .rmf file, which has the time of each frame in the video it belongs to.

    Returns a dict with header (dict with all header fields) and one array per column,
    with SMI's names for these. There is one row per video frame (or chunk of audio).
    GrabTimestampNanosec is in nanoseconds, on the same clock as samples.timestamp in
    the .idf file, which is in microseconds.
    """
    header_lines, lines = _split_text(*_decrypt(Path(filename).read_bytes()))
    header: dict[str, Any] = {}
    for line in header_lines:
        key, sep, value = line.partition("=")
        if sep:
            header.setdefault(key, _header_value(value))
    if "Column Format" not in header:
        raise IDFError("Not an .rmf file, or corrupt header: no column names")
    # one column is given as IsKeyFrame={yES,nO,uNKNOWN)
    columns = [c.partition("=")[0] for c in header["Column Format"].split("\t")]
    return _timestamp_columns(header, columns, [line.split("\t") for line in lines])


def read_timestamp_xml(filename: str | PathLike[str]) -> dict[str, Any]:
    """Read a .timestamp.xml file, which older software makes instead of an .rmf file.

    Returns the same as read_rmf, with the names used there.
    """
    _, lines = _split_text(*_decrypt(Path(filename).read_bytes()))
    header: dict[str, Any] = {}
    columns: list[str] = []
    rows = []
    for line in lines:
        # not valid XML, as most values are not in quotes
        fields = re.findall(r'(\w+)=("[^"]*"|[^\s"]+)', line)
        if line.lstrip().startswith("<Frame "):
            if not rows:
                columns = [name for name, _ in fields]
            rows.append([value for _, value in fields])
        elif not line.startswith("<?xml"):
            for name, value in fields:
                header.setdefault(_XML_HEADER.get(name, name), _header_value(value))
    if "FileName" not in header:
        raise IDFError("Not a .timestamp.xml file, or corrupt header: no name of the video")
    out = _timestamp_columns(header, [_XML_COLUMNS.get(name, name) for name in columns], rows)
    # number of the row, not in .rmf files
    is_video = out.pop("AviIndex", None) is not None
    out.pop("InFileIndex", None)
    # like in .rmf files, only for the scene video. It is unknown for the eye videos
    if not is_video or (rows and rows[0][columns.index("KeyFrame")] == "unknown"):
        out.pop("IsKeyFrame", None)
    return out


def _timestamp_columns(header: dict[str, Any], columns: list[str], rows: list[list[str]]) -> dict[str, Any]:
    if any(len(row) != len(columns) for row in rows):
        raise IDFError("Corrupt file: number of values in a row does not match number of columns")
    out: dict[str, Any] = {"header": header}
    for name, col in zip(columns, zip(*rows) if rows else [()] * len(columns)):
        out[name] = np.isin(col, ("y", "yes")) if name == "IsKeyFrame" else np.array(col, np.int64)
    return out


def export_rmf(filename: str | PathLike[str], outfile: str | PathLike[str], overwrite: bool = False) -> None:
    """Write contents of an .rmf file as text.

    Also works for .timestamp.xml files, and .idf files of the glasses. The text is as
    SMI stored it. For .rmf and .idf: header lines starting with ##, then tab-separated
    values.
    """
    text, _ = _decrypt(Path(filename).read_bytes())
    with open(outfile, "wb" if overwrite else "xb") as f:
        f.write(text.encode("latin-1"))


def _frame_clock(time: np.ndarray, frame: np.ndarray,
                 nominal: float) -> tuple[np.ndarray, float, np.ndarray]:
    """Get when each frame would have arrived without jitter, from when they arrived.

    The camera runs at a constant rate, but frames arrive up to tens of ms early or
    late. Also, frames get lost, without this showing in their numbering: from there on
    all frames are a whole number of periods later. So fit
        time = start + period * (frame + number of frames lost before it)
    frame is the number of each frame, nominal the approximate period. Returns fitted times, period, and number of
    frames lost before each frame, besides those missing from the numbering.
    """
    n = len(time)
    frame = frame - frame[0]
    lost = np.zeros(n, int)
    t = time - time[0]
    if n < 100:
        # too short to determine the period
        return time[0] + np.median(t - nominal * frame) + nominal * frame, nominal, lost

    # losing whole periods does not change the phase, so get period from that
    periods = nominal * (1 + np.arange(-2000, 2001, 5) * 1e-6)
    mean_phase = np.array([np.exp(2j * np.pi * t / p).mean() for p in periods])
    best = np.abs(mean_phase).argmax()
    period = float(periods[best])
    start = float(np.angle(mean_phase[best])) / (2 * np.pi) * period

    for i_iter in range(10):
        # find number of lost frames that explains the times best, given that it cannot
        # decrease (dynamic programming). A loss has to improve the fit by 10 periods
        late = (t - start) / period - frame
        states = np.arange(np.floor(late.min()) - 1, np.ceil(late.max()) + 2)
        cost = np.minimum(np.abs(late[:, None] - states), 1.5)
        step = states[:, None] - states
        step = np.where(step >= 0, 10 * step, np.inf)
        total = cost[0]
        previous = np.zeros(cost.shape, int)
        for i in range(1, n):
            options = total + step
            previous[i] = options.argmin(1)
            total = options.min(1) + cost[i]
        state = int(total.argmin())
        new = np.empty(n, int)
        for i in range(n - 1, -1, -1):
            new[i] = states[state]
            state = previous[i, state]
        done = i_iter > 0 and np.array_equal(new, lost)
        lost = new
        ok = np.abs(t - start - period * (frame + lost)) < period
        period, start = (float(x) for x in np.polyfit((frame + lost)[ok], t[ok], 1))
        if done:
            break
    return time[0] + start + period * (frame + lost), period, lost - lost[0]


def _interp(x: np.ndarray, xp: np.ndarray, fp: np.ndarray, slope: float) -> np.ndarray:
    """Linear interpolation, that continues with the given slope outside the data."""
    y = np.interp(x, xp, fp)
    y = np.where(x < xp[0], fp[0] + (x - xp[0]) * slope, y)
    return np.where(x > xp[-1], fp[-1] + (x - xp[-1]) * slope, y)


def _frames_from_samples(samples: dict[str, Any]) -> tuple[
        np.ndarray, np.ndarray, float, np.ndarray, float, np.ndarray, int | None]:
    """Get the same as _frames_from_scene, but from the gaze data only.

    That is possible as a new frame arrived when the frame number that SMI gave to the
    samples goes up. If SMI added frames (their number is not known then, so None), the
    time of a frame is when the frame arrived that is that number of frames earlier.
    """
    time = samples["timestamp"] / 1e3
    smi_frame = samples["frame"]
    # Frame is 0 for the last frame before the video starts, if SMI added no frames. That
    # is so in all such recordings seen. If SMI did add frames, it starts at 2, and is then
    # mostly (not always) counted from the first frame of the video
    smi_delay = None
    if len(smi_frame) and smi_frame.min() == 0:
        smi_delay = 0
        smi_frame = smi_frame - 1
    # a frame arrived between the first sample that has it and the sample before that
    new = np.flatnonzero(np.diff(smi_frame) > 0) + 1
    if len(new):
        interval = np.diff(time)[new - 1]
        new = new[interval < 1.5 * np.median(interval)]
    if len(new) < 2:
        raise ValueError("Too few samples to determine the timing of the scene video")
    arrived = (time[new] + time[new - 1]) / 2
    measured = 1000 / np.polyfit(smi_frame[new], arrived, 1)[0]
    fps = min((24., 30.), key=lambda x: abs(x - measured))
    if abs(measured / fps - 1) > .05:
        raise ValueError(f"Cannot determine frame rate of the scene video: is {measured:.2f} Hz according "
                         "to the gaze samples, but should be 24 or 30 Hz")
    known = smi_frame[new]
    known_clock, period, known_lost = _frame_clock(arrived, known, 1000 / fps)
    # also get times for frames without samples
    number = np.arange(smi_frame.max() + 1)
    clock = _interp(number, known, known_clock, period)
    lost = known_lost[np.maximum(np.searchsorted(known, number, side="right") - 1, 0)]
    return number, clock, period, lost, fps, smi_frame, smi_delay


def _frames_from_scene(samples: dict[str, Any], scene: dict[str, Any]) -> tuple[
        np.ndarray, np.ndarray, float, np.ndarray, float, np.ndarray, int | None]:
    """Get timing of scene frames from when they arrived, and SMI's frame for each sample.

    Returns number of each frame, its time, period and lost frames (see _frame_clock),
    frame rate of the video, the frame SMI linked each sample to (from 0, -1 if not in
    the video), and number of frames that SMI added to the last frame that had arrived.
    """
    if "IsKeyFrame" not in scene:
        raise ValueError("Not the .rmf or .timestamp.xml file of a scene video")
    grab = scene["GrabFrameIndex"]
    n_frame = len(grab)
    if n_frame < 2:
        raise ValueError("Scene video has fewer than two frames")
    if np.any(np.diff(grab) < 1):
        raise ValueError("Corrupt file with frame times: scene frame numbers do not increase")
    fps = float(scene["header"]["Desired Codec Framerate"])
    arrived = scene["GrabTimestampNanosec"] / 1e6
    clock, period, lost = _frame_clock(arrived, grab, 1000 / fps)

    time = samples["timestamp"] / 1e3
    # look frames up by number, as numbers may be missing from the video
    smi_number = samples["sceneFrame"]
    smi_frame = np.minimum(np.searchsorted(grab, smi_number), n_frame - 1)
    smi_frame = np.where(grab[smi_frame] == smi_number, smi_frame, -1)

    during = (time >= arrived[0]) & (time <= arrived[-1])
    last = np.searchsorted(arrived, time[during], side="right") - 1
    smi_delay = int(np.median(smi_number[during] - grab[last])) if during.any() else None
    return grab, clock, period, lost, fps, smi_frame, smi_delay


def sync_to_video(recording: dict[str, Any], scene: dict[str, Any] | None = None,
                  latency: float | None = None) -> dict[str, Any]:
    """Express time of the gaze samples in time of the scene video as recorded.

    recording: output of read_idf for <name>-recording.idf
    scene:     output of read_timestamps for <name>-recording.avi. If None, frame
               numbers in the .idf file are used instead. The result is then equally
               precise, but may be one frame off as a whole
    latency:   how much later (ms) a scene frame is timestamped than a gaze sample of
               the same moment. Default: that which SMI uses, on average. SMI's older
               software does not correct for the delay of the scene camera, then two
               frames are added

    Returns a dict with, for each sample:
        videoTime   time in the video (s). At this time, the video shows the frame that
                    was taken closest in time to the sample. Can be before the start
                    or after the end of the video
        framePos    position in the video, in frames. Whole numbers are the moment that
                    a frame was taken. Use framePos / frameRate instead of videoTime if
                    you link samples to the frame with the closest time
        frame       that frame, counting from 0. -1 if not in the video
        frameTime   when that frame starts in the video (s), NaN if not in the video
        smiFrame    frame that SMI's software linked the sample to. Is less precise, as
                    it was determined from when frames arrived, see readme.md.
                    -1 if not in the video
    and
        latency         as used (ms)
        smiDelay        number of frames SMI's software added to the last frame that had
                        arrived to get smiFrame. 2 or 3, or 0 for older software. None
                        if unknown
        framePeriod     time between frames when recording (ms)
        frameRate       of the video file (Hz)
        frameClock      time for each frame, with jitter removed (ms). If smiDelay is
                        None, these and latency are too low by that unknown delay. The
                        difference between the two is correct
        lostBefore      frames that come directly after one or more lost frames
        firstKeyFrame   video players cannot show frames before this one. None if scene
                        is None

    Frames are those in the file. If the first frame is not a key frame, some software,
    such as OpenCV, does not return the frames up to and including the first key frame.
    Then don't count frames but use their time.

    If scene is None, the length of the video is not known. Samples from after its end
    may then have a frame that is not in the video.
    """
    samples = recording["samples"]
    if ("frame" if scene is None else "sceneFrame") not in samples:
        raise ValueError("Recording has no scene frame numbers, is it from the Eye Tracking Glasses?")
    if scene is None:
        warnings.warn("There is no file with the times of the scene video's frames. Using the frame numbers "
                      "in the gaze data instead. Gaze may be matched to video that is one frame too early or "
                      "late, as SMI's software does not always count from the first frame", stacklevel=2)
        frames = _frames_from_samples(samples)
        first_key_frame = None
    else:
        frames = _frames_from_scene(samples, scene)
        first_key_frame = int(scene["IsKeyFrame"].argmax()) if scene["IsKeyFrame"].any() else 0
    number, clock, period, lost, fps, smi_frame, smi_delay = frames
    n_frame = len(number)

    time = samples["timestamp"] / 1e3
    if scene is None and latency is not None and smi_delay is None:
        raise ValueError("Cannot use latency without a file with the times of the scene video's frames, "
                         "as it is not known what delay SMI's software already corrected for")
    if latency is None:
        ok = smi_frame >= 0
        if not ok.any():
            raise ValueError("None of the samples belong to a frame in the video, are these files "
                             "from the same recording?")
        latency = float(np.mean(clock[smi_frame[ok]] - time[ok]))
        if smi_delay is not None and smi_delay < 1:
            latency += (_DEFAULT_DELAY - smi_delay) * period
            warnings.warn("SMI's software did not correct for the delay of the scene camera in this recording, "
                          "as is the case for older versions and in direct gaze mode. This is now corrected by "
                          f"adding {_DEFAULT_DELAY} frames, as later versions do for similar cameras. This may "
                          "not be the exact delay, so gaze may still be matched to video that is a frame (or "
                          "more) too early or late. Provide latency to use another delay", stacklevel=2)

    # position in the video, in frames. Whole numbers are when a frame was taken
    t = time + latency
    pos = _interp(t, clock, np.arange(n_frame), 1 / period)
    # a frame is shown from its own time until that of the next. Shift by half a frame so
    # that it is shown for the samples closest to it, instead of for those after it
    frame = np.floor(pos + .5).astype(int)
    in_video = (frame >= 0) & (frame < n_frame)
    return {
        "videoTime": (pos + .5) / fps,
        "framePos": pos,
        "frame": np.where(in_video, frame, -1),
        "frameTime": np.where(in_video, frame / fps, np.nan),
        "smiFrame": smi_frame,
        "latency": latency,
        "smiDelay": smi_delay,
        "framePeriod": period,
        "frameRate": fps,
        "frameClock": clock,
        "lostBefore": np.flatnonzero(np.diff(lost + number) > 1) + 1,
        "firstKeyFrame": first_key_frame,
    }


def export_synced(idf_file: str | PathLike[str], outfile: str | PathLike[str],
                  rmf_file: str | PathLike[str] | None = None, latency: float | None = None,
                  overwrite: bool = False) -> dict[str, Any]:
    """Write gaze data with time in the scene video to a tab-separated text file.

    See sync_to_video for the first columns and for what is returned. Pupil diameter is
    in mm. By default, the .rmf or .timestamp.xml file is the one that goes with the .idf
    file. If there is none, the frame numbers in the .idf file are used.
    """
    idf_file = Path(idf_file)
    recording = read_idf(idf_file)
    sync = sync_to_video(recording, read_timestamps(rmf_file or idf_file.with_suffix(".avi")), latency)
    samples = recording["samples"]

    cols = [("timestamp_us", samples["timestamp"], "%d"), ("video_time_s", sync["videoTime"], "%.6f"),
            ("frame", sync["frame"], "%d"), ("frame_time_s", sync["frameTime"], "%.6f"),
            ("smi_frame", sync["smiFrame"], "%d")]
    for eye in "BLR":
        data = samples.get(eye, {})
        for field, name, axes, fmt in (("gaze", "gaze", "xy", "%.2f"), ("eyePos", "eye_pos", "xyz", "%.3f"),
                                       ("gazeVec", "gaze_vec", "xyz", "%.5f")):
            if field in data:
                cols += [(f"{eye}_{name}_{ax}", data[field][:, i], fmt) for i, ax in enumerate(axes)]
        if "pupRadius" in data:
            cols.append((f"{eye}_pupil_diameter_mm", 2 * data["pupRadius"], "%.2f"))
        if "valid" in data:
            cols.append((f"{eye}_valid", data["valid"], "%d"))
    with open(outfile, "w" if overwrite else "x", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(name for name, _, _ in cols) + "\n")
        fmt = "\t".join(fmt for _, _, fmt in cols) + "\n"
        f.writelines(fmt % row for row in zip(*(values.tolist() for _, values, _ in cols)))
    return sync


def main() -> None:
    parser = argparse.ArgumentParser(prog="idf-exporter", description="Export files from SMI's Eye Tracking Glasses.")
    sub = parser.add_subparsers(dest="action", required=True)
    for action, text in (("text", "write contents of .rmf, .timestamp.xml and .idf files as text"),
                         ("sync", "write gaze data in .idf files with time in the scene video")):
        p = sub.add_parser(action, help=text, description=text)
        p.add_argument("files", nargs="+", type=Path)
        p.add_argument("-o", "--outdir", required=True, type=Path)
        p.add_argument("--overwrite", action="store_true", help="overwrite existing files")
    sub.choices["sync"].add_argument("--latency", type=float, help="in ms, see sync_to_video. "
                                     "Default: that which SMI uses, on average")
    args = parser.parse_args()

    # expand wildcards, as Windows shells don't
    files = [f for file in args.files for f in (
        sorted(file.parent.glob(file.name)) if "*" in file.name else [file])]
    if not files:
        parser.error("no files found")
    args.outdir.mkdir(parents=True, exist_ok=True)
    for file in files:
        try:
            if args.action == "text":
                out = args.outdir / f"{file.name}.txt"
                export_rmf(file, out, args.overwrite)
                info = ""
            else:
                out = args.outdir / f"{file.stem}.synced.tsv"
                sync = export_synced(file, out, latency=args.latency, overwrite=args.overwrite)
                delay = "unknown" if sync["smiDelay"] is None else f"{sync['smiDelay']} frames"
                info = (f" (latency {sync['latency']:.1f} ms, SMI's delay {delay}, "
                        f"frame period {sync['framePeriod']:.4f} ms, frames lost at {len(sync['lostBefore'])} places)")
        except (OSError, ValueError, ImportError) as err:
            sys.exit(f"error: {file}: {err}")
        print(f"{file} -> {out}{info}")
