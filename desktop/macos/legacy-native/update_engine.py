"""Apply a version-checked code-only update, preserving all private Otto data."""
import datetime,hashlib,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path
FILES={'agent.py','tools.py','conversation.py','legacy_completion.py','task_recovery.py','file_io.py','brains.py','server.py','index.html','session_context.py','model_transport.py'}
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def update(payload,dest):
    payload=Path(payload);dest=Path(dest)
    manifest=json.loads((payload/'update-manifest.json').read_text(encoding='utf-8'))
    if set(manifest)!=FILES:raise ValueError('Unexpected update file list')
    for name,rule in manifest.items():
        source=payload/name;target=dest/name
        if source.is_symlink() or not source.is_file() or digest(source)!=rule['sha256']:raise ValueError('Invalid bundled code: '+name)
        if target.is_symlink():raise ValueError('Preserved symbolic link: '+name)
        if target.exists() and digest(target) not in rule['accepted']+[rule['sha256']]:raise ValueError('Preserved modified source: '+name)
    changed=[name for name in sorted(FILES) if not (dest/name).exists() or digest(dest/name)!=manifest[name]['sha256']]
    if not changed:return {'changed':[],'backup':None,'restart_required':False}
    # A running agent may still import code. Wait until its task has ended.
    processes=subprocess.run(['/bin/ps','-axo','command='],capture_output=True,text=True,check=True).stdout
    if any(str(dest/'agent.py') in line and 'python' in line.lower() for line in processes.splitlines()):raise ValueError('An Otto task is still running; finish it before updating')
    backup=dest/'code-backups'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f');backup.mkdir(parents=True)
    existed={name:(dest/name).exists() for name in changed}
    for name in changed:
        if existed[name]:shutil.copy2(dest/name,backup/name)
    staged={};applied=[]
    try:
        for name in changed:
            fd,tmp=tempfile.mkstemp(prefix='.otto-update-',dir=dest)
            staged[name]=tmp
            with os.fdopen(fd,'wb') as f:
                f.write((payload/name).read_bytes());f.flush();os.fsync(f.fileno())
            os.chmod(tmp,(dest/name).stat().st_mode & 0o777 if existed[name] else 0o644)
        # Helpers precede the agent entry point.
        for name in sorted(changed,key=lambda n:n=='agent.py'):
            os.replace(staged[name],dest/name);applied.append(name)
        for name in changed:
            if digest(dest/name)!=manifest[name]['sha256']:raise ValueError('Post-update mismatch: '+name)
    except BaseException:
        for name in reversed(applied):
            if existed[name]:
                fd,tmp=tempfile.mkstemp(prefix='.otto-rollback-',dir=dest)
                try:
                    with os.fdopen(fd,'wb') as f:
                        f.write((backup/name).read_bytes());f.flush();os.fsync(f.fileno())
                    os.chmod(tmp,(backup/name).stat().st_mode & 0o777)
                    os.replace(tmp,dest/name)
                finally:Path(tmp).unlink(missing_ok=True)
            else:(dest/name).unlink(missing_ok=True)
        raise
    finally:
        for tmp in staged.values():Path(tmp).unlink(missing_ok=True)
    return {'changed':changed,'backup':str(backup),'restart_required':'server.py' in changed}
if __name__=='__main__':
    try:print(json.dumps(update(Path(__file__).resolve().parent,Path.home()/'Otto')))
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
