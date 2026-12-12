"""Frozen worker output must remain UTF-8 under Windows locale defaults."""
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

ENTRY = Path(__file__).resolve().parents[2] / 'desktop/macos/native/entry.py'
spec = importlib.util.spec_from_file_location('otto_frozen_entry', ENTRY)
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


class FrozenStdioTests(unittest.TestCase):
    def test_cp1252_console_is_reconfigured_for_unicode_worker_output(self):
        raw = [io.BytesIO() for _ in range(3)]
        streams = [io.TextIOWrapper(buffer, encoding='cp1252') for buffer in raw]
        try:
            with patch.object(entry.sys, 'stdin', streams[0]), \
                 patch.object(entry.sys, 'stdout', streams[1]), \
                 patch.object(entry.sys, 'stderr', streams[2]):
                entry.configure_stdio()
                value = 'I’m Otto — café 😀 中文\n'
                print(value, end='')
                streams[1].flush()
                self.assertEqual(raw[1].getvalue(), value.encode('utf-8'))
                self.assertTrue(all(stream.encoding == 'utf-8' for stream in streams))
        finally:
            for stream in streams:
                stream.close()

    def test_absent_gui_streams_do_not_break_startup(self):
        with patch.object(entry.sys, 'stdin', None), \
             patch.object(entry.sys, 'stdout', None), \
             patch.object(entry.sys, 'stderr', None):
            entry.configure_stdio()
