import os,stat,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tools
class AvailableFileTests(unittest.TestCase):
    def test_cloud_placeholder_read_and_edit_fail_before_open(self):
        metadata=SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_flags=0x40000060,st_size=80)
        path=os.path.join(tools.HOME,'synthetic-placeholder.txt')
        with patch.object(tools.os,'stat',return_value=metadata),patch('builtins.open',side_effect=AssertionError('Cloud content must not be read')):
            self.assertIn('cloud placeholder',tools.read_file(path)['error'])
            self.assertIn('cloud placeholder',tools.edit_file(path,'old','new')['error'])
    def test_search_reports_unavailable_coverage_without_reading_cloud_data(self):
        metadata=SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_flags=0x40000060,st_size=80)
        with patch.object(tools.os,'stat',return_value=metadata),patch('builtins.open',side_effect=AssertionError('Cloud content must not be read')):
            result=tools.search_files('marker',os.path.join(tools.HOME,'synthetic-placeholder.txt'))
        self.assertTrue(result['ok']);self.assertEqual(result['skipped_unavailable'],1);self.assertEqual(result['count'],0);self.assertIn('Only available',result['coverage'])
    def test_fifo_read_is_refused_without_hanging(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'pipe';os.mkfifo(path)
            self.assertIn('not a regular file',tools.read_file(str(path))['error'])
    def test_oversized_text_is_refused_before_content_open(self):
        metadata=SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_flags=0,st_size=10_000_001)
        with patch.object(tools.os,'stat',return_value=metadata),patch('builtins.open',side_effect=AssertionError('Oversized content must not be read')):
            self.assertIn('bounded text-read limit',tools.read_file('/synthetic/large.txt')['error'])
