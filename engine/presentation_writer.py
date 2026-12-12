"""Fixed PowerPoint builder; user text is never executable code."""
from pathlib import Path
import sys, json, os, tempfile
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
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
spec_path=Path(sys.argv[1]); spec=json.loads(spec_path.read_text(encoding='utf-8')); folder=spec_path.parent
p=Presentation(); p.slide_width=Inches(13.333); p.slide_height=Inches(7.5)
def box(slide,x,y,w,h,text,size,bold=False):
    shape=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h)); tf=shape.text_frame; tf.word_wrap=True
    for i,line in enumerate(text.split('\n')):
        para=tf.paragraphs[0] if i==0 else tf.add_paragraph(); para.text=line
        para.font.name='Arial'; para.font.size=Pt(size); para.font.bold=bold; para.font.color.rgb=RGBColor.from_string('18342A')
for entry in spec['slides']:
    slide=p.slides.add_slide(p.slide_layouts[6]); slide.background.fill.solid();slide.background.fill.fore_color.rgb=RGBColor.from_string('FAF9F5')
    box(slide,.7,.5,11.9,1,entry['title'],30,True);box(slide,.7,1.8,11.9,4.5,entry['body'],21)
    box(slide,.7,6.8,11.9,.4,spec['source_name']+' / '+str(entry.get('source_page','source preview')),9)
    slide.notes_slide.notes_text_frame.text=str(entry.get('notes',''))+'\nSource: '+spec['source_name']+' '+str(entry.get('source_page',''))
target=folder/'presentation.pptx'; staged=_staging(folder,'.pptx')
try:
 p.save(staged); pages=render_office(staged,folder/'rendered')
 if pages!=len(spec['slides']):raise ValueError('Rendered slide count mismatch.')
 _publish(staged,target)
finally:
 if staged.exists():staged.unlink()
for i in range(1,pages+1):(folder/'rendered'/('page-%d.png'%i)).replace(folder/('slide-%d.png'%i))
print(json.dumps({'ok':True,'slides':len(spec['slides']),'rendered':True}))
