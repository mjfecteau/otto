import io,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import attachments,file_tasks,artifacts,agent

class FileTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.old=attachments.ROOT;attachments.ROOT=self.root/'uploads'
    def tearDown(self):attachments.ROOT=self.old;self.temp.cleanup()
    def save_zip(self,name,parts):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for k,v in parts.items():z.writestr(k,v)
        data=buf.getvalue();return attachments.store_stream(io.BytesIO(data),len(data),name)
    def test_spreadsheet_shared_strings_coordinates_and_formula_cache(self):
        r=self.save_zip('sheet.xlsx',{'xl/sharedStrings.xml':'<sst><si><t>Venue</t></si></sst>','xl/worksheets/sheet1.xml':'<worksheet><row><c r="A1" t="s"><v>0</v></c><c r="B2"><f>SUM(B3:B4)</f></c></row></worksheet>'})
        text=file_tasks.read_attachment({'attachment_id':r['id']})['content'];self.assertIn('A1=Venue',text);self.assertIn('B2==SUM(B3:B4)',text);self.assertIn('unavailable; not recalculated',text)
    def test_presentation_slides_sort_numerically_and_keep_boundaries(self):
        r=self.save_zip('deck.pptx',{f'ppt/slides/slide{i}.xml':f'<slide><p><t>Topic {i}</t></p></slide>' for i in (1,10,2)})
        text=file_tasks.read_attachment({'attachment_id':r['id']})['content'];self.assertLess(text.index('Topic 2'),text.index('Topic 10'));self.assertIn('[Slide 2]',text)
    def test_truncation_explicit_and_malformed_file_honest(self):
        r=self.save_zip('notes.docx',{'word/document.xml':'<doc><p><t>'+('Long source. '*4000)+'</t></p></doc>'})
        text=file_tasks.read_attachment({'attachment_id':r['id']})['content'];self.assertIn('[Extraction truncated.',text)
        bad=attachments.store_stream(io.BytesIO(b'bad'),3,'broken.pdf');self.assertFalse(file_tasks.read_attachment({'attachment_id':bad['id']})['ok'])
        materialized=attachments.messages_for_brain([{'role':'user','content':'Summarize','attachments':[bad['id']]}],'local','chat')
        self.assertIn('Do not claim its contents were read',materialized[0]['content'])
    def test_entity_declarations_rejected(self):
        r=self.save_zip('notes.docx',{'word/document.xml':'<!DOCTYPE doc [<!ENTITY secret "data">]><doc><p>&secret;</p></doc>'})
        self.assertFalse(file_tasks.read_attachment({'attachment_id':r['id']})['ok'])
    def test_unattached_reference_cannot_be_read_or_converted(self):
        file_tasks.register();state=agent.RunState()
        class Gate:
            def ask(self,*args):raise AssertionError('No approval expected')
        for name,a in [('read_attachment',{'attachment_id':'f'*32}),('create_presentation',{'source_attachment_id':'f'*32,'slides':[]})]:
            r=agent.execute_tool(name,a,Gate(),state);self.assertTrue(r.get('refused'),r)
    def test_failed_renderer_cannot_publish_receipt(self):
        r=self.save_zip('n.docx',{'word/document.xml':'<doc><p><t>Hi</t></p></doc>'})
        with patch.object(artifacts,'runtime',side_effect=ValueError('Renderer unavailable')):
            out=artifacts.create_presentation({'source_attachment_id':r['id'],'slides':[{'title':'Hi','body':'Hello'}]})
        self.assertFalse(out['ok']);self.assertNotIn('download_url',out)
    def test_artifact_download_integrity_and_traversal(self):
        with patch.object(artifacts,'ROOT',self.root/'artifacts'):
            for bad in ['../config.json','f'*31,'x'*32]:
                with self.assertRaises(ValueError):artifacts.resolve_artifact(bad)
            uid='a'*32;folder=artifacts.ROOT/uid;folder.mkdir(parents=True);(folder/'presentation.pptx').write_bytes(b'changed');(folder/'receipt.json').write_text(json.dumps({'sha256':'original'}))
            with self.assertRaises(ValueError):artifacts.resolve_artifact(uid)

class ArtifactCompletionTests(unittest.TestCase):
    def run_case(self,steps):
        from test_reliability import ScriptBrain,Log,Gate,message
        from types import SimpleNamespace
        b=ScriptBrain([message(text='Completed and saved to your Desktop. It passed rendering and speaker-notes checks.') for _ in range(6)])
        state=agent.RunState();messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Create one PowerPoint slide from this PDF.'}]
        answer=agent.run_loop(messages,state,{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local',tag='routine',model=None),Gate(),Log(),steps,False)
        self.assertIn('not produced a verified PowerPoint',answer);self.assertNotIn('saved to your Desktop',answer);self.assertNotIn('passed rendering',answer)
    def test_hallucinated_completion_without_tool_receipt_is_rejected(self):self.run_case(5)
    def test_step_limit_wrapup_cannot_claim_uncreated_deck(self):self.run_case(1)

class PaperEvidenceTests(unittest.TestCase):
    def test_invented_quote_cannot_be_published(self):
        with patch('attachments.resolve',return_value=[{'path':'source.pdf','name':'Brief','id':'a'*32}]),patch('document_reader.extract',return_value='Launch date: 18 January 2027.'):
            r=artifacts.create_paper({'source_attachment_id':'a'*32,'title':'Paper','sections':[{'heading':'Evidence','paragraphs':[{'kind':'source_fact','text':'This paragraph develops a claim about the supplied evidence with enough words to pass the paragraph structure check while testing an invented quotation.','quote':'An invented publication proved it.','source_page':'PDF page 1'}]},{'heading':'Limitations','paragraphs':[]}]})
        self.assertFalse(r['ok']);self.assertNotIn('download_url',r)
    def test_quote_on_wrong_page_cannot_be_published(self):
        with patch('attachments.resolve',return_value=[{'path':'source.pdf','name':'Brief','id':'a'*32}]),patch('document_reader.extract',side_effect=['Launch date: 18 January 2027.','Budget only on this page.']):
            r=artifacts.create_paper({'source_attachment_id':'a'*32,'title':'Paper','sections':[{'heading':'Evidence','paragraphs':[{'kind':'source_fact','text':'This paragraph explains that a launch date appears in the supplied reference and provides enough words to exercise the citation page check instead of the length check.','quote':'Launch date: 18 January 2027.','source_page':'PDF page 2'}]},{'heading':'Limitations','paragraphs':[]}]})
        self.assertFalse(r['ok']);self.assertIn('cited PDF page',r['error'])

class PaperEditorialTests(unittest.TestCase):
    def test_unsupported_guarantee_is_rejected_before_publish(self):
        paragraph={'kind':'source_fact','text':'The planned date is ensuring that every preparation will finish on time and every project participant will meet the schedule without any further evidence or review.','quote':'A launch date is planned.','source_page':'PDF page 1'}
        with patch('attachments.resolve',return_value=[{'path':'source.pdf','name':'Brief','id':'a'*32}]),patch('document_reader.extract',return_value='A launch date is planned.'):
            r=artifacts.create_paper({'source_attachment_id':'a'*32,'title':'Paper','sections':[{'heading':'Evidence','paragraphs':[paragraph]},{'heading':'Limitations','paragraphs':[]}]})
        self.assertFalse(r['ok']);self.assertIn('guarantee',r['error'])
    def test_paper_cannot_finish_with_only_a_hallucinated_completion(self):
        from test_reliability import ScriptBrain,Log,Gate,message
        from types import SimpleNamespace
        b=ScriptBrain([message(text='Your final paper is saved and checked.') for _ in range(5)])
        messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Draft a professional paper from this PDF.'}]
        answer=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local',tag='routine',model=None),Gate(),Log(),5,False)
        self.assertIn('not produced a verified Word paper',answer);self.assertNotIn('saved and checked',answer)

class AssuranceQualificationTests(unittest.TestCase):
    def test_negative_qualification_is_not_an_unsupported_guarantee(self):
        self.assertFalse(artifacts.unsupported_assurance('Naming a fallback does not guarantee that a booking exists.','A fallback is listed.'))
        self.assertTrue(artifacts.unsupported_assurance('This is ensuring a successful launch.','A launch date is planned.'))
