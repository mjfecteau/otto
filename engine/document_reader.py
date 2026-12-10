"""Bounded extraction of untrusted reference files; no external transfer."""
import re,zipfile,xml.etree.ElementTree as ET
from pathlib import Path

def local(tag):return tag.rsplit('}',1)[-1]
def xml(z,name):
    info=z.getinfo(name)
    if info.file_size>4_000_000:raise ValueError('An expanded document part exceeds the safe reading limit.')
    raw=z.read(info)
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Document entity declarations are unsupported.')
    return ET.fromstring(raw)
def strings(node):return ''.join(n.text or '' for n in node.iter() if local(n.tag)=='t')
def extract(path,limit=24000,page_start=1,page_count=None):
    path=Path(path);suffix=path.suffix.lower();parts=[]
    if suffix=='.pdf':
        from pypdf import PdfReader
        r=PdfReader(str(path))
        if r.is_encrypted:raise ValueError('This PDF is encrypted. Supply an unlocked copy.')
        start=max(0,page_start-1);end=len(r.pages) if page_count is None else min(len(r.pages),start+page_count)
        for i in range(start,end):
            value=r.pages[i].extract_text() or ''
            parts.append(f'[PDF page {i+1} of {len(r.pages)}]\n'+(value.strip() or '[No extractable text on this page. A visual/OCR reading is required; do not infer its contents.]'))
            if sum(map(len,parts))>limit:break
        if end<len(r.pages):parts.append(f'[More pages available: {end+1}–{len(r.pages)}]')
    elif suffix in ('.docx','.pptx','.xlsx','.odt'):
        with zipfile.ZipFile(path) as z:
            if len(z.infolist())>2000 or sum(x.file_size for x in z.infolist())>100_000_000:raise ValueError('Expanded document exceeds safe reading limits.')
            names=set(z.namelist())
            if suffix=='.docx':
                tree=xml(z,'word/document.xml')
                parts=['[Word document]\n'+'\n'.join(strings(n) for n in tree.iter() if local(n.tag)=='p')]
            elif suffix=='.odt':
                tree=xml(z,'content.xml');parts=['\n'.join(''.join(n.itertext()) for n in tree.iter() if local(n.tag) in ('p','h'))]
            elif suffix=='.pptx':
                slides=sorted((n for n in names if re.fullmatch(r'ppt/slides/slide\d+\.xml',n)),key=lambda n:int(re.search(r'(\d+)\.xml$',n)[1]))
                for i,name in enumerate(slides,1):
                    tree=xml(z,name);parts.append(f'[Slide {i}]\n'+'\n'.join(strings(n) for n in tree.iter() if local(n.tag)=='p'))
                    if sum(map(len,parts))>limit:break
            else:
                shared=[]
                if 'xl/sharedStrings.xml' in names:shared=[strings(n) for n in xml(z,'xl/sharedStrings.xml') if local(n.tag)=='si']
                sheet_names={}
                if 'xl/workbook.xml' in names and 'xl/_rels/workbook.xml.rels' in names:
                    rels={r.get('Id'):r.get('Target','') for r in xml(z,'xl/_rels/workbook.xml.rels')}
                    for sh in xml(z,'xl/workbook.xml').iter():
                        if local(sh.tag)=='sheet':
                            rid=next((v for k,v in sh.attrib.items() if local(k)=='id'),None);target=rels.get(rid,'')
                            sheet_names[('xl/'+target if not target.startswith('/') else target.lstrip('/'))]=sh.get('name','Sheet')
                sheets=sorted(n for n in names if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',n))
                for name in sheets:
                    rows=[]
                    for row in xml(z,name).iter():
                        if local(row.tag)!='row':continue
                        cells=[]
                        for cell in row:
                            if local(cell.tag)!='c':continue
                            kind=cell.get('t');value=next((n.text or '' for n in cell if local(n.tag)=='v'),'')
                            formula=next((n.text or '' for n in cell if local(n.tag)=='f'),None)
                            if kind=='s':value=shared[int(value)] if value.isdigit() and int(value)<len(shared) else '[Invalid shared-string reference]'
                            elif kind=='inlineStr':value=strings(cell)
                            elif kind=='b':value='TRUE' if value=='1' else 'FALSE'
                            if formula is not None:value='='+formula+' [cached value: '+(value or 'unavailable; not recalculated')+']'
                            cells.append(cell.get('r','?')+'='+value)
                        rows.append(' | '.join(cells))
                        if sum(map(len,rows))>limit:break
                    parts.append('[Worksheet '+sheet_names.get(name,name)+']\n'+'\n'.join(rows))
                    if sum(map(len,parts))>limit:break
    else:return None
    content='\n\n'.join(parts)
    if len(content)>limit:content=content[:limit]+'\n[Extraction truncated. This is a partial preview, not the complete source. Use read_attachment with a page range for further PDF pages.]'
    return content
