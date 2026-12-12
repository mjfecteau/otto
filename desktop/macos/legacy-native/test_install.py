"""Exercise a new install without touching the user's home or launch services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipIf(os.name == 'nt', 'Unix shell installer')
class InstallTests(unittest.TestCase):
    def test_fresh_install_without_example_tasks_and_existing_install_refusal(self):
        source = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = root / 'payload'
            shutil.copytree(source / 'runtime', payload)
            for name in ('install.sh', 'config.template.json'):
                shutil.copyfile(source / name, payload / name)
            (payload / 'memory').mkdir()
            (payload / 'memory/MEMORY.md').write_text('# synthetic memory\n', encoding='utf-8')
            (payload / 'tasks').mkdir()
            destination = root / 'Installed Otto'
            environment = dict(os.environ, OTTO_INSTALL_DIR=str(destination), OTTO_SKIP_START='1')
            environment['PATH'] = str(Path(sys.executable).parent) + os.pathsep + environment['PATH']
            result = subprocess.run(['bash', str(payload / 'install.sh')], env=environment,
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((destination / 'venv/bin/python').exists())
            self.assertTrue((destination / 'server.py').is_file())
            self.assertEqual(json.loads((destination / 'config.json').read_text(encoding='utf-8'))['brains']['local']['base_url'], 'http://127.0.0.1:11434/v1')
            protected = {'auth.json': b'private account', 'config.json': b'private settings',
                         'logs/transcript-fixture.json': b'private history'}
            for name, content in protected.items():
                path = destination / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            before = (destination / 'agent.py').read_bytes()
            result = subprocess.run(['bash', str(payload / 'install.sh')], env=environment,
                                    capture_output=True, text=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((destination / 'agent.py').read_bytes(), before)
            for name, content in protected.items():
                self.assertEqual((destination / name).read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
