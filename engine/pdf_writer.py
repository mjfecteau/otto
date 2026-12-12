"""Fixed local PDF builder. User text is escaped and never executed."""
from pathlib import Path
import sys,json,html,os,tempfile
import reportlab
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,KeepTogether
from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from pypdf import PdfReader
from pdf2image import convert_from_path
spec_path=Path(sys.argv[1]);spec=json.loads(spec_path.read_text(encoding="utf-8"));folder=spec_path.parent
font=Path(reportlab.__file__).parent/'fonts/Vera.ttf';bold=font.with_name('VeraBd.ttf');pdfmetrics.registerFont(TTFont('OttoPDF',str(font)));pdfmetrics.registerFont(TTFont('OttoPDFBold',str(bold)))
all_text=spec['title']+' '+''.join(s['heading']+' '+s['body'] for s in spec['sections'])
for char in all_text:
 if not char.isspace() and ord(char) not in pdfmetrics.getFont('OttoPDF').face.charToGlyph:raise ValueError('The installed PDF font does not support one or more requested characters.')
styles=getSampleStyleSheet();styles.add(ParagraphStyle(name='OttoTitle',fontName='OttoPDFBold',fontSize=22,leading=28,textColor=colors.HexColor('#183b31'),spaceAfter=22));styles.add(ParagraphStyle(name='OttoHeading',fontName='OttoPDFBold',fontSize=13,leading=18,spaceBefore=14,spaceAfter=7,keepWithNext=True));styles.add(ParagraphStyle(name='OttoBody',fontName='OttoPDF',fontSize=10.5,leading=16,spaceAfter=9))
def clean(s):return html.escape(s).replace('\n','<br/>')
story=[Paragraph(clean(spec['title']),styles['OttoTitle'])]
for section in spec['sections']:
 story.append(Paragraph(clean(section['heading']),styles['OttoHeading']))
 for block in section['body'].split('\n\n'):
  if block.strip():story.append(Paragraph(clean(block),styles['OttoBody']))
def _staging(folder,suffix):
    # Build beside the destination (same filesystem, real suffix so
    # renderers recognise the format); publish with os.replace only
    # after verification, so the destination is never half-written.
    fd,name=tempfile.mkstemp(prefix='.otto-',suffix=suffix,dir=folder);os.close(fd)
    return Path(name)
def _publish(staged,target):
    with open(staged,'rb') as stream:os.fsync(stream.fileno())
    os.replace(staged,target)
def footer(canvas,doc):
 canvas.setFont('OttoPDF',8);canvas.setFillColor(colors.HexColor('#666666'));canvas.drawRightString(540,34,str(doc.page))
target=folder/'document.pdf';staged=_staging(folder,'.pdf')
try:
 doc=SimpleDocTemplate(str(staged),pagesize=(612,792),rightMargin=54,leftMargin=54,topMargin=54,bottomMargin=54,title=spec['title'],author='Otto | 914 Labs');doc.build(story,onFirstPage=footer,onLaterPages=footer)
 reader=PdfReader(staged,strict=True)
 if reader.is_encrypted or not 1<=len(reader.pages)<=30:raise ValueError('PDF page validation failed.')
 if not all((page.extract_text() or '').strip() for page in reader.pages):raise ValueError('PDF contains an unreadable page.')
 rendered=folder/'rendered';rendered.mkdir(exist_ok=True);images=convert_from_path(str(staged),dpi=100,fmt='png',output_folder=str(rendered),paths_only=True,timeout=45)
 if len(images)!=len(reader.pages):raise ValueError('PDF page rendering was incomplete.')
 _publish(staged,target)
finally:
 if staged.exists():staged.unlink()
print(json.dumps({'ok':True,'page_count':len(reader.pages),'rendered_pages':len(images)}))
