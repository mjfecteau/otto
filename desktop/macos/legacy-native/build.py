"""Build the native arm64 Mac update. Requires Xcode Command Line Tools."""
import argparse,hashlib,plistlib,shutil,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);args=p.parse_args();root=Path(__file__).resolve().parent
app=args.output/'Otto.app';contents=app/'Contents';resources=contents/'Resources';mac=contents/'MacOS'
if app.exists():raise SystemExit('Use an empty output directory')
mac.mkdir(parents=True);resources.mkdir();payload=resources/'Otto-Mac';shutil.copytree(root/'runtime',payload,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
for n in ['update_engine.py','update-manifest.json','install.sh','config.template.json']:shutil.copyfile(root/n,payload/n)
(payload/'memory').mkdir();(payload/'memory/MEMORY.md').write_text('# Otto memory\n\nDeveloped by 914 Labs.\n', encoding='utf-8');(payload/'tasks').mkdir()
shutil.copyfile(root/'Otto.icns',resources/'Otto.icns')
info={'CFBundleName':'Otto','CFBundleDisplayName':'Otto','CFBundleIdentifier':'com.mfecteau.otto','CFBundleExecutable':'Otto','CFBundleIconFile':'Otto.icns','CFBundlePackageType':'APPL','CFBundleShortVersionString':'1.0.2','CFBundleVersion':'4','LSMinimumSystemVersion':'13.0','NSHighResolutionCapable':True,'NSPrincipalClass':'NSApplication','NSAppTransportSecurity':{'NSAllowsLocalNetworking':True},'NSHumanReadableCopyright':'Developed by 914 Labs · https://914labs.dev/'}
(contents/'Info.plist').write_bytes(plistlib.dumps(info))
subprocess.run(['xcrun','swiftc',str(root/'Otto.swift'),'-o',str(mac/'Otto'),'-framework','Cocoa','-framework','WebKit','-O','-module-cache-path',str(args.output/'module-cache')],check=True)
subprocess.run(['codesign','--force','--sign','-','--identifier','com.mfecteau.otto',str(app)],check=True)
subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
print(app)
