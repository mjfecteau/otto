"""Portable native DOCX and footnotes; fixed code, no generated execution."""
from pathlib import Path
import sys,json,os,tempfile
from lxml import etree
from docx import Document
from docx.shared import Inches,Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.part import Part
from docx.opc.packuri import PackURI
from document_render import render_office
def _staging(folder,suffix):
    # Build beside the destination (same filesystem, real suffix so
    # renderers recognise the format); publish with os.replace only
    # after verification, so the destination is never half-written.
    fd,name=tempfile.mkstemp(prefix='.otto-',suffix=suffix,dir=folder);os.close(fd)
    return Path(name)
def _publish(staged,target):
    with open(staged,'rb') as stream:os.fsync(stream.fileno())
    os.replace(staged,target)
spec_path=Path(sys.argv[1]);spec=json.loads(spec_path.read_text(encoding='utf-8'));folder=spec_path.parent
doc=Document();section=doc.sections[0];section.page_width=Inches(8.5);section.page_height=Inches(11)
section.top_margin=section.bottom_margin=section.left_margin=section.right_margin=Inches(1)
for name in ['Normal','Title','Heading 1','Heading 2','Footer']:
    st=doc.styles[name];st.font.name='Times New Roman';st.font.size=Pt(12 if name in ['Normal','Footer'] else 18 if name=='Title' else 15)
doc.add_heading(spec['title'],0);footnotes=OxmlElement('w:footnotes');count=0
for ident,kind in [(-1,'separator'),(0,'continuationSeparator')]:
    note=OxmlElement('w:footnote');note.set(qn('w:id'),str(ident));note.set(qn('w:type'),kind);p=OxmlElement('w:p');r=OxmlElement('w:r');r.append(OxmlElement('w:'+kind));p.append(r);note.append(p);footnotes.append(note)
for s in spec['sections']:
    doc.add_heading(s['heading'],1)
    for item in s['paragraphs']:
        paragraph=doc.add_paragraph(item['text'])
        if item.get('quote'):
            count+=1;ref=OxmlElement('w:footnoteReference');ref.set(qn('w:id'),str(count));paragraph.add_run()._r.append(ref)
            note=OxmlElement('w:footnote');note.set(qn('w:id'),str(count));p=OxmlElement('w:p');r=OxmlElement('w:r');t=OxmlElement('w:t');t.text=spec['source_name']+', '+item['source_page']+'.';r.append(t);p.append(r);note.append(p);footnotes.append(note)
part=Part(PackURI('/word/footnotes.xml'),'application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml',etree.tostring(footnotes,xml_declaration=True,encoding='UTF-8',standalone=True),doc.part.package)
doc.part.relate_to(part,'http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes')
footer=section.footer.paragraphs[0];footer.alignment=1;field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
target=folder/'paper.docx';staged=_staging(folder,'.docx')
try:
 doc.save(staged);pages=render_office(staged,folder/'rendered')
 _publish(staged,target)
finally:
 if staged.exists():staged.unlink()
print(json.dumps({'ok':True,'pages':pages,'footnotes':count}))
