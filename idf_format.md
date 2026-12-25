# SMI iView X data files (.idf)

This describes IDF versions 7, 8 and 9, as written by SMI's iView X.

It was worked out by running the reader library of SMI's own IDF Converter
(3.0.20) on a file made from a real recording's header and on synthetic files,
logging each read it does and checking in which output each value ends up. So
field order, sizes and names below are those that SMI's reader uses. Points
that could not be established that way are listed at the end.

`.idf` files made by SMI's Eye Tracking Glasses are something else entirely
(they start with `01 00 00 00` followed by zeros and then text) and are not
covered here.

## Basics

- Everything is little-endian and packed, there is no padding or alignment.
- `double` is a 64-bit float.
- `string` is a length byte followed by that many bytes of text, one byte per
  character (SMI's reader maps bytes directly to characters, i.e. Latin-1),
  without terminator. If the length byte is 255, it is followed by a `uint16`
  with the actual length, and then the text.
- `time` is 8 bytes: two `uint32`s, the *most* significant one first. The time
  is `first * 2^32 + second`, in microseconds.

A file consists of a header, directly followed by records.

## Header

| Field | Type | Versions | Notes |
|---|---|---|---|
| Version | int32 | all | |
| Recording time | int32 | all | Seconds since 1970-01-01. Gives the time SMI shows without applying a time zone |
| Calibration area width, height | 2 × int32 | all | Pixels, normally the screen resolution |
| Calibration method | string | all | A letter and the number of calibration points, e.g. `C13` |
| Calibration points | string | 7, 8 | |
| Calibration point info | 10 × double per point | 9 | See below. The number of points comes from the calibration method |
| Left eye coefficients | int32 n, 2n × double | 9 | n pairs |
| Right eye coefficients | int32 n, 2n × double | 9 | n pairs |
| Calibration quality | double | all | |
| Mirrored horizontally, vertically | 2 × int32 | all | 0 or 1 |
| Sample interval | int32 | all | Microseconds |
| Head distance | int32 | all | mm |
| Stimulus width, height | 2 × int32 | all | mm |
| Stimulus path | string | all | Often empty |
| System ID | string | 9 | Computer name |
| Operating system | string | 9 | e.g. `6.1` |
| iView X version | string | 9 | |
| Heuristic filter enabled | int32 | 9 | 0 or 1 |
| Heuristic filter stage | int32 | 9 | |
| Bilateral filter enabled | int32 | 9 | 0 or 1 |
| Gaze cursor filter enabled | int32 | 9 | 0 or 1 |
| Gaze cursor filter saccade length | int32 | 9 | Pixels |
| Gaze cursor filter depth | int32 | 9 | ms |
| Trial separator type | int32 | 9 | 0: unknown, 1: trial, 2: message |
| Trial count | int32 | 9 | |
| Needs plane file | int32 | 9 | 0 or 1 |
| Footer position | int32 | 9 | Meant to be the position of the `E` record. SMI's reader copes with wrong values |
| Columns | string | all | Space-separated names, see below |
| Units | 8 × int32 | all | For eye x, eye y, diameter x, diameter y, gaze x, gaze y, head position, head orientation. 0: pixel, 1: mm, 2: pixel², 3: mm², 4: degree |
| Diameter factor | double | all | Scale factor for pupil diameter. SMI's reader library returns the diameters *without* applying it |

The 10 doubles per calibration point are x and y of: position, raw data left
eye, raw data right eye, deviation left eye, deviation right eye.

The diameter factor usually is 1, so that the header ends in `F0 3F`. That is
not a marker.

## Records

Each record starts with one byte with its type: `S`, `M` or `E`. Records follow
each other directly. As the size of each is known, there is never a need to
search for the next one; that would also go wrong, since these bytes occur in
the data too. SMI's reader stops at the first record with an unknown type.

### `S`: sample

| Field | Type | Present if |
|---|---|---|
| Type | `S` | always |
| Timestamp | time | always |
| Set number (trial) | uint32 | always |
| Quality | uint32 | always |
| Latency | uint32 | always |
| Validity left, right | 2 × uint8 | version 9 |
| Pupil confidence | uint8 | version 9 |
| *For left, then right eye:* | | *eye is recorded* |
| – raw pupil x, y | 2 × double | |
| – pupil diameter x, y | 2 × double | |
| – corneal reflection x, y | 2 × double per reflection | |
| *For left, then right eye:* | | *eye is recorded* |
| – gaze x, y (POR) | 2 × double | |
| – plane | int32 | -1: gaze is not on any plane |
| – mapped pupil diameter | double | version 9 |
| Head position x, y, z | 3 × double | head columns |
| Head orientation a, b, c | 3 × double | head columns |
| *For left, then right eye:* | | *eye is recorded, and head or eyeball columns* |
| – eye position x, y, z | 3 × double | |
| – gaze vector x, y, z | 3 × double | |
| Auxiliary data | string (version 9: two strings) | aux column |
| Trigger | uint32 | trigger column |

What is in a sample depends on which columns are in the header:

| Columns | Meaning |
|---|---|
| Any starting with `L` | Left eye is recorded |
| Any starting with `R` | Right eye is recorded |
| `LCr0X`, `RCr1Y`, ... | Number of corneal reflections: highest number + 1. The same number is stored for both eyes |
| Any starting with `H` | Head position and orientation, *and* eye position and gaze vector |
| `LEyeball`, `REyeball` | Eye position and gaze vector, for all recorded eyes |
| `Aux` | Auxiliary data |
| `Trig` | Trigger |

Beware:

- The order of the columns says nothing about the order of the data. For
  instance, `Trig` is listed before `Aux`, but stored after it.
- Pupil position, pupil diameter and gaze are there for each recorded eye, also
  when they have no column.
- Plane and mapped pupil diameter never have a column.

Without auxiliary data, all samples in a file have the same size.

### `M`: message

| Field | Type | Versions |
|---|---|---|
| Type | `M` | all |
| Timestamp | time | all |
| Text | string | all |
| Set number (trial) | uint32 | 8, 9 |

For version 7, SMI's reader uses the set number of the sample before the
message, or of the first sample if there is none before it.

### `E`: end

| Field | Type |
|---|---|
| Type | `E` |
| Subject | string |
| Description | string |

This is the last record. It can be missing, in which case subject and
description are unknown.

## Not known

- The meaning of the quality, latency, validity and pupil confidence values.
- How the calibration coefficients are used.
- Which of the values above occur in practice. Most of this was tested with
  synthetic files.
- Versions 4 to 6. SMI's reader accepts their headers (like version 7, but with
  subject and description strings directly after the version number; version 4
  ends after the stimulus path), but returned no samples from synthetic files.
