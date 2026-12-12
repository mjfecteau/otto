"""Frozen runtime: immutable assets and a separate private writable profile."""
import json,os,runpy,sys
from pathlib import Path

def configure_stdio():
    """Frozen Python ignores PYTHONIOENCODING; workers use a UTF-8 protocol."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', newline='')


def prepare():
    assets=Path(__file__).resolve().parent/'assets'
    root=Path(os.environ.get('OTTO_DATA_DIR') or Path.home()/'Library/Application Support/914 Labs/Otto-Candidate').expanduser().resolve()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.environ['OTTO_DATA_DIR']=str(root);os.environ['OTTO_ASSET_DIR']=str(assets)
    for sub in ['logs','memory/notes','Workspace']: (root/sub).mkdir(parents=True,exist_ok=True,mode=0o700)
    config=root/'config.json'
    if not config.exists():
        value=json.loads((assets/'config.example.json').read_text(encoding='utf-8'));value['workspace']=str(root/'Workspace')
        try:
            with os.fdopen(os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as stream:json.dump(value,stream,indent=2)
        except FileExistsError:pass
    memory=root/'memory/MEMORY.md'
    if not memory.exists():
        try:
            with os.fdopen(os.open(memory,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as stream:stream.write('# Otto memory\n')
        except FileExistsError:pass
    return root

if __name__=='__main__':
    configure_stdio()
    mode=sys.argv[1] if len(sys.argv)>1 else 'server'
    if mode not in {'server','agent','pulse','presentation_writer','paper_writer','pdf_writer','diagnose'}:raise SystemExit('Unknown Otto runtime mode')
    root=prepare()
    import trust_store
    trust=trust_store.configure()
    if mode=='diagnose':print(json.dumps({'application':'Otto','version':'1.2.0','frozen':bool(getattr(sys,'frozen',False)),'python':sys.version.split()[0],'trust_store':trust,'profile_writable':os.access(root,os.W_OK)}))
    else:
        sys.argv=[mode]+sys.argv[2:];runpy.run_module(mode,run_name='__main__')
