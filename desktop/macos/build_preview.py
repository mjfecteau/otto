"""Build a reviewable ad-hoc app. Requires Python >=3.10; not a notarized installer."""
import os,plistlib,shutil,subprocess,sys
from pathlib import Path
if sys.platform!='darwin':raise SystemExit('This builder requires macOS.')
root=Path(__file__).resolve().parents[2];out=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else root/'dist/Otto Preview.app'
if out.exists():raise SystemExit('Output already exists; choose a fresh destination.')
resources=out/'Contents/Resources';binary=out/'Contents/MacOS/Otto';binary.parent.mkdir(parents=True);resources.mkdir()
engine=resources/'engine';engine.mkdir()
# Only Git-reviewed source is packaged. Runtime files and dependency environments never enter the bundle.
names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','engine'],cwd=root,text=True).splitlines()
for name in names:
    source=root/name
    if source.is_file() and source.suffix in ('.py','.html','.css','.js','.json','.sh','.md','.txt','.swift','.png') and not name.startswith('engine/tests/'):
        target=engine/Path(name).relative_to('engine');target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
shutil.copyfile(root/'desktop/macos/launch.py',resources/'launch.py')
# The Python path is explicit, never a downloaded or silently installed runtime.
python=os.environ.get('OTTO_PREVIEW_PYTHON',sys.executable)
import shlex
binary.write_text('#!/bin/sh\nexec '+shlex.quote(python)+' "$(dirname "$0")/../Resources/launch.py"\n', encoding="utf-8");binary.chmod(0o755)
info={'CFBundleName':'Otto Preview','CFBundleDisplayName':'Otto Preview','CFBundleIdentifier':'dev.914labs.otto.preview','CFBundleExecutable':'Otto','CFBundlePackageType':'APPL','CFBundleShortVersionString':'1.1.0','CFBundleVersion':'1','NSHumanReadableCopyright':'Developed by 914 Labs · https://914labs.dev/'}
(out/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
# Remove only Finder presentation metadata from this newly built output.
# Preserve quarantine, provenance and other security attributes.
for attribute in ('com.apple.FinderInfo', 'com.apple.ResourceFork'):
    subprocess.run(['/usr/bin/xattr','-dr',attribute,str(out)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
subprocess.run(['codesign','--force','--sign','-',str(out)],check=True)
subprocess.run(['codesign','--verify','--deep','--strict',str(out)],check=True)
archive=out.with_suffix('.zip')
if archive.exists():raise SystemExit('Archive output already exists; choose a fresh destination.')
subprocess.run(['/usr/bin/ditto','-c','-k','--keepParent',str(out),str(archive)],check=True)
print(out)
print(archive)
