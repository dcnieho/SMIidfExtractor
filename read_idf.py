"""Read SMI iView X data files (.idf), format versions 7, 8 and 9.

    from read_idf import read_idf
    recording = read_idf("file.idf")

The output has the same contents and names as that of readIDF.m, as nested dicts:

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

The file format is described in idf_format.md. Requires Python 3.10+ and numpy.
"""

from __future__ import annotations

import re
import struct
import warnings
from datetime import datetime, timedelta
from os import PathLike
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["IDFError", "read_idf"]

_SUPPORTED_VERSIONS = (7, 8, 9)
_UNITS = ("px", "mm", "px^2", "mm^2", "deg")
_UNIT_NAMES = ("eyeX", "eyeY", "diameterX", "diameterY",
               "gazeX", "gazeY", "headPosition", "headOrientation")
_SEPARATORS = ("unknown", "trial", "message")


class IDFError(ValueError):
    """File is not an IDF file, has an unsupported version, or a corrupt header."""


class _Truncated(Exception):
    """File ends in the middle of a record."""


def read_idf(filename: str | PathLike[str]) -> dict[str, Any]:
    """Read an IDF file, see the module documentation for what is returned."""
    return _parse(Path(filename).read_bytes())


def _parse(data: bytes) -> dict[str, Any]:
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
