"""Explicit attachment reads; no arbitrary paths or implicit credential access."""
import attachments
from document_reader import extract

def read_attachment(args):
    try:
        f=attachments.resolve([args['attachment_id']])[0]
        content=extract(f['path'],24000,args.get('page_start',1),args.get('page_count',5))
        if content is None:return {'ok':False,'error':'This tool reads PDF, DOCX, PPTX, XLSX and ODT. Images use the selected brain’s vision path; plain text uses read_file.'}
        return {'ok':True,'name':f['name'],'content':content,'truncated':'[Extraction truncated.' in content,'source_attachment_id':f['id']}
    except Exception as e:return {'ok':False,'error':'Attachment reading failed ('+type(e).__name__+'). Supply a valid unlocked supported file; no content was inferred.'}

def register():
    import tools
    import artifacts
    artifacts.register()
    artifacts.register_paper()
    artifacts.register_pdf()
    tools.register_dynamic_tool({'type':'function','function':{'name':'read_attachment','description':'Read an uploaded PDF, Word, Excel or PowerPoint reference by attachment ID. PDF page_start/page_count let you inspect beyond its partial preview. Spreadsheet cell labels and formula cache limits are retained.','parameters':{'type':'object','properties':{'attachment_id':{'type':'string'},'page_start':{'type':'integer','minimum':1},'page_count':{'type':'integer','minimum':1,'maximum':10}},'required':['attachment_id'],'additionalProperties':False}}},read_attachment,approval=False)
