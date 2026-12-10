"""Immutable generated-file receipts. No arbitrary writes or public downloads."""
from pathlib import Path
import json,os,re,secrets,hashlib,subprocess,zipfile,xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parent/'artifacts'

def runtime():
    import sys
    python=Path(os.environ.get('OTTO_DOCUMENT_PYTHON',sys.executable))
    if not python.is_file():raise ValueError('The document Python environment is unavailable.')
    return python,Path(__file__).with_name('presentation_writer.py')

def create_presentation(args):
    folder=None
    try:
        from attachments import resolve
        source=resolve([args['source_attachment_id']])[0]
        slides=args['slides']
        if not isinstance(slides,list) or not 1<=len(slides)<=20:raise ValueError('Supply 1–20 slides.')
        for s in slides:
            if not isinstance(s,dict) or not isinstance(s.get('title'),str) or not 1<=len(s['title'])<=85:raise ValueError('Each slide needs a title of 1–85 characters.')
            if not isinstance(s.get('body'),str) or not 1<=len(s['body'])<=850 or len(s['body'].splitlines())>10:raise ValueError('Slide body must be concise: at most 850 characters and 10 lines.')
            if len(str(s.get('notes','')))>4000 or len(str(s.get('source_page','')))>100:raise ValueError('Slide notes/source reference too long.')
        node,module=runtime();uid=secrets.token_hex(16);ROOT.mkdir(mode=0o700,exist_ok=True);folder=ROOT/uid;folder.mkdir(mode=0o700)
        spec={'slides':slides,'source_name':source['name'],'source_attachment_id':source['id']}
        path=folder/'spec.json';path.write_text(json.dumps(spec), encoding="utf-8");path.chmod(0o600)
        proc=subprocess.run([str(node),str(module),str(path)],capture_output=True,timeout=120)
        if proc.returncode:raise RuntimeError('The renderer failed; no downloadable artifact has been verified.')
        target=folder/'presentation.pptx'
        with zipfile.ZipFile(target) as z:
            if z.testzip():raise ValueError('PowerPoint ZIP integrity failed.')
            parts=[n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+.xml',n)]
            if len(parts)!=len(slides):raise ValueError('PowerPoint slide count failed.')
            for n in z.namelist():
                if n.endswith('.xml'):ET.fromstring(z.read(n))
        if not all((folder/('slide-'+str(i+1)+'.png')).is_file() for i in range(len(slides))):raise ValueError('Slide rendering incomplete.')
        for p in folder.iterdir():p.chmod(0o600)
        receipt={'id':uid,'name':'presentation.pptx','size':target.stat().st_size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'slide_count':len(slides),'source_attachment_id':source['id'],'checks':{'zip_integrity':True,'xml_parse':True,'slide_count':True,'rendered_all_slides':True},'visual_review':'Not yet reviewed by a person or independent vision verifier.','download_url':'/api/artifacts/'+uid}
        (folder/'receipt.json').write_text(json.dumps(receipt), encoding="utf-8");(folder/'receipt.json').chmod(0o600)
        return dict(receipt,ok=True,verified_artifact=True,path=str(target),notice='The file exists and rendered. This does not certify source accuracy or visual quality. Never claim PowerPoint-app, visual-review, or content checks not actually performed.')
    except Exception as e:return {'ok':False,'error':str(e) if isinstance(e,(ValueError,RuntimeError)) else 'Artifact creation failed ('+type(e).__name__+'). No verified download is available.'}

def resolve_artifact(uid):
    if not re.fullmatch('[0-9a-f]{32}',uid):raise ValueError('Invalid artifact')
    folder=ROOT/uid;receipt=json.loads((folder/'receipt.json').read_text(encoding="utf-8"));name=receipt.get('name','presentation.pptx')
    if name not in {'presentation.pptx','paper.docx','document.pdf'}:raise ValueError('Invalid artifact kind')
    p=folder/name
    if folder.is_symlink() or p.is_symlink() or not p.resolve().is_relative_to(ROOT.resolve()):raise ValueError('Invalid artifact')
    if hashlib.sha256(p.read_bytes()).hexdigest()!=receipt['sha256']:raise ValueError('Artifact integrity changed')
    return p,receipt

def register():
    import tools
    tools.register_dynamic_tool({'type':'function','function':{'name':'create_presentation','description':'Create an actual editable .pptx from an uploaded reference after reading it. Supply concise sourced slide text; include a cover for multi-slide decks unless asked otherwise. The fixed local renderer checks ZIP/XML/slide count and renders PNGs. It returns a verified download receipt; no human visual/content review is implied.','parameters':{'type':'object','properties':{'source_attachment_id':{'type':'string'},'slides':{'type':'array','items':{'type':'object','properties':{'title':{'type':'string'},'body':{'type':'string'},'notes':{'type':'string'},'source_page':{'type':'string'}},'required':['title','body'],'additionalProperties':False}}},'required':['source_attachment_id','slides'],'additionalProperties':False}}},create_presentation,approval=False)

def unsupported_assurance(paragraph,source):
    if re.search(r'\b(?:ensuring|guarantee[sd]?)\b',source,re.I):return False
    for clause in re.split(r'[.!?;]',paragraph):
        for match in re.finditer(r'\b(?:ensuring|guarantee[sd]?)\b',clause,re.I):
            prefix=clause[:match.start()].lower().split()[-10:]
            if any(w in {'not','no','cannot',"can't","doesn't","don't","never","without"} for w in prefix):continue
            if 'rather than' in ' '.join(prefix):continue
            return True
    return False

def create_paper(args):
    try:
        from attachments import resolve
        from document_reader import extract
        source=resolve([args['source_attachment_id']])[0];text=extract(source['path'],150000)
        if not text:raise ValueError('A readable source document is required.')
        normalized=' '.join(text.split()).casefold();sections=args['sections'];title=args['title']
        if not isinstance(title,str) or not 1<=len(title)<=150 or not isinstance(sections,list) or not 1<=len(sections)<=12:raise ValueError('Supply a title and 1–12 sections.')
        total=0;citations=0;word_count=0;analyses=0
        if len(sections)<2:raise ValueError('A paper needs at least two substantive sections, including limitations or uncertainty. A few summary bullets are not a professional paper.')
        if not any(re.search(r'limit|uncertain|caveat',s.get('heading',''),re.I) for s in sections):raise ValueError('Include a limitations or uncertainty section grounded in what the source does not establish.')
        for s in sections:
            if not isinstance(s.get('heading'),str) or not 1<=len(s['heading'])<=120 or not isinstance(s.get('paragraphs'),list):raise ValueError('Each section needs a heading and paragraphs.')
            for p in s['paragraphs']:
                if not isinstance(p.get('text'),str) or not 1<=len(p['text'])<=5000:raise ValueError('Paragraph text is missing or too long.')
                if p.get('kind')=='analysis':analyses+=1
                if unsupported_assurance(p['text'],text):raise ValueError('The paper asserts a guarantee the source does not establish. Replace it with qualified analysis; a plan or fallback does not prove readiness.')
                total+=len(p['text']);word_count+=len(p['text'].split());quote=p.get('quote','')
                if len(p['text'].split())<20:raise ValueError('Develop each paragraph with reasoning. One-line fact fragments are not a professional paper.')
                if p.get('kind')=='source_fact' and not quote:raise ValueError('Sourced factual paragraphs require an exact supporting source quote.')
                if quote:
                    if len(quote)<12 or ' '.join(quote.split()).casefold() not in normalized:raise ValueError('A supporting quote is absent from the uploaded source. No document was published.')
                    if not p.get('source_page'):raise ValueError('A source locator is required for each citation.')
                    if Path(source['path']).suffix.lower()=='.pdf':
                        if str(p['source_page']).isdigit():p['source_page']='PDF page '+str(p['source_page'])
                        match=re.fullmatch(r'PDF page (\d+)',p['source_page'],re.I)
                        if not match:raise ValueError('PDF citations must use an exact locator such as PDF page 1.')
                        page_text=extract(source['path'],50000,int(match[1]),1)
                        if ' '.join(quote.split()).casefold() not in ' '.join(page_text.split()).casefold():raise ValueError('The quote does not occur on its cited PDF page.')
                    citations+=1
        if not analyses:raise ValueError('Separate sourced facts from at least one paragraph of qualified analysis. Citations do not establish every inference in a paragraph.')
        if word_count<160:raise ValueError('The paper is too short: develop at least 160 words of sourced explanation and analysis, without adding unsupported facts or filler.')
        if total>45000 or not citations:raise ValueError('Draft must contain 1–45,000 characters and at least one verified source quotation.')
        python,_=runtime()
        uid=secrets.token_hex(16);ROOT.mkdir(mode=0o700,exist_ok=True);folder=ROOT/uid;folder.mkdir(mode=0o700)
        spec=dict(args,source_name=source['name']);path=folder/'spec.json';path.write_text(json.dumps(spec), encoding="utf-8");path.chmod(0o600)
        run=subprocess.run([str(python),str(Path(__file__).with_name('paper_writer.py')),str(path)],capture_output=True,timeout=180)
        if run.returncode:raise RuntimeError('The Word builder or render checks failed. No verified paper download is available.')
        info=json.loads(run.stdout);target=folder/'paper.docx'
        with zipfile.ZipFile(target) as z:
            if z.testzip():raise ValueError('Word ZIP integrity failed')
            for n in z.namelist():
                if n.endswith('.xml'):ET.fromstring(z.read(n))
        for p in folder.rglob('*'):
            if p.is_file():p.chmod(0o600)
        receipt={'id':uid,'name':'paper.docx','size':target.stat().st_size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'page_count':info['pages'],'word_count':word_count,'footnotes':info['footnotes'],'source_attachment_id':source['id'],'checks':{'zip_integrity':True,'xml_parse':True,'native_footnotes':True,'supporting_quotes_present':True,'rendered_all_pages':True},'visual_review':'Pending independent review. Quote presence does not prove every claim is supported.','download_url':'/api/artifacts/'+uid}
        (folder/'receipt.json').write_text(json.dumps(receipt), encoding="utf-8");(folder/'receipt.json').chmod(0o600)
        return dict(receipt,ok=True,verified_artifact=True,path=str(target),notice='Draft only. Structure, rendering and exact source-quote presence are checked. Argument quality, source accuracy, citation locator accuracy and publication suitability require review.')
    except Exception as e:return {'ok':False,'error':str(e) if isinstance(e,(ValueError,RuntimeError)) else 'Paper creation failed ('+type(e).__name__+'). No verified draft is available.'}

def register_paper():
    import tools
    paragraph={'type':'object','properties':{'text':{'type':'string'},'kind':{'type':'string','enum':['source_fact','analysis']},'quote':{'type':'string'},'source_page':{'type':'string'}},'required':['text','kind'],'additionalProperties':False}
    tools.register_dynamic_tool({'type':'function','function':{'name':'create_paper','description':'Create a professional Word draft grounded in an attached reference. Use at least 160 words, at least two substantive sections including limitations, and developed paragraphs of at least 20 words. Follow the requested length when it is longer. Use a clear thesis and explain reasoning without filler. Never invent facts, references, quotations, authors, dates or DOI/URLs. Each source_fact paragraph needs an exact supporting quote and source_page locator. Native footnotes cite the supplied source. Include at least one analysis paragraph, clearly distinguishing interpretation from source facts. Avoid filler such as critical/essential and claims that a date or fallback ensures completion. State what evidence is missing. Returns a verified draft receipt after structural/quote/footnote/render checks; independent editorial review remains required.','parameters':{'type':'object','properties':{'source_attachment_id':{'type':'string'},'title':{'type':'string'},'sections':{'type':'array','items':{'type':'object','properties':{'heading':{'type':'string'},'paragraphs':{'type':'array','items':paragraph}},'required':['heading','paragraphs'],'additionalProperties':False}}},'required':['source_attachment_id','title','sections'],'additionalProperties':False}}},create_paper,approval=False)

def create_pdf(args):
    try:
        title=args['title'];sections=args['sections']
        if not isinstance(title,str) or not 1<=len(title)<=180:raise ValueError('Supply a PDF title of 1–180 characters.')
        if not isinstance(sections,list) or not 1<=len(sections)<=20:raise ValueError('Supply 1–20 PDF sections.')
        total=0
        for section in sections:
            if not isinstance(section,dict) or not isinstance(section.get('heading'),str) or len(section['heading'])>120 or not isinstance(section.get('body'),str) or not section['body'].strip():raise ValueError('Each PDF section needs a heading and non-empty text.')
            total+=len(section['heading'])+len(section['body'])
        if total>30000:raise ValueError('Keep this PDF within 30,000 characters.')
        source_id=args.get('source_attachment_id')
        if source_id:
            from attachments import resolve
            resolve([source_id])
        python,_=runtime()
        uid=secrets.token_hex(16);ROOT.mkdir(mode=0o700,exist_ok=True);folder=ROOT/uid;folder.mkdir(mode=0o700);path=folder/'spec.json';path.write_text(json.dumps(args), encoding="utf-8");path.chmod(0o600)
        run=subprocess.run([str(python),str(Path(__file__).with_name('pdf_writer.py')),str(path)],capture_output=True,timeout=120)
        if run.returncode:raise RuntimeError('The PDF builder or page-render check failed. No verified PDF download is available.')
        info=json.loads(run.stdout);target=folder/'document.pdf'
        if not target.read_bytes().startswith(b'%PDF-'):raise ValueError('PDF signature check failed.')
        receipt={'id':uid,'name':'document.pdf','size':target.stat().st_size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'page_count':info['page_count'],'source_attachment_id':source_id,'checks':{'pdf_parse':True,'readable_page_text':True,'rendered_all_pages':info['rendered_pages']==info['page_count']},'download_url':'/api/artifacts/'+uid,'visual_review':'Independent content and visual review still required.'}
        for p in folder.rglob('*'):
            if p.is_file():p.chmod(0o600)
        (folder/'receipt.json').write_text(json.dumps(receipt), encoding="utf-8");(folder/'receipt.json').chmod(0o600)
        return dict(receipt,ok=True,verified_artifact=True,path=str(target),notice='The PDF exists and every page rendered. This does not certify factual accuracy. Offer the download in chat; do not open it or save an extra copy elsewhere unless the user asks.')
    except Exception as e:return {'ok':False,'error':str(e) if isinstance(e,(ValueError,RuntimeError)) else 'PDF creation failed ('+type(e).__name__+'). No verified download is available.'}

def register_pdf():
    import tools
    tools.register_dynamic_tool({'type':'function','function':{'name':'create_pdf','description':'Create an actual downloadable PDF from text requested by the user. Read any attached source first; preserve its facts and do not invent citations. Supply a title and sections. A fixed local builder parses the PDF and renders all pages. Returns a verified in-chat download link; no independent factual/visual review is implied. Never automatically download, open or save extra copies outside Otto unless the user asks.','parameters':{'type':'object','properties':{'title':{'type':'string'},'sections':{'type':'array','items':{'type':'object','properties':{'heading':{'type':'string'},'body':{'type':'string'}},'required':['heading','body'],'additionalProperties':False}},'source_attachment_id':{'type':'string'}},'required':['title','sections'],'additionalProperties':False}}},create_pdf,approval=False)
