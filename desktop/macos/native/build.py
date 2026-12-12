"""Build a self-contained native Mac candidate; optional Developer ID/notary profile."""
import argparse,hashlib,importlib.metadata,json,os,platform,plistlib,shutil,subprocess,sys,tempfile
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--identity');p.add_argument('--notary-profile');args=p.parse_args()
if sys.platform!='darwin':raise SystemExit('Build this candidate on macOS.')
root=Path(__file__).resolve().parents[3];output=args.output.expanduser().resolve()
if output.exists():raise SystemExit('Choose a fresh output directory.')
output.mkdir(parents=True);stage=output/'staging';stage.mkdir();assets=stage/'assets';assets.mkdir();engine=root/'engine';arch=platform.machine()
def run(*command):subprocess.run(list(map(str,command)),check=True,cwd=root)
for name in ['index.html','voice.js','config.example.json']:
 shutil.copyfile(engine/name,assets/name)
(assets/'writers').mkdir()
for name in ['presentation_writer.py','paper_writer.py','pdf_writer.py','document_render.py']:
 shutil.copyfile(engine/name,assets/'writers'/name)
(assets/'bin').mkdir();run('xcrun','swiftc',root/'desktop/macos/window-info.swift','-target',arch+'-apple-macos13.0','-O','-o',assets/'bin/window-info')
hidden=[]
for source in engine.rglob('*.py'):
 relative=source.relative_to(engine)
 if any(part in ('tests','workshop','__pycache__') for part in relative.parts):continue
 module=str(relative.with_suffix('')).replace(os.sep,'.').removesuffix('.__init__')
 hidden+=['--hidden-import',module]
pyinstaller=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--name','otto-engine','--target-arch',arch,'--distpath',stage/'dist','--workpath',stage/'work','--specpath',stage,'--paths',engine,'--add-data',str(assets)+':assets',*hidden]
for package in ['certifi','docx','pptx','reportlab']:pyinstaller+=['--collect-data',package]
pyinstaller+=['--collect-all','playwright',root/'desktop/macos/native/entry.py'];run(*pyinstaller)
app=output/'Otto Candidate.app';contents=app/'Contents';(contents/'MacOS').mkdir(parents=True);(contents/'Resources').mkdir()
shutil.copytree(stage/'dist/otto-engine',contents/'Resources/engine',symlinks=True)
run('xcrun','swiftc',root/'desktop/macos/native/Otto.swift','-target',arch+'-apple-macos13.0','-framework','Cocoa','-framework','WebKit','-O','-module-cache-path',stage/'swift-cache','-o',contents/'MacOS/Otto')
icon=root/'website/icons/otto.icns'
if not icon.is_file():
 source_icon=Path('/Applications/Otto.app/Contents/Resources/Otto.icns')
 if source_icon.is_file():icon=source_icon
if icon.is_file():shutil.copyfile(icon,contents/'Resources/Otto.icns')
info={'CFBundleName':'Otto Candidate','CFBundleDisplayName':'Otto Candidate','CFBundleIdentifier':'dev.914labs.otto.candidate','CFBundleExecutable':'Otto','CFBundlePackageType':'APPL','CFBundleShortVersionString':'1.2.0','CFBundleVersion':'1','LSMinimumSystemVersion':'13.0','NSHighResolutionCapable':True,'NSPrincipalClass':'NSApplication','NSAppTransportSecurity':{'NSAllowsLocalNetworking':True},'NSMicrophoneUsageDescription':'Record a short message only when you choose Record in Otto Voice. Audio is sent to OpenAI only after you choose Send.','NSAppleEventsUsageDescription':'Otto can use apps on your Mac to complete tasks you approve.','NSHumanReadableCopyright':'Developed by 914 Labs · https://914labs.dev/'}
if icon.is_file():info['CFBundleIconFile']='Otto.icns'
(contents/'Info.plist').write_bytes(plistlib.dumps(info))
notices=contents/'Resources/Third-party notices';notices.mkdir()
for package in ['certifi','PyInstaller','python-docx','python-pptx','reportlab','Pillow','pypdf','pdf2image','playwright']:
 try:dist=importlib.metadata.distribution(package)
 except importlib.metadata.PackageNotFoundError:continue
 for item in dist.files or []:
  if any(word in str(item).upper() for word in ('LICENSE','COPYING','NOTICE')) and '.dist-info/' in str(item):
   source=Path(dist.locate_file(item))
   if source.is_file():shutil.copyfile(source,notices/(package+'-'+source.name))
for candidate in [Path(sys.base_prefix)/'LICENSE.txt',Path(sys.base_prefix)/'Resources/Python.app/Contents/Resources/English.lproj/License.rtf']:
 if candidate.is_file():shutil.copyfile(candidate,notices/('Python-'+candidate.name));break
for attribute in ['com.apple.FinderInfo','com.apple.ResourceFork']:
 subprocess.run(['/usr/bin/xattr','-dr',attribute,str(app)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
identity=args.identity or '-'
if args.identity:
 # Sign nested native code before sealing the outer bundle.
 for path in sorted((contents/'Resources/engine').rglob('*'),key=lambda p:len(p.parts),reverse=True):
  if path.is_file() and not path.is_symlink():
   with path.open('rb') as stream:magic=stream.read(4)
   if magic in [b'\xcf\xfa\xed\xfe',b'\xfe\xed\xfa\xcf',b'\xca\xfe\xba\xbe',b'\xbe\xba\xfe\xca']:
    run('codesign','--force','--sign',identity,'--options','runtime','--timestamp',path)
 signing=['codesign','--force','--sign',identity,'--options','runtime','--timestamp',app]
else:signing=['codesign','--force','--sign','-',app]
run(*signing);run('codesign','--verify','--deep','--strict',app)
archive=output/('Otto-Candidate-Mac-'+arch+'.zip');run('/usr/bin/ditto','-c','-k','--keepParent',app,archive)
notarized=False
if args.notary_profile:
 if not args.identity:raise SystemExit('Notarization requires a Developer ID signing identity.')
 run('xcrun','notarytool','submit',archive,'--keychain-profile',args.notary_profile,'--wait')
 run('xcrun','stapler','staple',app);run('spctl','--assess','--type','execute','--verbose=2',app)
 archive.unlink();run('/usr/bin/ditto','-c','-k','--keepParent',app,archive);notarized=True
receipt={'app':str(app),'archive':str(archive),'architecture':arch,'python_bundled':True,'signature':'Developer ID' if args.identity else 'ad-hoc','notarized':notarized,'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'production_replaced':False,'developer':'914 Labs','optional_dependencies':'LibreOffice/Poppler and installed browser engines remain optional external runtimes; Forge code verification needs standalone Python.'}
(output/'build-receipt.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8');print(json.dumps(receipt))
