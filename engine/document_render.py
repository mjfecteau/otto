"""Render actual Office/PDF files with installed, independent system tools."""
from pathlib import Path
import os, shutil, subprocess, tempfile
from pypdf import PdfReader
from pdf2image import convert_from_path

def render_pdf(path, output):
    path, output = Path(path), Path(output)
    pages = len(PdfReader(path, strict=True).pages)
    if not 1 <= pages <= 40:
        raise ValueError('Document must contain 1–40 pages.')
    output.mkdir(exist_ok=True)
    images = convert_from_path(str(path), dpi=100, fmt='png', output_folder=str(output), paths_only=True, timeout=90)
    if len(images) != pages:
        raise ValueError('Not every page rendered.')
    for i, image in enumerate(images, 1):
        target = output / ('page-%d.png' % i)
        Path(image).replace(target)
    return pages

def render_office(path, output):
    path, output = Path(path), Path(output)
    binary = os.environ.get('OTTO_SOFFICE') or shutil.which('soffice') or shutil.which('libreoffice')
    if not binary:
        raise ValueError('Install LibreOffice to validate Office-file rendering. No verified Office download is available.')
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='otto-office-') as profile:
        result = subprocess.run([binary, '-env:UserInstallation='+Path(profile).as_uri(), '--headless', '--convert-to', 'pdf', '--outdir', str(output), str(path)], capture_output=True, timeout=120)
    pdf = output / (path.stem + '.pdf')
    if result.returncode or not pdf.is_file():
        raise ValueError('LibreOffice did not produce a readable PDF.')
    return render_pdf(pdf, output)
