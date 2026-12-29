[![Downloads](https://static.pepy.tech/badge/idf_exporter)](https://pepy.tech/project/idf_exporter)
[![PyPI Latest Release](https://img.shields.io/pypi/v/idf_exporter.svg)](https://pypi.org/project/idf_exporter/)
[![image](https://img.shields.io/pypi/pyversions/idf_exporter.svg)](https://pypi.org/project/idf_exporter/)

# Reading SMI's .idf files

Code to read eye tracking data files (`.idf`) from SMI, and a description of what is in them.
There are two entirely different kinds of `.idf` file:

| Made by | Contents | MATLAB: [readIDF.m](readIDF.m) | Python: `idf_exporter` |
|---|---|---|---|
| iView X, versions 7, 8 and 9, also from [head-mounted systems (HED)](#head-mounted-systems-hed) | binary, [described here](#iview-x-files) | yes | yes |
| Eye Tracking Glasses (ETG) | encrypted text, [described here](#eye-tracking-glasses-files) | no, gives an error | yes, also the `.rmf` or `.timestamp.xml` files that go with the videos |

## Usage

### MATLAB

Tested with R2024b.

```matlab
recording = readIDF('file.idf');
plot(recording.samples.timestamp, recording.samples.L.gaze)
```

### Python

Needs Python 3.10 or newer. To install:

```
pip install idf_exporter
```

```python
from idf_exporter import read_idf
recording = read_idf("file.idf")
recording["samples"]["L"]["gaze"]
```

Both versions return the same data under the same names, see the help text at the top of
each file. Data are returned as stored in the file. In particular, pupil diameters are not
scaled, use `diameterFactor` and `units` for that.

To write the contents of files as text (add `overwrite=True` to replace existing files):

```python
from idf_exporter import export_idf, export_timestamps
export_idf("file.idf", "file.txt")      # any .idf file
export_timestamps("1-1-recording.avi", "1-1-recording.avi.txt")   # glasses: times of the video's frames
```

For iView X files, `export_idf` gives the same text as SMI's IDF Converter, see [below](#text-export).
For the glasses, you get the decrypted text exactly as SMI stored it. `export_timestamps`
uses the `.rmf` or `.timestamp.xml` file that goes with the video. `export_rmf` and `export_timestamp_xml`
do the same for a given file.

Or from the command line, which adds `.txt` to the name of each file:

```
idf-exporter text -o outdir *.idf *.rmf *.timestamp.xml
```

### Glasses: gaze in time of the scene video

This gives the time of each gaze sample in the scene video as recorded
(`*-recording.avi`), so there is no need to export the video from BeGaze:

```python
from idf_exporter import read_idf, read_timestamps, sync_gaze_to_video
recording = read_idf("1-1-recording.idf")
sync = sync_gaze_to_video(recording, read_timestamps("1-1-recording.avi"))
sync["videoTime"]   # s, for each sample
sync["frame"]       # frame shown at that time, from 0
```

`read_timestamps` reads the file with the times of the video's frames: `1-1-recording.avi.rmf`, or
`1-1-recording.avi.timestamp.xml` for older recordings. If there is neither, it returns `None`, and
`sync_gaze_to_video` uses the frame numbers in the `.idf` file instead. It warns when the result may be off,
see [below](#older-recordings).

Or from the command line, to write tab-separated files with synced gaze data:

```
idf-exporter sync -o outdir *-recording.idf
```

See [below](#from-gaze-sample-to-video-time) for how this works and how accurate it is.

### Glasses: calibration of the scene camera

```python
from idf_exporter import read_scene_camera
camera = read_scene_camera("codec1.bin", (1280, 960))   # resolution of the scene video
camera["cameraMatrix"], camera["distCoeff"]             # intrinsics, as used by OpenCV
camera["rotation"], camera["position"]                  # extrinsics
```

`codec1.bin` is in the folder of the recording. If the scene video has a lower resolution than the camera,
the calibration is scaled to that of the video, with a warning. See [below](#scene-camera).

## iView X files

This describes IDF versions 7, 8 and 9, as written by SMI's iView X.

It was worked out by running the reader library of SMI's own IDF Converter
(3.0.20) on a file made from a real recording's header and on synthetic files,
logging each read it does and checking in which output each value ends up. So
field order, sizes and names below are those that SMI's reader uses. Points
that could not be established that way are listed at the end.

### Basics

- Everything is little-endian and packed, there is no padding or alignment.
- `double` is a 64-bit float.
- `string` is a length byte followed by that many bytes of text, one byte per
  character (SMI's reader maps bytes directly to characters, i.e. Latin-1),
  without terminator. If the length byte is 255, it is followed by a `uint16`
  with the actual length, and then the text.
- `time` is 8 bytes: two `uint32`s, the *most* significant one first. The time
  is `first * 2^32 + second`, in microseconds.

A file consists of a header, directly followed by records.

### Header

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

### Records

Each record starts with one byte with its type: `S`, `M` or `E`. Records follow
each other directly. As the size of each is known, there is never a need to
search for the next one; that would also go wrong, since these bytes occur in
the data too. SMI's reader stops at the first record with an unknown type.

#### `S`: sample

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

#### `M`: message

| Field | Type | Versions |
|---|---|---|
| Type | `M` | all |
| Timestamp | time | all |
| Text | string | all |
| Set number (trial) | uint32 | 8, 9 |

For version 7, SMI's reader uses the set number of the sample before the
message, or of the first sample if there is none before it.

#### `E`: end

| Field | Type |
|---|---|
| Type | `E` |
| Subject | string |
| Description | string |

This is the last record. It can be missing, in which case subject and
description are unknown.

### Text export

`export_idf` writes the same as SMI's IDF Converter (3.0.20) with all columns switched on, triggers as
decimal numbers and 4 decimals (or another number, if you provide `decimals`). This was checked by comparing to the
converter's output for all test files, and for six real recordings with 1.4 million samples in total. Of the values
in these recordings, a handful differ by 1 in the last decimal. The other differences are intentional:

- `Version` is that of `idf_exporter`.
- There are no spaces after the number of samples, subject and description.
- `Mapped Diameter` and `Validity` are written if any sample has a mapped diameter. SMI's converter leaves them
  out if the first sample has none.
- All messages are written. SMI's converter left out 2 of the 6 messages in one of the recordings.
- Messages always have the trial number that is in the file. This made no difference for the real recordings.

As in SMI's export, the column `Timing` is what is called quality here, and messages are put in order of time.
If there is no subject, the name of the file is used.

### Head-mounted systems (HED)

These recordings are normal iView X files, and can be read and exported as such. The following is based on one
recording (iView X 2.4.42, version 9, right eye at 200 Hz), that comes with a scene video (`.avi`).

- The first `Aux` string is the number of the scene video frame that goes with the sample, counted from 0. In the text
  export, this is the column `Frame`.
- Gaze is in pixels of an image with the size in `scrPix` (752 × 480), but the video is only 376 × 240. `read_idf`,
  `readIDF.m` and `export_idf` give gaze as stored in the file, so not in pixels of the video. To plot gaze on the video,
  scale it yourself. Here, that means dividing it by 2.
- Link gaze to the video by frame number, not by time. The frame rate in the video file is 0.5% too high (25.15 instead of
  25.02 Hz), so that time is 0.9 s off after 3 minutes.

For example, to get gaze in pixels of the video, and the frame to plot it on:

```python
samples = recording["samples"]
frame = samples["aux"][:, 0].astype(int)
gaze = samples["R"]["gaze"] * [376, 240] / recording["scrPix"]      # size of the video
```

`sync_gaze_to_video` is not for these recordings, only for those of the Eye Tracking Glasses.

### Not known

- The meaning of the quality, latency, validity and pupil confidence values.
- How the calibration coefficients are used.
- Which of the values above occur in practice. Most of this was worked out with
  synthetic files. The readers were also checked on five real recordings (version
  8 at 1250 Hz, version 9 at 120, 200, 250 and 500 Hz): all values are the same as in
  the exports of SMI's IDF Converter.
- Versions 4 to 6. SMI's reader accepts their headers (like version 7, but with
  subject and description strings directly after the version number; version 4
  ends after the stimulus path), but returned no samples from synthetic files.

## Eye Tracking Glasses files

This is based on these recordings:

| Recordings | Recording software ("server") | Gaze | Scene video | Times of the scene frames | Exported with |
|---|---|---|---|---|---|
| 5 | 2.7.1 | 60 Hz | 24 fps, 1280 × 960 | `.rmf` | BeGaze 3.7 |
| 3 | 2.6.0 | 30 Hz | 24 fps, 1280 × 960 | `.rmf` | BeGaze 3.6 |
| 3 | 2.0.1 | 60 Hz | 30 fps, 960 × 720 | `.timestamp.xml` | BeGaze 3.7 |
| 1 | 1.2.2 | 30 Hz | 24 fps, 1280 × 960 | none | BeGaze 3.2 |

The last two rows are called "older recordings" below. Unless they are mentioned, the text is about the
first eight. Where stated, 29 further 60 Hz recordings made with server 2.7.1 were used.

In short:

- `.idf` and `.rmf` files are tab-separated text, once decrypted.
- For each gaze sample, the `.idf` has the number of a scene frame. The `.rmf` of the scene
  video has the number and time of arrival of each frame.
- SMI chose that frame by adding a fixed 2 or 3 frames to the last one that had arrived. This is
  an assumption about the delay of the scene camera, not a measurement. Older software adds none.
- Frames arrive with tens of ms of jitter. `sync_gaze_to_video` removes it.
- The video that BeGaze exports is not a frame-by-frame copy. Use `*-recording.avi`.

### Encryption

`.idf`, `.rmf` and `.timestamp.xml` files are a 16-byte header (`01`, then zeros), followed by
Base64(Blowfish-CBC(gzip(text))).

The key and initialization vector are the same for all files, as they are fixed defaults in SMI's
own software. They can be read from the iView NG SDK: disassemble `libiViewNG-LibCore.dll` and
look at the constructor of `iviewng::CryptoParameter`. It stores the 16-byte key and then a 16-byte
initialization vector one byte at a time. Blowfish uses only the first 8 bytes of the latter. Both are
at the top of [reader.py](src/idf_exporter/reader.py).

### `.rmf` files

There is one for each video and audio file. Header lines start with `##`. The column names are in
the header, on the line `Column Format`.

| File | One row per | Columns |
|---|---|---|
| `*-recording.avi.rmf` | scene video frame | `GrabFrameIndex`, `GrabTimestampNanosec`, `IsKeyFrame` (`y` or `n`) |
| `*-eye-left.avi.rmf`, `*-eye-right.avi.rmf` | eye video frame, about one per second | `GrabFrameIndex` (is `EyeFrame` in the `.idf`), `GrabTimestampNanosec`, `AssociatedSceneGrabFrameIndex` |
| `*-recording.wav.rmf` | chunk of audio | `WaveChunkByteSize`, `GrabTimestampNanosec`, `DaVinciAudioFrameIndex`, `AssociatedSceneGrabFrameIndex` |

- Row *i* of `*-recording.avi.rmf` (from 0) is frame *i* of `*-recording.avi`.
- Timestamps are on the same clock as `Time` in the `.idf`, but in ns instead of µs.
- `FrameCount` at the end of the file is one less than the number of rows.

### `.timestamp.xml` files

Older software makes these instead of `.rmf` files, with the same contents. After decryption it is text that
looks like XML, but is not valid XML as most values are not in quotes. There is one line per frame:

```
<Frame AviIndex=0 GrabIndex=167321 GrabTimestampNanosec=5621817810719 AssociatedGrabSceneIndex=167321 KeyFrame=no />
```

`read_timestamp_xml` returns the same as `read_rmf`, using the names in the `.rmf`:

| `.timestamp.xml` | `.rmf` |
|---|---|
| `GrabIndex` | `GrabFrameIndex` |
| `KeyFrame` (`yes`, `no`, or `unknown` for the eye videos) | `IsKeyFrame` |
| `AssociatedGrabSceneIndex`, for audio `VideoFrameIndex` | `AssociatedSceneGrabFrameIndex` |
| `AudioFrameIndex` | `DaVinciAudioFrameIndex` |
| `AviIndex`, for audio `InFileIndex` | not there, is the number of the row (from 0) |

### `.idf` files

Header lines start with `##`, then there is a line with column names, then one row per sample. All
rows seen are samples (`SMP`). Missing values are `NAN`, but some are 0:

- pupil position and size, when the pupil was not found. The eye can then still be marked as valid. This
  occurs in all recordings, for up to 3% of samples.
- gaze in the scene video, in the recording made with server 1.2.2.

`read_idf` returns NaN for all of these.

Below, `*` is `L` or `R`. "Same" means that the values in BeGaze's text export were compared to those
in the `.idf` for all samples, and are equal after rounding.

#### Columns that are also in BeGaze's text export

| Export | `.idf` | In `read_idf` | Meaning |
|---|---|---|---|
| `Time` | `Time` | `timestamp` | µs. Same |
| `Trial` | `Trial` | `setNum` | Same |
| `B POR X/Y [px]` | `B POR X/Y [px]` | `B.gaze` | Gaze of both eyes together, in scene video pixels. Same. This is not the mean of left and right gaze: it can be over 100 px from that |
| `* POR X/Y [px]` | `* POR X/Y [px]` | `L.gaze`, `R.gaze` | Gaze per eye. **BeGaze 3.7 exports `B POR` here for both eyes**, the values per eye are only in the `.idf`. BeGaze 3.6: same |
| `* Pupil Diameter [mm]` | `* PupRad` | `L.pupRadius` | The export is 2 × `PupRad`, so this is the radius in mm |
| `R Dia X/Y [px]` | `R Dia X/Y [px]` | `R.pupDiam` | Width and height of the pupil in the eye image. Same |
| `L Dia X/Y [px]` | `L Dia X/Y [px]` | `L.pupDiam` | **BeGaze exports the mean of the left and right eye here**. Left eye only is in the `.idf` |
| `* EPOS X/Y/Z` | `* GBP X/Y/Z` | `L.eyePos` | Start of the gaze vector: the center of the eyeball, in mm. Same |
| `* GVEC X/Y/Z` | `* GD X/Y/Z` | `L.gazeVec` | Gaze direction, length 1. Same, with 4 instead of 5 decimals |
| `Frame` | `Frame` | `frame` | Scene frame. As a timecode in the export, **which drifts**, see [below](#how-begaze-exports-the-scene-video) |
| `Aux1` | | | Empty in all exports |

`EPOS` and `GVEC` have x pointing to the wearer's left, y up and z forward. The left eye is at about
x = 32 mm and the right eye at x = -30 mm, both 24 to 30 mm behind the origin, which thus seems to
be at or near the scene camera.

Missing data are `0` in exports of BeGaze 3.6.

#### Other columns

| `.idf` | In `read_idf` | Meaning |
|---|---|---|
| `GrabSceneIndex` | `sceneFrame` | Scene frame that SMI linked the sample to. Not in the file from server 1.2.2, that only has `Frame`. See [below](#how-smi-links-samples-to-scene-frames) |
| `EyeFrame` | `eyeFrame` | Number of the eye image. Skips when an eye image was missed |
| `* Raw X/Y` | `L.rawPup` | Pupil center in the eye image, in pixels of a 640 × 480 image (the eye videos are 320 × 240). Checked by drawing it on the eye videos |
| `* CR1 X/Y` ... `* CR6 X/Y` | `L.rawCR1` ... | Reflections of the six lights, same pixels. 0: not found. Checked in the same way |
| `* valid` | `L.valid` | 0 when the data of the eye are missing |
| `SynchronizedDate/Time` | `syncTime` | Time of day. Only in the files from server 2.7. Drifts from `Time` by some ms over a recording |
| `* CCx/y/z`, `* PCx/y/z` | `L.corneaCenter`, `L.pupCenter` | *Probably* center of the cornea and of the pupil in mm: they are in front of the eyeball center (cornea by 5.7 mm) in about the direction of gaze |
| `* PupCfd` | `L.pupConf` | *Probably* confidence of the pupil detection, up to about 11 |
| `* ECx/y/z` | `other` | Eyeball center. Same values as `GBP` |
| `RL POR`, `RR POR` | `other` | Same values as `L POR` and `R POR` |
| `B GBP`, `B GD` | `other` | Always 0 |
| `* CD` | `other` | Always 1500 |
| `* EBU` | `other` | Unknown. Changes slowly, together with the eyeball center |
| `* CIPx/y` | `other` | Unknown. Looks like a position in the eye image, not on a visible feature |

### Scene camera

`codec1.bin` is an unencrypted text file with the calibration of the glasses. The part about the scene camera is in the
section `[MiiSimulation]`:

| In the file | In `read_scene_camera` | Meaning |
|---|---|---|
| `SceneCamWidth`, `SceneCamHeight` | `resolution` | Resolution of the image that the calibration is for |
| `SceneCamFOV` | `FOV` | Horizontal field of view, in degrees. This gives the focal length. The vertical focal length is not given, it is assumed to be the same |
| `SceneCamSensorOffsetX/Y` | `sensorOffsets` | Principal point, in pixels from the center of the image |
| `SceneCamRadialDistortion`, `SceneCamTangentialDistortion` | `radialDistortion`, `tangentialDistortion` | k1, k2, k3 and p1, p2 of OpenCV's model |
| `SceneCamPos` | used for `position` | Position of the camera in the coordinate system of the glasses, in mm |
| `SceneCamOrX/Y/Z` | `eulerAngles`, used for `rotation` | Orientation of the camera in that coordinate system, in degrees |
| `DeviceSerialNumber` | `serialNumber` | Serial number of the glasses |

In the coordinate system of the glasses, x is to the left and y is up (as seen by the wearer). `rotation` and `position`
transform from there to the coordinate system of the camera, with x to the right and y down:
`rotation @ point + position`.

This was checked by projecting the gaze vectors into the scene video and comparing to SMI's gaze point there (`B POR`). The
median distance is 0.5 to 0.9 pixels for the 60 Hz recordings with a 1280 × 960 video, and 3.9 to 4.8 pixels for those at 30 Hz.
SMI ignores the distortion of the lens for this.

**Other resolution.** The calibration is always for a 1280 × 960 image. The 960 × 720 video of three of the older
recordings is not cropped but scaled, so focal length and principal point are multiplied by 0.75. The median distance is then
2.3 to 2.4 pixels. It is 0.65 if the offset of the principal point is not scaled. That is likely what SMI's software does,
but it is not correct for a scaled image.

### How SMI links samples to scene frames

While recording, SMI's software takes the last scene frame that had arrived at the time of the
sample, adds a fixed number of frames, and stores the result in `GrabSceneIndex`. In the
recordings:

| Recordings | Frames added | Samples that follow this rule |
|---|---|---|
| 60 Hz, server 2.7.1 (also in 29 further recordings) | 3 | at least 99.4% |
| 30 Hz, server 2.6.0 | 2 | at least 99.5% |
| 60 Hz, 30 fps video, server 2.0.1 | 0 | at least 99.6% |

The exceptions that were looked at are samples taken within 1 ms of a frame's arrival.

**The number of frames is hardcoded in SMI's software.** In server 2.8.0.283, the function
`TaskManagerBehaviourEtg::updateCameraDelays` sets it:

| Eye cameras | Scene camera | Frames added |
|---|---|---|
| 30, 60 or 120 Hz | 24 fps | 3 |
| 120 Hz | 30 fps | 3 |
| 30 or 60 Hz | 30 fps | 3 for ETG 2.5 or newer, otherwise 2 |
| any, in "direct gaze" mode | any | 0 |
| other rates | other rates | 0 |

The same is reported for servers 2.7.1.226 and 2.8.0.288, but was not checked here. The code of
server 2.6.0 was not available. As newer versions add 3 frames at 30 Hz and 24 fps, the 2 frames
in the 30 Hz recordings are due to the older version, not to the sampling rate.

This table is background information only. `sync_gaze_to_video` does not use it, as `GrabSceneIndex` already
includes the added frames.

**In ms:** the last frame arrived half a frame period before the sample on average, so the linked
frame is timestamped (3 - 0.5) × 41.68 = 104 ms after the sample on average, or
(2 - 0.5) × 41.68 = 63 ms when 2 frames are added. This means that you **should not link samples
to the frame with the closest timestamp**, that is off by two to three frames.

`Frame` is the same number counted from the first frame of the video (from 0), except in two of the
three 30 Hz recordings and all three from server 2.0.1, where it is one higher than it should be.

### Timing of scene frames

- `*-recording.avi` is the original scene video, as written by SMI's software while recording. It is
  not the video that BeGaze exports, for that see [below](#how-begaze-exports-the-scene-video).
- The times in `*-recording.avi` (which is a Matroska file) are not when the frames were taken: SMI's
  software simply has frame *i* shown at *i*/24 s. In reality, the camera takes a frame every
  41.683 ms, so the video plays 0.04% too fast. `sync_gaze_to_video` takes this into account.
- **The timestamps in the `.rmf` are precise but not accurate.** They are when a frame arrived, not
  when it was taken. Intervals between them are mostly 32 or 48 ms, and range from 0.1 to 110 ms.
  Compared to a regular clock, frames are typically -15 to +25 ms off. In contrast, timestamps of gaze
  samples are regular to about 0.2 ms at 60 Hz.
- **Frames can get lost without this showing in `GrabFrameIndex`.** Timestamps then jump by a whole
  frame period and stay that much later. This did not happen in the eight recordings, but did in 14 of
  the 29 others, up to 6 times.

### From gaze sample to video time

`sync_gaze_to_video` does the following:

1. Fit `time = start + period × (frame + frames lost before it)` to the timestamps of the frames. The
   period and the lost frames are estimated for each recording. This removes the jitter.
2. Add the latency to the time of each sample. By default, this is the mean time between samples and
   the frames in `GrabSceneIndex` in that recording (about 104 or 63 ms), so that on average the
   result agrees with SMI. For older recordings, two frames are added to that, see
   [below](#older-recordings).
3. Interpolate to get the position in the video.

There are two ways to express the result as a time. At `videoTime`, the video shows the frame that was taken
closest in time to the sample. In terms of when frames were taken, that is half a frame too late: frame *i* is
shown from *i*/24 to (*i*+1)/24 s, but was taken at one moment. So **if you link samples to the frame with
the closest timestamp yourself, use `framePos / frameRate` instead of `videoTime`**.

Compared to `GrabSceneIndex`, 16% of samples move to the frame before or after. There are now 2 or 3
samples for nearly all frames at 60 Hz, instead of 1 to 6.

#### How accurate is it?

**Jitter.** When looking at something while moving the head, gaze should move along with the image.
The lower the mismatch, the better the timing:

| Recording (60 Hz) | Arrival times | Straight line | `sync_gaze_to_video` | Best latency |
|---|---|---|---|---|
| 1 | 0.352 | 0.331 | 0.331 | 99 ms |
| 2 | 0.558 | 0.551 | 0.551 | 101 ms |
| 3 | 0.466 | 0.444 | 0.444 | 98 ms |
| 4 | 0.420 | 0.402 | 0.402 | 99 ms |
| 5, with 6 lost frames | 0.516 | 0.529 | 0.500 | 115 ms |
| 6, with 5 lost frames | 0.463 | 0.478 | 0.455 | 111 ms |

Without lost frames, the fit is a straight line, so those columns are the same. Close to a lost
frame (in simulations, up to about 15 frames), timing can be one frame off, as it is not certain
which one was lost.

**Latency.** By default, any error in SMI's assumed delay is also in the output:

- **60 Hz:** the best latency in the test above is 98 to 115 ms, which is around SMI's 104 ms. The test
  is biased, as the eyes follow the head by around 10 ms, which makes the latency seem shorter than
  it is. So there is no reason to deviate from SMI's value, but it is uncertain by about 10 ms.
- **30 Hz, server 2.6.0:** not tested, there was hardly any head movement in the recordings. As newer
  versions add one frame more for the same cameras, the output **may be one frame (42 ms) off**.
- **SMI added 0 frames:** this is so for older recordings, and in "direct gaze" mode (no such recordings
  were available). See the next section.

To measure the latency, record an event with known timing in both the scene and eye cameras, such as a
flash of light. Then pass it as `latency`, in ms.

#### Older recordings

`sync_gaze_to_video` gives a warning in each of these cases.

**No correction for the delay of the scene camera.** SMI's older software linked each sample to the last
frame that had arrived, which is too early. `sync_gaze_to_video` therefore adds 2 frames, as later software
does for similar cameras. In total, the latency is then 63 ms for 24 fps video and 50 ms for 30 fps. This
may still be off:

- **Server 1.2.2, 24 fps:** the best latency in the test above is 59 ms (95% confidence interval 35 to 82 ms),
  so this agrees.
- **Server 2.0.1, 30 fps:** not tested, there was hardly any head movement in the recordings.
- **Direct gaze mode with newer software:** for 24 fps video, newer software adds 3 frames when not in this mode.
  So 2 may be one too few.

**No file with the times of the scene frames.** The number in `Frame` goes up when a frame arrives, so the
time of the samples also tells when that was. The rest is the same as with a file. In the 11 recordings
that do have a file, both methods agree to within 0.01 frame, except that **the result can be exactly one
frame off** as `Frame` does not always start at the same number (see
[above](#how-smi-links-samples-to-scene-frames)). This was so in 2 of the 11 recordings. The length of the video
is not known, so for samples after its end, `sync["frame"]` can be a frame that is not in the video.

#### Beware when reading the video

This is about `*-recording.avi`. Most recordings, also older ones, do not start with a key frame. FFmpeg, and software
that uses it such as OpenCV, then skips the frames up to and including the first key frame (2 to 18 frames).
Nothing is skipped if the recording does start with a key frame (`sync["firstKeyFrame"]` is 0). The times
of the frames that you do get are correct, but counting them gives a number that is too low.

**The frame numbers of OpenCV are such a count, so they are wrong**: the first frame it returns is
number 0, whichever frame of the recording it is. Use the time of the frame instead, which is correct:

```python
ok, image = video.read()
frame = round(video.get(cv2.CAP_PROP_POS_MSEC) / 1000 * sync["frameRate"])  # same numbering as sync["frame"]
```

Seeking in OpenCV has the same problem, both by frame number and by time: you end up as many frames too
late as were skipped at the start. To get a given frame, seek to frame number
`frame - (sync["firstKeyFrame"] + 1)` (or just `frame` if `firstKeyFrame` is 0). This does not work for
about the first two seconds of the video, where you get one of its first frames instead. Read from the
start to get those. In either case, use the time as above to check which frame you got. (Tested with
OpenCV 5.1. For one recording, five versions from 4.5.4 to 4.10 were also checked, and gave the same
counts and times.)

All this can be avoided by copying the video to a new file without the packets before the first key frame
(for instance with PyAV; no transcoding is needed). OpenCV then returns all frames in that file, starting with
the key frame itself, and seeks to the right one. Its frame 0 is frame `firstKeyFrame` of the recording. This
is what [glassesTools](https://github.com/dcnieho/glassesTools) does when importing a recording.

### How BeGaze exports the scene video

The export is resampled, following the gaze samples:

1. Frame *k* of the export is at the time of the first sample + *k* × 41666 µs.
2. The last sample at or before that time is taken.
3. The frame of the recording with that sample's `Frame` (from 0) is shown.

The number of frames is `floor((last - first sample time) / 41666 µs) + 1`, which is exact for all
seven exports. Of the frames that could be identified by their content, this rule gives the right one
for 99.8 to 100% at 60 Hz, and 97.6 to 99.0% at 30 Hz.

Consequences:

- 12 to 17% of the recorded frames are not in the export, and about as many are in there twice.
- Time 0 is the first gaze sample, not the first frame of the recording.
- The export shifts by about one frame per two minutes compared to the recording, as the camera's
  frame period is 41683 µs, not 41666 µs.
- Where `Frame` is one too high (see above), the frames are one too late.
- The MPEG-4 exports (BeGaze 3.6) are one further frame late when decoded with FFmpeg.

The timecode in the `Frame` column of the text export (`hh:mm:ss:ff`) is ahead of `Frame` in the
`.idf` by up to 3 frames after a few minutes: it skips a frame number about every 45 to 120 s. The
formula was not found. Use the `.idf`.

## Tests

```
matlab -batch "runtests('tests/test_readIDF.m')"
python tests/test_read_idf.py
python tests/test_read_etg.py
```

The first two compare the output for iView X files to that of SMI's own reader. To test with another
file, put it in `tests/data` with a reference made with
[tests/smi_reference.cs](tests/smi_reference.cs), and for Python also a text file made with SMI's IDF Converter
(see [tests/test_read_idf.py](tests/test_read_idf.py)). The last uses synthetic files.

## Thanks

Thanks to Raimondas Zemblys for helpful discussion and giving me the info I needed to get started with
this, and to Mohammadhossein Salari for help with figuring out the idf format!
