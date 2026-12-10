"""Readback and Python-test receipts for the original Mac engine backport."""
import hashlib,json,os,re,shlex,stat,sys

def directory_listing(path='.'):
    full=canonical(path)
    try:
        entries=sorted(os.listdir(full))[:200];details=[]
        for name in entries:
            try:
                info=os.lstat(os.path.join(full,name))
                kind='symlink' if stat.S_ISLNK(info.st_mode) else 'file' if stat.S_ISREG(info.st_mode) else 'directory' if stat.S_ISDIR(info.st_mode) else 'other'
                details.append({'name':name,'type':kind,'size_bytes':info.st_size if kind=='file' else None})
            except OSError:details.append({'name':name,'type':'unknown','size_bytes':None})
        return {'ok':True,'path':full,'entries':entries,'details':details}
    except OSError as e:return {'ok':False,'error':str(e)}

def text_tool_call(content,allowed):
    """Normalize a whole strict JSON action, never a partial/prose example."""
    if not isinstance(content,str):return None
    text=content.strip()
    if text.startswith('```') and text.endswith('```'):
        text=re.sub(r'^```(?:json)?\s*','',text).removesuffix('```').strip()
    prefixed=re.fullmatch(r'(read_file|write_file|edit_file|list_dir|run_shell)\s*(\{[\s\S]*\})',text)
    try:
        if prefixed:name,args=prefixed[1],json.loads(prefixed[2])
        else:
            value=json.loads(text)
            if not isinstance(value,dict):return None
            name,args=value.get('tool'),value.get('args',{})
    except (ValueError,TypeError):return None
    return (name,args) if isinstance(name,str) and name in allowed and isinstance(args,dict) else None

def canonical(path):
    return os.path.realpath(os.path.expanduser(str(path)))

def creation_target(request):
    # A quoted instruction is data. A quoted filename after an authored verb
    # is still a filename. Track the first explicit artifact, not invented ones.
    quoted=[m.span() for m in re.finditer(r'```[\s\S]*?```|"[^"\n]*"|(?<!\w)\x27[^\x27\n]*\x27(?!\w)',request)]
    extension=r'(?:txt|md|json|jsonl|csv|html|py|js|ts|css|xml|yaml|yml|ics|sql)'
    pattern=r'\b(?:create|write|save|generate)\s+(?:(?:the|a|an|new)\s+)?(?P<path>"[^"\n]+\.'+extension+r'"|\x27[^\x27\n]+\.'+extension+r'\x27|`[^`\n]+\.'+extension+r'`|[^\s,;\x27"`]+\.'+extension+r'\b)'
    for m in re.finditer(pattern,request,re.I):
        if not any(a<=m.start()<b for a,b in quoted):return m['path'].strip('"\x27`')
    return None

def same_target(target,path):
    if os.path.isabs(target):return canonical(target)==canonical(path)
    parts=os.path.normpath(target).split(os.sep)
    return '..' not in parts and canonical(path).split(os.sep)[-len(parts):]==parts

def python_test_passed(command,result):
    if not result.get('ok'):return False
    try:tokens=shlex.split(command)
    except ValueError:return False
    if len(tokens)>3 and tokens[0]=='cd' and tokens[2]=='&&':tokens=tokens[3:]
    if not tokens or any(x in {';','&&','||','|','>','>>'} for x in tokens):return False
    if any(x in {'-h','--help','--version'} for x in tokens):return False
    executable=os.path.basename(tokens[0]);args=tokens[1:];framework=None
    if executable=='pytest':framework='pytest'
    elif re.fullmatch(r'python(?:\d+(?:\.\d+)*)?',executable):
        while args and args[0] in {'-I','-B','-u'}:args=args[1:]
        if len(args)>=2 and args[0]=='-m' and args[1] in {'unittest','pytest'}:framework=args[1]
    text=str(result.get('stdout') or '')+'\n'+str(result.get('stderr') or '')
    if framework=='unittest':return bool(re.search(r'\bRan [1-9]\d* tests?\b',text) and re.search(r'^OK(?:\s*\([^\n]*\))?\s*$',text,re.M))
    if framework=='pytest':return bool(re.search(r'\b[1-9]\d* passed\b',text))
    return False

class CompletionChecks:
    def __init__(self,request,execution_requested=False):
        self.pending={}
        self.pending_hashes={}
        self.target=creation_target(request) if execution_requested else None
        self.target_seen=False
        self.tests_required=bool(execution_requested and re.search(r'\b(?:run|execute)\s+(?:(?:the|actual|provided|python|unit|unit[ -]tests?)\s+)*(?:tests?|unittest|pytest)\b',request,re.I) and re.search(r'\bpython|\bunittest\b|\bpytest\b',request,re.I))
        self.tests_passed=False
        self.test_paths=set()
    def observe(self,name,args,result):
        if not result.get('ok'):return
        if name=='write_file' and isinstance(args.get('content'),str):
            path=result.get('path') or args.get('path')
            if path:
                self.pending[canonical(path)]=args['content']
                self.pending_hashes.pop(canonical(path),None)
                if self.target and same_target(self.target,path):self.target_seen=True
        elif name=='edit_file' and result.get('verified') and result.get('sha256') and result.get('path'):
            path=canonical(result['path']);self.pending.pop(path,None);self.pending_hashes[path]=result['sha256']
            if self.target and same_target(self.target,path):self.target_seen=True
        elif name=='read_file':
            path=result.get('path') or args.get('path')
            if path:
                if os.path.basename(str(path)).startswith('test_') and str(path).endswith('.py'):self.test_paths.add(canonical(path))
                if self.target and same_target(self.target,path):self.target_seen=True
                path=canonical(path)
                if path in self.pending and not result.get('truncated') and result.get('content')==self.pending[path]:del self.pending[path]
                if path in self.pending_hashes and not result.get('truncated') and hashlib.sha256(str(result.get('content','')).encode('utf-8')).hexdigest()==self.pending_hashes[path]:del self.pending_hashes[path]
        elif name=='run_shell' and python_test_passed(str(args.get('command') or ''),result):self.tests_passed=True
    def outstanding(self):
        items=[]
        if self.target and not self.target_seen:items.append('The requested output has no successful saved-file receipt yet: '+self.target+'. Create the actual file using the authorized tools, then read it back.')
        paths=set(self.pending)|set(self.pending_hashes)
        if paths:items.append('Read back and compare the latest saved contents at these exact authorized paths: '+', '.join(sorted(paths)))
        if self.tests_required and not self.tests_passed:items.append('The requested Python tests have not run successfully. Run the actual unittest or pytest command using run_shell and inspect its result.')
        return '\n'.join(items)
    def repair_prompt(self):
        hint=''
        if self.tests_required and not self.tests_passed and self.test_paths:
            path=sorted(self.test_paths)[0]
            command=shlex.quote(sys.executable)+' -m unittest discover -s '+shlex.quote(os.path.dirname(path))+' -p '+shlex.quote(os.path.basename(path))+' -v'
            hint='\nA concrete test command for the test file you actually read is: '+command
        return ('The task is not verified or complete yet. A failed or refused read is not verification. '
                'Do not bypass a denied path; use only the exact authorized paths returned by successful writes. '
                'Do not claim tests passed without an actual successful test receipt. Use real function calls; quote paths containing spaces.\n'+self.outstanding()+hint)
    def incomplete_answer(self):
        return 'I cannot confirm this task is complete.\n'+self.outstanding()
