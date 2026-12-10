"""Development app launcher; uses an installed Python, never installs packages."""
import json, os, shutil, socket, subprocess, sys, time, urllib.error, urllib.request, webbrowser
from pathlib import Path

def main():
    assets=Path(__file__).resolve().parent/'engine'
    data=Path(os.environ.get('OTTO_DATA_DIR',Path.home()/'Library/Application Support/914 Labs/Otto-Preview')).resolve()
    data.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Copy only packaged source; private configuration and runtime records survive.
    for source in assets.rglob('*'):
        if source.is_file():
            target=data/source.relative_to(assets);target.parent.mkdir(parents=True,exist_ok=True)
            if not target.exists() or source.read_bytes()!=target.read_bytes(): shutil.copyfile(source,target)
    config=data/'config.json'
    if not config.exists():
        fd=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as stream:stream.write((data/'config.example.json').read_text(encoding='utf-8'))
    port=int(os.environ.get('PA_PORT','18766'))
    with socket.socket() as check:
        if check.connect_ex(('127.0.0.1',port))==0:
            raise SystemExit('Preview port is in use. Choose another PA_PORT; no existing service was changed.')
    env=dict(os.environ,PA_HOST='127.0.0.1',PA_PORT=str(port))
    with (data/'launcher.log').open('ab') as log:
        child=subprocess.Popen([sys.executable,str(data/'server.py')],cwd=data,env=env,stdout=log,stderr=log,start_new_session=True)
    (data/'preview.pid').write_text(str(child.pid), encoding="utf-8")
    for _ in range(100):
        if child.poll() is not None:raise SystemExit('Engine stopped; inspect launcher.log.')
        try:
            with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/login',timeout=.5):pass
            webbrowser.open('http://127.0.0.1:'+str(port));return
        except (OSError,urllib.error.URLError):time.sleep(.1)
    raise SystemExit('Engine startup timed out; inspect launcher.log.')
if __name__=='__main__':main()
