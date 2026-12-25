// Writes reference data for the tests, by running SMI's own IDF reader
// (IViewFileLib.dll, part of the IDF Converter in SMI's iTools).
//
//   smi_reference.exe make <dir>       create the synthetic test files in <dir>, plus a
//                                      .json per file with what SMI's reader gets from it
//   smi_reference.exe <file.idf> ...   write a .json next to each of the given IDF files
//
// Build (32-bit, as the SMI libraries are). First copy BegazeSharedLib.dll and
// IViewFileLib.dll from C:\Program Files (x86)\SMI\iTools\IDFConverter to an empty
// folder, then in that folder:
//   C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe -platform:x86
//       -r:IViewFileLib.dll -r:BegazeSharedLib.dll <path to>\smi_reference.cs
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using IViewFileLib;
using BegazeSharedLib;

class SmiReference
{
    // ---------------------------------------------------------------- JSON output
    static string N(double v) { return v.ToString("R", CultureInfo.InvariantCulture); }
    static string Q(string s)
    {
        var o = new StringBuilder("\"");
        foreach (char c in s ?? "")
            if (c == '"' || c == '\\') o.Append('\\').Append(c);
            else if (c < 32 || c > 126) o.AppendFormat("\\u{0:x4}", (int)c);
            else o.Append(c);
        return o.Append('"').ToString();
    }
    static string P2(Point2Df p) { return "[" + N(p.x) + "," + N(p.y) + "]"; }
    static string P3(Point3Df p) { return "[" + N(p.x) + "," + N(p.y) + "," + N(p.z) + "]"; }

    class Table
    {
        readonly List<string> names = new List<string>();
        readonly Dictionary<string, List<string>> cols = new Dictionary<string, List<string>>();
        public void Declare(params string[] ns) { foreach (string n in ns) { names.Add(n); cols[n] = new List<string>(); } }
        public void Add(string name, string value)
        {
            if (!cols.ContainsKey(name)) Declare(name);
            cols[name].Add(value);
        }
        public string Json()
        {
            var parts = new List<string>();
            foreach (string n in names) parts.Add(Q(n) + ":[" + string.Join(",", cols[n].ToArray()) + "]");
            return "{" + string.Join(",\n", parts.ToArray()) + "}";
        }
    }

    static void WriteReference(string idf)
    {
        var samples = new Table(); var msgs = new Table(); var head = new Table();
        msgs.Declare("timeStamp", "setNum", "msg");
        int nSamp = 0, nMsg = 0;
        using (var r = new CFileReader(idf))
        {
            CFileHeader h = r.Header; bool v9 = h.Version >= 9;
            while (r.MoveNext())
            {
                if (r.Current.Type == ItemType.Message)
                {
                    IViewFileLib.CMessage m = r.Current.Message; nMsg++;
                    msgs.Add("timeStamp", m.Timestamp.ToString()); msgs.Add("setNum", m.SetNumber.ToString()); msgs.Add("msg", Q(m.Value));
                    continue;
                }
                CSample s = r.Current.Sample; nSamp++;
                bool hasHead = (s.SampleType & SampleType.Head) != 0;
                bool hasBall = hasHead || (s.SampleType & SampleType.Eyeball) != 0;
                samples.Add("timestamp", s.Timestamp.ToString()); samples.Add("setNum", s.SetNumber.ToString());
                samples.Add("quality", s.DataQuality.ToString()); samples.Add("latency", s.DataLatency.ToString());
                if (v9)
                {
                    samples.Add("validity", "[" + s.DataQualityValidityLeft + "," + s.DataQualityValidityRight + "]");
                    samples.Add("pupConf", s.PupilDiameterConfidence.ToString());
                }
                if ((s.SampleType & SampleType.Left) != 0)
                {
                    samples.Add("L_rawPup", P2(s.PupilPositionLeft)); samples.Add("L_pupDiam", P2(s.PupilDiameterLeft));
                    for (int i = 0; s.ReflexPositionsLeft != null && i < s.ReflexPositionsLeft.Length; i++) samples.Add("L_rawCR" + (i + 1), P2(s.ReflexPositionsLeft[i]));
                    samples.Add("L_gaze", P2(s.MappedPositionLeft)); samples.Add("L_plane", s.MappedPlaneLeft.ToString());
                    if (v9) samples.Add("L_mappedDiam", N(s.MappedDiameterLeft));
                    if (hasBall) { samples.Add("L_eyePos", P3(s.EyeballPositionLeft)); samples.Add("L_gazeVec", P3(s.EyeballGazelineLeft)); }
                }
                if ((s.SampleType & SampleType.Right) != 0)
                {
                    samples.Add("R_rawPup", P2(s.PupilPositionRight)); samples.Add("R_pupDiam", P2(s.PupilDiameterRight));
                    for (int i = 0; s.ReflexPositionsRight != null && i < s.ReflexPositionsRight.Length; i++) samples.Add("R_rawCR" + (i + 1), P2(s.ReflexPositionsRight[i]));
                    samples.Add("R_gaze", P2(s.MappedPositionRight)); samples.Add("R_plane", s.MappedPlaneRight.ToString());
                    if (v9) samples.Add("R_mappedDiam", N(s.MappedDiameterRight));
                    if (hasBall) { samples.Add("R_eyePos", P3(s.EyeballPositionRight)); samples.Add("R_gazeVec", P3(s.EyeballGazelineRight)); }
                }
                if (hasHead) { samples.Add("headPos", P3(s.HeadPosition)); samples.Add("headOri", P3(s.HeadOrientation)); }
                if ((s.SampleType & SampleType.Auxiliarry) != 0) samples.Add("aux", v9 ? "[" + Q(s.AuxiliaryData) + "," + Q(s.AuxiliaryData1) + "]" : Q(s.AuxiliaryData));
                if ((s.SampleType & SampleType.Trigger) != 0) samples.Add("trigger", s.Trigger.ToString());
            }

            // subject and description come from the end of the file, so header goes last
            var o = new List<string>();
            o.Add("\"idfVersion\":" + h.Version);
            o.Add("\"datetime\":" + Q(h.Time.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture)));
            o.Add("\"scrPix\":[" + h.CalibrationArea.Width + "," + h.CalibrationArea.Height + "]");
            o.Add("\"subject\":" + Q(h.User)); o.Add("\"description\":" + Q(h.Trial));
            o.Add("\"sampleInterval\":" + h.SampleInterval);
            o.Add("\"headDist\":" + h.HeadDistance);
            o.Add("\"scrSz\":[" + h.StimulusGeometry.Width + "," + h.StimulusGeometry.Height + "]");
            o.Add("\"stimulusPath\":" + Q(h.StimulusPath));
            o.Add("\"mirrored\":[" + (h.MirroredHorizontal ? 1 : 0) + "," + (h.MirroredVertical ? 1 : 0) + "]");
            o.Add("\"diameterFactor\":" + N(h.Units.DiameterFactor));
            CDataUnit u = h.Units;
            o.Add("\"units\":[" + string.Join(",", Array.ConvertAll(new[] { u.EyeX, u.EyeY, u.DiameterX, u.DiameterY, u.GazeX, u.GazeY, u.HeadPosition, u.HeadOrientation }, x => ((int)x).ToString())) + "]");
            o.Add("\"calMethod\":" + Q(h.CalibrationMethod)); o.Add("\"calQuality\":" + N(h.CalibrationQuality));
            if (!v9) o.Add("\"calPoints\":" + Q(h.CalibrationPoints));
            else
            {
                o.Add("\"computerName\":" + Q(h.SystemID)); o.Add("\"osVersion\":" + Q(h.OperatingSystem)); o.Add("\"iViewVersion\":" + Q(h.IviewXVersion));
                o.Add("\"filters\":[" + (h.HeuristicEnabled ? 1 : 0) + "," + h.HeuristicLength + "," + (h.BilateralEnabled ? 1 : 0) + "," + (h.SmoothGazeCursorEnabled ? 1 : 0) + "," + h.SmoothGazeCursorMinSaccadeLength + "," + h.SmoothGazeCursorMaxDispersion + "]");
                o.Add("\"separatorType\":" + (int)h.SeparatorType); o.Add("\"trialCount\":" + h.TrialCount); o.Add("\"needsPlaneFile\":" + (h.NeedsPlaneFile ? 1 : 0));
                var c = new List<string>();
                foreach (CFileHeader.CalibrationPointInfo p in h.CalibrationDetails)
                    foreach (Point2Df q in new[] { p.Position, p.RawDataLeft, p.RawDataRight, p.DeviationLeft, p.DevialtionRight }) { c.Add(N(q.x)); c.Add(N(q.y)); }
                o.Add("\"calDetails\":[" + string.Join(",", c.ToArray()) + "]");
                o.Add("\"calCoeffL\":[" + string.Join(",", h.NumOfCoefficentsLeft.ConvertAll<string>(P2).ToArray()) + "]");
                o.Add("\"calCoeffR\":[" + string.Join(",", h.NumOfCoefficentsRight.ConvertAll<string>(P2).ToArray()) + "]");
            }
            File.WriteAllText(Path.ChangeExtension(idf, ".json"), "{\"header\":{" + string.Join(",\n", o.ToArray()) + "},\n\"samples\":" + samples.Json() + ",\n\"msgs\":" + msgs.Json() + "}\n");
        }
        Console.WriteLine("{0}: {1} samples, {2} messages", Path.GetFileName(idf), nSamp, nMsg);
    }

    // ---------------------------------------------------------------- synthetic files
    // every field gets its own (random) value, so that a mix-up cannot go unnoticed
    static Random rnd = new Random(1);
    static void Str(BinaryWriter w, string s)
    {
        if (s.Length < 255) w.Write((byte)s.Length);
        else { w.Write((byte)255); w.Write((ushort)s.Length); }
        w.Write(Encoding.GetEncoding(28591).GetBytes(s));
    }
    static void Dbl(BinaryWriter w, int n) { for (int i = 0; i < n; i++) w.Write(rnd.NextDouble() * 2000 - 500); }
    static void Time(BinaryWriter w, ulong t) { w.Write((uint)(t >> 32)); w.Write((uint)t); }

    static void Make(string dir, string name, int v, int nEye, int nCR, bool ball, bool head, bool aux, bool trig, string cols, string path, double factor, int nSamp)
    {
        string file = Path.Combine(dir, name + ".idf");
        using (var w = new BinaryWriter(File.Create(file)))
        {
            foreach (int x in new[] { v, 1421161663, 1680, 1050 }) w.Write(x);
            Str(w, "C5");
            if (v < 9) Str(w, "some points");
            else { Dbl(w, 50); w.Write(3); Dbl(w, 6); w.Write(nEye - 1); Dbl(w, 2 * (nEye - 1)); }
            w.Write(0.75);
            foreach (int x in new[] { 1, 0, 4000, 700, 474, 297 }) w.Write(x);
            Str(w, path);
            if (v >= 9)
            {
                Str(w, "PC-LAB-1"); Str(w, "6.1"); Str(w, "2.8.26");
                foreach (int x in new[] { 0, 3, 1, 0, 80, 20, 2, 7, 1, 0 }) w.Write(x);
            }
            Str(w, cols);
            foreach (int x in factor == 1 ? new[] { 0, 0, 0, 0, 0, 0, 1, 4 } : new[] { 2, 0, 1, 3, 4, 0, 3, 1 }) w.Write(x);
            w.Write(factor);
            for (int i = 0; i < nSamp; i++)
            {
                ulong t = 0xFFFFFFFFUL - 40000 + (ulong)i * 4000;       // crosses the 32-bit boundary
                uint set = (uint)(1 + i / 20);
                if (i % 20 == 0)
                {
                    w.Write((byte)'M'); Time(w, t);
                    Str(w, i == 20 ? "long " + new string('S', 295) : "# Message: SME \u00e5 " + i + ".jpg");
                    if (v >= 8) w.Write(set + 50);
                }
                w.Write((byte)'S'); Time(w, t); w.Write(set); w.Write(rnd.Next(100)); w.Write(rnd.Next(5000));
                if (v >= 9) { w.Write((byte)rnd.Next(256)); w.Write((byte)rnd.Next(256)); w.Write((byte)rnd.Next(256)); }
                for (int e = 0; e < nEye; e++) Dbl(w, 4 + 2 * nCR);
                for (int e = 0; e < nEye; e++) { Dbl(w, 2); w.Write(rnd.Next(-1, 4)); if (v >= 9) Dbl(w, 1); }
                if (head) Dbl(w, 6);
                if (head || ball) Dbl(w, 6 * nEye);
                if (aux) { Str(w, new string("SMEx"[i % 4], rnd.Next(4))); if (v >= 9) Str(w, new string('E', i % 3)); }
                if (trig) w.Write(rnd.Next(65536));
            }
            w.Write((byte)'E'); Str(w, "subject 1"); Str(w, "a description");
        }
        WriteReference(file);
    }

    static void Main(string[] a)
    {
        if (a.Length < 2 || a[0] != "make") { foreach (string f in a) WriteReference(f); return; }
        string d = a[1]; int n = a.Length > 2 ? int.Parse(a[2]) : 45;
        string b = "TimeStamp SetNum Quality ", L = "LPupX LPupY LPupDX LPupDY LCr0X LCr0Y ", R = "RPupX RPupY RPupDX RPupDY RCr0X RCr0Y ", GL = "LGX LGY ", GR = "RGX RGY ";
        string L2 = L + "LCr1X LCr1Y ", R2 = R + "RCr1X RCr1Y ", H = "HX HY HZ Ha Hb Hc ", E = "LEyeball REyeball ";
        Make(d, "v7_left", 7, 1, 1, false, false, false, false, b + L + GL, "", 1, n);
        Make(d, "v7_bino_aux_trig", 7, 2, 1, false, false, true, true, b + L + R + GL + GR + "Trig Aux ", "", 1, n);
        Make(d, "v8_right", 8, 1, 2, false, false, false, false, b + R2 + GR, "C:\\stim", 1, n);
        Make(d, "v8_remote_aux", 8, 2, 2, true, true, true, false, b + L2 + R2 + E + GL + GR + H + "Aux ", "", 0.05, n);
        Make(d, "v9_left_aux", 9, 1, 1, false, false, true, false, b + L + GL + "Aux ", "", 1, n);
        Make(d, "v9_right", 9, 1, 1, false, false, false, false, b + R + GR, "C:\\stim", 1, n);
        Make(d, "v9_bino_nocr", 9, 2, 0, false, false, false, false, b + "LPupX LPupY RPupX RPupY " + GL + GR, "", 0.05, n);
        Make(d, "v9_bino_trig", 9, 2, 1, false, false, false, true, b + L + R + GL + GR + "Trig ", "", 1, n);
        Make(d, "v9_eyeball", 9, 1, 1, true, false, false, false, b + L + "LEyeball " + GL, "", 1, n);
        Make(d, "v9_head", 9, 1, 1, false, true, false, false, b + L + GL + H, "", 1, n);
        Make(d, "v9_oneeyeball", 9, 2, 1, true, false, false, false, b + L + R + "LEyeball " + GL + GR, "", 1, n);
        Make(d, "v9_remote", 9, 2, 2, true, true, true, true, b + L2 + R2 + E + GL + GR + H + "Trig Aux ", "C:\\stim", 0.05, n);
    }
}
