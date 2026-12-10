import sys,json,time,io,hashlib
from pathlib import Path
root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=True);engine=Path(__file__).resolve().parents[1]/'engine';sys.path.insert(0,str(engine))
import artifacts,attachments
from docx import Document
out=root/'document-smoke';out.mkdir(exist_ok=True);attachments.ROOT=out/'attachments';artifacts.ROOT=out/'artifacts'
source=Document();source.add_heading('Synthetic Project Cedar',0);source.add_paragraph('The project owner is Jordan and the budget is USD 1250. The venue is undecided. This is a synthetic testing fixture, not a real project or verified operational record.');buf=io.BytesIO();source.save(buf);data=buf.getvalue();ref=attachments.store_stream(io.BytesIO(data),len(data),'synthetic-source.docx')
source_fact='The supplied synthetic reference identifies Jordan as the project owner and gives a budget of USD 1250. It also describes the venue as undecided. These statements are fixture inputs, rather than independently confirmed observations about a real project, its finances, its delivery status or its participants.'
analysis='The fixture supports preparing a short planning summary, but it does not describe a schedule, supplier commitments, security requirements or completion evidence. A reviewer would need those details before using this draft to make a practical decision. Keeping the stated facts separate from interpretation makes the limits visible and avoids presenting an illustrative budget as a confirmed commitment. The document generation check evaluates file structure and rendering, not the truth of a real project.'
limits='The available source does not establish that work has begun or that any proposed activity will succeed. It provides no implementation logs, transaction evidence or independent review. This generated draft should therefore remain a test artifact. Its owner name and budget are synthetic inputs used to exercise citations and document delivery, and they should not be carried into operational records or described as verified financial information.'
cases={
 'presentation':lambda:artifacts.create_presentation({'source_attachment_id':ref['id'],'slides':[{'title':'Synthetic Project Cedar','body':'Owner: Jordan\nBudget: USD 1250\nVenue: undecided','notes':'Synthetic source facts only.','source_page':'Source paragraph 1'},{'title':'Evidence limits','body':'No delivery or security outcome is established.\nThis file tests generation and rendering.','notes':'Review the source before making decisions.','source_page':'Source paragraph 1'}]}),
 'paper':lambda:artifacts.create_paper({'source_attachment_id':ref['id'],'title':'Synthetic Project Cedar review','sections':[{'heading':'Source facts and interpretation','paragraphs':[{'text':source_fact,'kind':'source_fact','quote':'The project owner is Jordan and the budget is USD 1250.','source_page':'Source paragraph 1'},{'text':analysis,'kind':'analysis'}]},{'heading':'Limitations','paragraphs':[{'text':limits,'kind':'analysis'}]}]}),
 'pdf':lambda:artifacts.create_pdf({'title':'Synthetic Project Cedar','sections':[{'heading':'Facts','body':'Owner: Jordan. Budget: USD 1250. The venue is undecided.'}]})}
results={}
for name,fn in cases.items():
 start=time.monotonic();value=fn();value['wall_seconds']=time.monotonic()-start
 if value.get('ok'):
  path,receipt=artifacts.resolve_artifact(value['id']);assert hashlib.sha256(path.read_bytes()).hexdigest()==receipt['sha256'];results[name]={k:value[k] for k in ['ok','name','size','sha256','checks','wall_seconds']};results[name]['folder']=str(path.parent)
 else:results[name]=value
 print(json.dumps({'case':name,'result':results[name]}),flush=True)
(root/'document-smoke-results.json').write_text(json.dumps(results,indent=2)+'\n', encoding="utf-8")
if not all(v.get('ok') for v in results.values()):raise SystemExit(1)
