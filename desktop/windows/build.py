"""Build a self-contained Windows x64 candidate without modifying installed Otto."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('Build the Windows candidate on Windows.')
    root = Path(__file__).resolve().parents[2]
    output = args.output.resolve()
    if output.exists():
        parser.error('Choose a fresh output directory.')
    assets = output / 'staging/assets'
    assets.mkdir(parents=True)
    engine = root / 'engine'
    for name in ('index.html', 'voice.js', 'config.example.json'):
        shutil.copyfile(engine / name, assets / name)
    writers = assets / 'writers'
    writers.mkdir()
    for name in ('presentation_writer.py', 'paper_writer.py', 'pdf_writer.py', 'document_render.py'):
        shutil.copyfile(engine / name, writers / name)
    hidden = []
    for source in engine.rglob('*.py'):
        relative = source.relative_to(engine)
        if any(part in ('tests', 'workshop', '__pycache__') for part in relative.parts):
            continue
        module = '.'.join(relative.with_suffix('').parts).removesuffix('.__init__')
        hidden += ['--hidden-import', module]
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir',
               '--name', 'otto-engine', '--distpath', str(output / 'dist'),
               '--workpath', str(output / 'work'), '--specpath', str(output / 'staging'),
               '--paths', str(engine), '--add-data', str(assets) + os.pathsep + 'assets', *hidden]
    for package in ('certifi', 'docx', 'pptx', 'reportlab'):
        command += ['--collect-data', package]
    command += ['--collect-all', 'playwright', str(root / 'desktop/macos/native/entry.py')]
    subprocess.run(command, check=True, cwd=root)
    package = output / 'Otto Candidate'
    shutil.copytree(output / 'dist/otto-engine', package)
    shutil.copyfile(root / 'desktop/windows/Start-Otto.cmd', package / 'Start-Otto.cmd')
    shutil.copyfile(root / 'desktop/windows/README.md', package / 'README.md')
    notices = package / 'Third-party notices'
    notices.mkdir()
    for name in ('certifi', 'PyInstaller', 'python-docx', 'python-pptx', 'reportlab',
                 'Pillow', 'pypdf', 'pdf2image', 'playwright'):
        distribution = importlib.metadata.distribution(name)
        for item in distribution.files or []:
            if '.dist-info/' in str(item).replace('\\', '/') and any(word in str(item).upper() for word in ('LICENSE', 'COPYING', 'NOTICE')):
                source = Path(distribution.locate_file(item))
                if source.is_file():
                    shutil.copyfile(source, notices / (name + '-' + source.name))
    license_file = Path(sys.base_prefix) / 'LICENSE.txt'
    if license_file.is_file():
        shutil.copyfile(license_file, notices / 'Python-LICENSE.txt')
    archive = Path(shutil.make_archive(str(output / 'Otto-Candidate-Windows-x64'), 'zip', output, package.name))
    receipt = {'architecture': 'x64', 'python_bundled': True, 'developer': '914 Labs',
               'archive': str(archive), 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
               'signature': 'unsigned candidate', 'production_replaced': False}
    (output / 'build-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
