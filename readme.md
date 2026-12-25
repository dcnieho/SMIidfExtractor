Reader for SMI's iView X data files (`.idf`, versions 7, 8 and 9), for MATLAB
and Python. Files from SMI's Eye Tracking Glasses are not supported, these have
a different format.

MATLAB ([readIDF.m](readIDF.m), tested with R2024b):

```matlab
recording = readIDF('file.idf');
plot(recording.samples.timestamp, recording.samples.L.gaze)
```

Python ([read_idf.py](read_idf.py), 3.10 or newer, needs numpy):

```python
from read_idf import read_idf
recording = read_idf("file.idf")
recording["samples"]["L"]["gaze"]
```

Both return the same data under the same names, see the help text at the top of
each file. Data are returned as stored in the file. In particular, pupil
diameters are not scaled, use `diameterFactor` and `units` for that.

The file format is described in [idf_format.md](idf_format.md).

The tests in [tests](tests) compare the output to that of SMI's own reader:

```
matlab -batch "runtests('tests/test_readIDF.m')"
python tests/test_read_idf.py
```

To test with another IDF file, put it in `tests/data` with a reference made with
[tests/smi_reference.cs](tests/smi_reference.cs).

Thanks to Raimondas Zemblys for helpful discussion and giving me the info I
needed to get started with this!
