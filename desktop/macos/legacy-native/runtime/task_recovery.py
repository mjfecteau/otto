"""Bounded tool recovery and literal, read-before-edit file replacements."""
import hashlib,json,os,re,stat,threading
from pathlib import Path
from file_io import atomic_write_bytes

_reads={}
_lock=threading.Lock()
def digest(data):return hashlib.sha256(data).hexdigest()
def remember_read(path,content,truncated=False):
    full=os.path.realpath(os.path.expanduser(path))
    if not truncated:
        with _lock:_reads[full]=digest(content.encode('utf-8'))

def edit_file(path,old_text,new_text,expected_count=1):
    full=os.path.realpath(os.path.expanduser(path));home=os.path.realpath(str(Path.home()))
    if not full.startswith(home+os.sep):return {'ok':False,'refused':True,'error':'Edit is outside the existing home-directory write boundary.'}
    if not isinstance(old_text,str) or not old_text or not isinstance(new_text,str):return {'ok':False,'error':'Provide non-empty literal old_text and string new_text.'}
    if type(expected_count) is not int or expected_count<1:return {'ok':False,'error':'expected_count must be a positive integer.'}
    try:
        info=os.stat(full)
        if not stat.S_ISREG(info.st_mode) or info.st_size>1_000_000:return {'ok':False,'error':'Choose a small existing UTF-8 text file.'}
        raw=Path(full).read_bytes();text=raw.decode('utf-8')
        with _lock:receipt=_reads.get(full)
        if receipt!=digest(raw):return {'ok':False,'error':'READ_BEFORE_EDIT: read the complete current file first; it may have changed.'}
        matches=text.count(old_text)
        if matches!=expected_count:return {'ok':False,'error':f'Literal text matched {matches} times; expected {expected_count}. Read the file and use exact, unambiguous text.'}
        if old_text==new_text:return {'ok':False,'error':'The replacement would not change the file.'}
        updated=text.replace(old_text,new_text);data=updated.encode('utf-8')
        if Path(full).read_bytes()!=raw:return {'ok':False,'error':'The file changed during preparation; read it again.'}
        atomic_write_bytes(full,data)
        if Path(full).read_bytes()!=data:return {'ok':False,'error':'The edited file did not match the saved content.'}
        with _lock:_reads[full]=digest(data)
        return {'ok':True,'path':full,'replacements':matches,'bytes':len(data),'sha256':digest(data),'verified':True}
    except (OSError,UnicodeError) as e:return {'ok':False,'error':str(e)}

def plan_only(text):
    text=str(text or '')
    promise=re.search(r"\b(?:I will|I['’]ll|I am going to|I['’]m going to|let me)\s+(?:now\s+)?(?:try|proceed|use|do|create|write|edit|fix|run|read|change|update|check|save|make)\b|\bhere['’]?s (?:the |my )?plan\b",text,re.I)
    finished=re.search(r'\bI (?:have )?(?:created|wrote|saved|updated|fixed|repaired|completed|finished|verified)\b|\btests? (?:have )?passed\b',text,re.I)
    return bool(promise and not finished)

class RecoveryState:
    def __init__(self,enabled=True):
        self.enabled=enabled;self.failures={};self.denied=set();self.last_error='';self.failed_pending=False;self.mutation_succeeded=False;self.nudges=0
    def signature(self,name,args):return name+':'+json.dumps(args,sort_keys=True,ensure_ascii=False)
    def before_call(self,name,args):
        key=self.signature(name,args)
        if key in self.denied:return {'ok':False,'not_approved':True,'retry_blocked':True,'error':'This action was denied. Do not retry or bypass it.'}
        if self.failures.get(key,0)>=2:return {'ok':False,'retry_blocked':True,'error':'The identical action already failed twice. Change approach instead of repeating it.'}
        return None
    def observe(self,name,args,result):
        key=self.signature(name,args)
        if result.get('ok'):
            if name in {'write_file','edit_file'}:self.mutation_succeeded=True;self.failed_pending=False
            elif name=='run_shell':self.failed_pending=False
            return None
        if result.get('not_approved') or result.get('refused'):
            self.denied.add(key)
            return 'That action was refused or not approved. Do not repeat or bypass it. Continue only with other explicitly allowed work, or report what remains incomplete.'
        self.failures[key]=self.failures.get(key,0)+1;self.failed_pending=True
        self.last_error=str(result.get('error') or result.get('stderr') or 'Tool failed')[:600]
        return ('The tool failed; it did not finish this step. Inspect the error and change approach. '
                'Do not repeat an identical failing command. For existing text files use read_file followed by edit_file with exact strings; avoid nested shell quoting. '
                'edit_file requires path, old_text and new_text, not content. For reading use read_file, for listing use list_dir; do not explore parent folders. '
                'For computations, write a small Python script and run its quoted path. Never invent success or bypass a refusal.\nActual error: '+self.last_error)
    def needs_followup(self,text):return self.enabled and (self.failed_pending or (plan_only(text) and not self.mutation_succeeded))
    def followup(self):
        self.nudges+=1
        return ('The user asked for completed work, not another plan. Continue using actual tools, then verify the result. '
                'Use edit_file for literal text edits after reading. Do not retry denied actions. If you cannot finish within the allowed scope, state that it is incomplete.\n'+self.last_error)
    def incomplete_answer(self):return 'I could not complete and verify the requested action.'+ (' Last tool error: '+self.last_error if self.last_error else '')
