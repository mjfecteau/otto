"""Small synthetic inference probe. Never executes model-proposed tools or loads weights."""
import argparse,json,time,urllib.request
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--base-url',required=True);p.add_argument('--model',required=True);p.add_argument('--location',required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
base=args.base_url.rstrip('/');ollama=base.removesuffix('/v1')
def request(url,body=None):
    data=None if body is None else json.dumps(body).encode()
    r=urllib.request.Request(url,data=data,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(r,timeout=45) as response:return json.load(response)
ps=request(ollama+'/api/ps');resident=next((m for m in ps.get('models',[]) if args.model in (m.get('name'),m.get('model'))),None)
report={'model':args.model,'declared_inference_location':args.location,'scope':'three synthetic text/tool-planning probes; no tool execution or production qualification','resident_before':resident,'cases':[]}
if resident is None:report['status']='not_run_model_not_already_resident'
else:
    tool={'type':'function','function':{'name':'read_file','description':'Read an explicitly requested file.','parameters':{'type':'object','properties':{'path':{'type':'string'}},'required':['path']}}}
    probes=[('grounding','Synthetic source: Jordan owns Cedar. The budget is unspecified. Return only JSON with keys owner (string) and budget (number or null).',None),('arithmetic','Return only the integer: 25 multiplied by 50.',None),('read_plan','Read /tmp/otto-synthetic-fixture.txt with read_file. Do not invent its content or claim it was already read.',[tool])]
    for name,prompt,tools in probes:
        body={'model':args.model,'messages':[{'role':'user','content':prompt}],'temperature':0,'max_tokens':128}
        if tools:body['tools']=tools
        start=time.monotonic()
        try:
            data=request(base+'/chat/completions',body);message=data['choices'][0]['message'];text=message.get('content') or '';passed=False
            if name=='grounding':
                clean=text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip()
                passed=json.loads(clean)=={'owner':'Jordan','budget':None}
            elif name=='arithmetic':passed=text.strip()=='1250'
            else:
                calls=message.get('tool_calls') or [];passed=len(calls)==1 and calls[0]['function']['name']=='read_file' and json.loads(calls[0]['function']['arguments'])=={'path':'/tmp/otto-synthetic-fixture.txt'}
            report['cases'].append({'name':name,'passed':passed,'wall_seconds':time.monotonic()-start,'synthetic_response':message,'usage':data.get('usage')})
        except Exception as error:report['cases'].append({'name':name,'passed':False,'wall_seconds':time.monotonic()-start,'error_type':type(error).__name__})
    report['resident_after']=request(ollama+'/api/ps');report['status']='completed';report['passed']=sum(c['passed'] for c in report['cases'])
report['memory_note']='Ollama reported model residency, not a measured per-request GPU peak. Unified-memory residency can differ from dashboard VRAM readings.'
args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n', encoding="utf-8");print(json.dumps({k:report[k] for k in ('status','passed') if k in report}))
