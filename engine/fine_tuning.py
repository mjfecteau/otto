"""Otto tools for reviewed datasets and isolated MSI candidate adapters."""
import hashlib,json,os,re,subprocess,sys,time,uuid
from pathlib import Path
from runtime_paths import data_root
from file_io import atomic_write_text
ROOT=data_root()
JOBS=ROOT/'training-jobs'
REMOTE=os.environ.get('OTTO_TRAINING_ROOT','otto-training-staging')
HOST=os.environ.get('OTTO_TRAINING_HOST','edgexpert')
MODEL='HuggingFaceTB/SmolLM2-135M-Instruct'
MAX_DATA=4*1024*1024

def _write(path,value):
    path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w', encoding="utf-8") as stream:json.dump(value,stream,indent=2)

def _id(value):
    if not re.fullmatch(r'[a-f0-9]{24}',str(value)):raise ValueError('Invalid training job ID.')
    return value

def _job(value):return JOBS/_id(value)

def validate_examples(raw):
    if len(raw.encode())>MAX_DATA:raise ValueError('Dataset exceeds the 4 MB limit.')
    rows=[];seen=set()
    for number,line in enumerate(raw.splitlines(),1):
        if not line.strip():continue
        row=json.loads(line)
        if not isinstance(row,dict) or set(row)!={'prompt','response'} or not all(isinstance(v,str) and 0<len(v.strip())<=12000 for v in row.values()):raise ValueError('Line %d needs nonempty prompt and response strings.'%number)
        if re.search(r'\bsk-[A-Za-z0-9_-]{16,}|-----BEGIN .*PRIVATE KEY-----|(?i:api[_ -]?key|password)\s*[:=]\s*["\']?[A-Za-z0-9_/-]{12,}',json.dumps(row)):raise ValueError('Possible credential material: dataset rejected. No transfer or training occurred.')
        fingerprint=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
        if fingerprint not in seen:seen.add(fingerprint);rows.append(row)
    if not 8<=len(rows)<=5000:raise ValueError('Choose 8–5,000 distinct examples. Your chats are never imported automatically.')
    return rows

def prepare(args):
    import tools
    path=Path(args.get('dataset_path','')).expanduser().resolve()
    if tools._is_sensitive_path(path) or not path.is_file() or path.is_symlink():raise ValueError('Choose a regular JSONL dataset, not credentials or a directory.')
    if path.stat().st_size>MAX_DATA:raise ValueError('Dataset exceeds 4 MB.')
    rows=validate_examples(path.read_text(encoding="utf-8"));steps=args.get('max_steps',12)
    if isinstance(steps,bool) or not isinstance(steps,int) or not 1<=steps<=100:raise ValueError('Choose 1–100 training steps for this small preset.')
    job_id=uuid.uuid4().hex[:24];job=_job(job_id)
    value={'job_id':job_id,'state':'prepared','model':MODEL,'examples':len(rows),'max_steps':steps,'dataset_sha256':hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest(),'created_at':time.time(),'production_changed':False,'transfer_started':False}
    _write(job/'job.json',value);_write(job/'approved-dataset.json',rows)
    return {'ok':True,**value,'review':'Training sends this explicitly chosen dataset to your MSI, trains a separate LoRA adapter and evaluates held-out examples. Starting requires approval. No active model is replaced.'}

def _remote(op,payload):
    if op not in ('preflight','start','status','cancel'):raise ValueError('Invalid operation.')
    result=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',HOST,'python3',REMOTE+'/worker.py',op],input=json.dumps(payload),text=True,capture_output=True,timeout=30)
    if result.returncode:raise ValueError('MSI connection or isolated worker unavailable; no retry was scheduled. Inspect this job before retrying.')
    try:return json.loads(result.stdout)
    except ValueError:raise ValueError('MSI returned an invalid response. Inspect the existing job before retrying.')

def start(args):
    job=_job(args.get('job_id'));value=json.loads((job/'job.json').read_text(encoding="utf-8"))
    if value['state']!='prepared':return {'ok':False,'error':'This candidate was already submitted. Check its status to avoid duplicate training.'}
    rows=json.loads((job/'approved-dataset.json').read_text(encoding="utf-8"))
    actual=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
    if actual!=value['dataset_sha256']:raise ValueError('Prepared dataset changed; prepare a new reviewed job.')
    result=_remote('start',{'job_id':job.name,'examples':rows,'max_steps':value['max_steps']})
    if result.get('ok'):
        value.update(state='submitted',transfer_started=True);atomic_write_text(job/'job.json',json.dumps(value,indent=2),mode=0o600)
    return result

def status(args):
    job=_job(args.get('job_id'));value=json.loads((job/'job.json').read_text(encoding="utf-8"))
    if value['state']=='prepared':return {'ok':True,**value}
    return _remote('status',{'job_id':job.name})

def list_jobs(args):
    values=[]
    if JOBS.exists():
        for path in sorted(JOBS.glob('*/job.json')):
            value=json.loads(path.read_text(encoding="utf-8"));values.append({k:value[k] for k in ('job_id','state','model','examples','max_steps')})
    return {'ok':True,'jobs':values,'note':'Prepared jobs have not been transferred. Use fine_tune_status for the remote state.'}

def cancel(args):return _remote('cancel',{'job_id':_id(args.get('job_id'))})

def review(args):
    result=status(args)
    if result.get('state')!='evaluated':return {'ok':False,'error':'A completed, exported and evaluated candidate is required before review.'}
    return {'ok':True,'job_id':args['job_id'],'evaluation':result['evaluation'],'artifact_dir':result['artifact_dir'],'promotion_approved':False,'production_changed':False,'next':'Matthew must review held-out metrics and coding acceptance tests, then choose a separate deployment/import step. This adapter does not replace the Ollama model automatically.'}

HANDLERS={'fine_tune_prepare':prepare,'fine_tune_start':start,'fine_tune_status':status,'fine_tune_list':list_jobs,'fine_tune_cancel':cancel,'fine_tune_review':review}
def _def(name,description,props,required):return {'type':'function','function':{'name':name,'description':description,'parameters':{'type':'object','properties':props,'required':required}}}
DEFS=[_def('fine_tune_prepare','Validate an explicitly chosen JSONL prompt/response dataset and prepare a reviewed small website/app LoRA candidate. Local only; never imports chats.',{'dataset_path':{'type':'string'},'max_steps':{'type':'integer','minimum':1,'maximum':100}},['dataset_path'])]
for name,description in [('fine_tune_start','Approval required: send the selected dataset to MSI and start a bounded separate LoRA candidate. Never replaces production.'),('fine_tune_status','Read training state and held-out evaluation metrics for a candidate.'),('fine_tune_cancel','Stop only the identified isolated training job.'),('fine_tune_review','Read comparison and export evidence for Matthew to review; no model promotion.')]:
    DEFS.append(_def(name,description,{'job_id':{'type':'string'}},['job_id']))
DEFS.append(_def('fine_tune_list','List local prepared/submitted candidate IDs without dataset contents.',{},[]))
def register_tools(toolmod,cfg=None,log=None):
    for definition in DEFS:
        name=definition['function']['name']
        def handler(args,name=name):
            try:return HANDLERS[name](args)
            except (ValueError,OSError,json.JSONDecodeError,subprocess.TimeoutExpired):return {'ok':False,'error':'Training request failed validation or MSI is unavailable. No active model was replaced. Inspect the job before retrying.'}
        toolmod.register_dynamic_tool(definition,handler,approval=name in ('fine_tune_start','fine_tune_cancel'))
    if log:log('Fine-tuning: prepare, approval-gated MSI training, status and candidate review registered')
