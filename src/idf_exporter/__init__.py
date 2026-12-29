"""Read SMI data files (.idf): from iView X, and from SMI's Eye Tracking Glasses.

See idf_exporter.reader for what the functions return, and readme.md for the file formats.
"""
from .reader import (IDFError, export_rmf, export_synced, read_idf, read_rmf, read_timestamp_xml, read_timestamps,
                     sync_to_video)

__all__ = ["IDFError", "export_rmf", "export_synced", "read_idf", "read_rmf", "read_timestamp_xml",
           "read_timestamps", "sync_to_video"]
