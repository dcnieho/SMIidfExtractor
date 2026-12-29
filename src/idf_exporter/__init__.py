"""Read SMI data files (.idf): from iView X, and from SMI's Eye Tracking Glasses.

See idf_exporter.reader for what the functions return, and readme.md for the file formats.
"""
from .reader import (IDFError, export_idf, export_rmf, export_synced_gaze, export_timestamp_xml,
                     export_timestamps, read_idf, read_rmf, read_scene_camera, read_timestamp_xml,
                     read_timestamps, sync_gaze_to_video)

__all__ = ["IDFError", "export_idf", "export_rmf", "export_synced_gaze", "export_timestamp_xml",
           "export_timestamps", "read_idf", "read_rmf", "read_scene_camera", "read_timestamp_xml",
           "read_timestamps", "sync_gaze_to_video"]
