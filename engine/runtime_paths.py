"""Keep private state writable and packaged code/assets immutable."""
import os,sys
from pathlib import Path
SOURCE_ROOT=Path(__file__).resolve().parent
WORKERS={'server','agent','pulse','presentation_writer','paper_writer','pdf_writer'}
def data_root():return Path(os.environ.get('OTTO_DATA_DIR') or SOURCE_ROOT).expanduser().resolve()
def asset_path(name):return Path(os.environ.get('OTTO_ASSET_DIR') or SOURCE_ROOT)/name
def worker_command(module,*args):
    if module not in WORKERS:raise ValueError('Unknown Otto worker mode')
    if getattr(sys,'frozen',False):return [sys.executable,module,*map(str,args)]
    return [sys.executable,str(SOURCE_ROOT/(module+'.py')),*map(str,args)]
def document_command(module,spec):
    configured=os.environ.get('OTTO_DOCUMENT_PYTHON')
    if configured and Path(configured).resolve()!=Path(sys.executable).resolve():
        script=asset_path('writers/'+module+'.py') if getattr(sys,'frozen',False) else SOURCE_ROOT/(module+'.py')
        return [configured,str(script),str(spec)]
    return worker_command(module,spec)
