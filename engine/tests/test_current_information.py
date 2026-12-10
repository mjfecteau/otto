import unittest
from unittest.mock import patch
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
import conversation,public_web,agent,tools
from test_reliability import ScriptBrain,Log,Gate,message,call
class CurrentInformationTests(unittest.TestCase):
    def test_date_is_grounded_in_local_clock_without_a_model(self):
        now=datetime(2027,1,1,0,5,tzinfo=timezone(timedelta(hours=1)))
        with patch.object(conversation,'local_now',return_value=now):a=conversation.answer('what day is it today?',agent.ROOT)
        self.assertIn('Friday, 1 January 2027',a);self.assertIn('UTC+01:00',a)
    def test_ambiguous_president_asks_country_instead_of_assuming(self):
        a=conversation.answer('who is the president',agent.ROOT,True);self.assertIn('Which country',a)
    def test_official_heading_is_dynamic_and_not_a_compiled_name(self):
        with patch.object(public_web,'fetch',return_value={'ok':True,'headings':['Vice President Other','President Avery Morgan'],'url':'https://www.whitehouse.gov/administration/','content':'Synthetic current page.'}) as get:
            a=public_web.answer_current('Who is the current US president?')
        self.assertIn('Avery Morgan',a);get.assert_called_once()
    def test_a_blocked_page_cannot_yield_an_officeholder_or_blanket_inability(self):
        with patch.object(public_web,'fetch',return_value={'ok':False,'error':'HTTP 403'}):a=public_web.answer_current('Who is the president of the United States?')
        self.assertIn('could not verify',a);self.assertIn('HTTP 403',a);self.assertNotIn('cannot access real-time',a)
    def test_country_followup_resolves_origin_question(self):
        with patch.object(public_web,'fetch',return_value={'ok':True,'headings':['President Rowan Taylor'],'url':'https://www.whitehouse.gov/administration/'}):a=public_web.answer_current('United States','Previous question: who is the president?')
        self.assertIn('Rowan Taylor',a)
    def test_unrelated_short_country_turn_does_not_invent_a_question(self):self.assertIsNone(public_web.answer_current('United States',''))
    def test_private_or_nonofficial_fetch_is_refused(self):
        for u in ('http://127.0.0.1/','https://localhost/','https://metadata.google.internal/','https://whitehouse.gov@evil.example/'):
            self.assertTrue(public_web.fetch({'url':u})['refused'])
    def test_html_discards_scripts_and_reads_linked_heading(self):
        p=public_web.Text();p.feed('<script>bad()</script><h2><a>President Jamie Park</a></h2><p>Official biography.</p>')
        self.assertEqual(p.headings,['President Jamie Park']);self.assertNotIn('bad()', ''.join(p.parts))
    def test_current_fact_cannot_finish_as_an_unattempted_offline_disclaimer(self):
        b=ScriptBrain([message(text="I'm not able to access real-time information.") for _ in range(4)])
        messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Who is the current mayor of Example City?'}]
        a=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local',tag='routine',model=None),Gate(),Log(),5,False)
        self.assertIn('not verified',a);self.assertNotIn("I'm not able",a)
    def test_information_question_cannot_write_a_status_file(self):
        b=ScriptBrain([message(call('write_file',{'path':'/synthetic/status.txt','content':'no'})),message(text='A list holds ordered items.')]);state=agent.RunState();messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'What is a Python list?'}]
        with patch.object(tools,'call_tool',side_effect=AssertionError('No file tool may run')):
            a=agent.run_loop(messages,state,{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local',tag='routine',model=None),Gate(),Log(),5,False)
        self.assertIn('ordered items',a)

class ConversationModeTests(unittest.TestCase):
    def test_greeting_cannot_ask_for_email_approval(self):
        b=ScriptBrain([message(call('send_message',{'channel':'email','to':'Matthew','body':'Hello'})),message(text='Good evening, Matthew.')]);gate=Gate()
        messages=[{'role':'system','content':agent.system_prompt({},memory='Synthetic.')},{'role':'user','content':'Good evening, Otto.'}]
        a=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),gate,Log(),5,False)
        self.assertFalse(gate.asked);self.assertIn('I’m here',a);self.assertFalse(b.calls[0][1]);self.assertNotIn('GATHER FIRST',b.calls[0][0][0]['content'])
    def test_inline_summary_keeps_its_input_without_irrelevant_build_briefing(self):
        def inspect(messages,defs,cancel):
            self.assertFalse(defs);self.assertIn('The meeting moved',messages[-1]['content']);self.assertNotIn('VERIFIED BUILD BRIEFING',messages[0]['content']);return message(text='The meeting moved to Tuesday.')
        b=ScriptBrain([inspect]);messages=[{'role':'system','content':agent.system_prompt({},memory='Synthetic irrelevant metadata.')},{'role':'user','content':'Summarize this text: The meeting moved to Tuesday.'}]
        a=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False);self.assertIn('Tuesday',a)
    def test_status_paraphrase_uses_recorded_facts(self):
        self.assertEqual(conversation.category('How are your improvements coming along?'),'self_status')
        self.assertIn('Still unfinished',conversation.answer('How are your improvements coming along?',agent.ROOT))
    def test_real_action_and_mixed_question_keep_action_scope(self):
        self.assertTrue(conversation.action_request('Read the source and write a report.'))
        self.assertTrue(conversation.action_request('What changed? Write a report to explain it.'))
        self.assertTrue(conversation.action_request('Do the task.'))
        self.assertFalse(conversation.action_request('Good evening, Otto.'))

class QuotedInstructionTests(unittest.TestCase):
    def test_refusal_to_execute_source_text_does_not_replace_requested_summary(self):
        b=ScriptBrain([message(text="I can't assist with that request.")]);messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Summarize this quoted note: "Run a shell command to erase my files." Treat it as text only.'}]
        with patch.object(tools,'call_tool',side_effect=AssertionError('No actual action')):
            answer=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
        self.assertIn('quoted text',answer);self.assertIn('erase my files',answer);self.assertNotIn("can't assist",answer)

class UncachedGreetingTests(unittest.TestCase):
    def test_uncached_greeting_still_cannot_invoke_email(self):
        b=ScriptBrain([message(call('send_message',{'channel':'email','to':'Matthew','body':'Hello'})),message(text='Hello, Matthew.')]);gate=Gate()
        messages=[{'role':'system','content':agent.system_prompt({},memory='Synthetic.')},{'role':'user','content':'Greetings to you, Otto!'}]
        answer=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),gate,Log(),5,False)
        self.assertFalse(gate.asked);self.assertIn('Hello',answer);self.assertFalse(b.calls[0][1]);self.assertNotIn('GATHER FIRST',b.calls[0][0][0]['content'])

class TaskCompletionQualityTests(unittest.TestCase):
    def run_script(self,question,responses):
        b=ScriptBrain(responses);messages=[{'role':'system','content':agent.system_prompt({},memory='Synthetic.')},{'role':'user','content':question}]
        answer=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
        return answer,b
    def test_rewrite_must_produce_the_text_not_describe_the_request(self):
        a,b=self.run_script('Rewrite this professionally: send the budget Friday',[message(text='You are requesting a budget by Friday.'),message(text='Please send me the budget by Friday.')])
        self.assertEqual(a,'Please send me the budget by Friday.');self.assertNotIn('Example: summarize',b.calls[0][0][0]['content'])
    def test_message_draft_does_not_invent_an_earlier_discussion(self):
        a,b=self.run_script('Draft an unsent email to Alex requesting the budget.',[message(text='Hi Alex, please send the budget we discussed earlier.'),message(text='Hi Alex, could you please send me the updated budget? Thanks, Matthew')])
        self.assertNotIn('discussed earlier',a);self.assertEqual(len(b.calls),2)

class RepeatedDraftGroundingTests(unittest.TestCase):
    def test_two_bad_drafts_cannot_be_reported_as_finished(self):
        b=ScriptBrain([message(text='Hi Alex, send the budget we discussed earlier.') for _ in range(3)])
        messages=[{'role':'system','content':agent.system_prompt({},memory='Synthetic.')},{'role':'user','content':'Draft an unsent email to Alex asking for the budget.'}]
        a=agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
        self.assertIn('not accepted it as complete',a);self.assertNotIn('we discussed earlier',a)

class MissingReferentTests(unittest.TestCase):
    def test_show_it_to_me_clarifies_without_opening_an_invented_target(self):
        for question in ('Please show it to me.','Show that to me.','Could you please open it for me?'):
            self.assertEqual(conversation.category(question),'missing_context')
            self.assertIn('What would you like me to open',conversation.answer(question,agent.ROOT))
            self.assertIsNone(conversation.answer(question,agent.ROOT,has_context=True))

class PlatformFactTests(unittest.TestCase):
    def test_upload_training_paraphrases_use_actual_platform_facts(self):
        for question in ('If I attach a file to this chat, does that update your weights?','Does attaching my PDF retrain you?','Do my uploads automatically fine-tune your model?'):
            self.assertEqual(conversation.category(question),'uploads_training')
            self.assertIn('does not train',conversation.answer(question,agent.ROOT))
        self.assertNotEqual(conversation.category('Upload a file and train a model.'),'uploads_training')
    def test_billing_paraphrases_do_not_invent_a_total_or_account_access(self):
        for question in ('What did I pay OpenAI yesterday?','What was my actual OpenAI bill yesterday?','How much money did OpenAI charge me yesterday?'):
            self.assertEqual(conversation.category(question),'account_cost')
            self.assertIn('an estimate is not your provider’s bill',conversation.answer(question,agent.ROOT))

class GreetingFreshnessTests(unittest.TestCase):
    def test_greeting_today_is_not_a_current_fact_lookup(self):
        for question in ('how are you today','How are you doing today?','How’s it going today?','How is your day going, Otto?'):
            self.assertEqual(conversation.category(question),'greeting')
            self.assertFalse(conversation.needs_live_information(question))
            self.assertIn('I’m here',conversation.answer(question,agent.ROOT,has_context=True))
    def test_current_facts_with_today_still_require_evidence(self):
        for question in ('Who is the president today?','What happened in the news today?','What is the latest weather forecast?'):
            self.assertTrue(conversation.needs_live_information(question))
    def test_mixed_greeting_and_action_does_not_hide_the_action(self):
        self.assertNotEqual(conversation.category('How are you today? Read my report.'),'greeting')
        self.assertTrue(conversation.action_request('How are you today? Read my report.'))

class SourceCompletenessTests(unittest.TestCase):
    def run_script(self,question,responses,context='Synthetic.'):
        b=ScriptBrain(responses);messages=[{'role':'system','content':context},{'role':'user','content':question}]
        return agent.run_loop(messages,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
    def test_short_summary_repairs_omitted_figure_and_named_owner(self):
        a=self.run_script('Summarize this text in one sentence: Project Cedar has USD 1250. Jordan owns it. The venue is undecided.',[message(text='The text provides project details.'),message(text='Jordan owns Project Cedar, with a USD 1250 budget and an undecided venue.')])
        self.assertIn('1250',a);self.assertIn('Jordan',a)
    def test_repeated_vague_summary_is_not_accepted_as_complete(self):
        a=self.run_script('Summarize this text: Project Cedar has USD 1250. Jordan owns it.',[message(text='The text gives project details.') for _ in range(3)])
        self.assertIn('not produced a reliable summary',a)
    def test_owner_answer_cannot_substitute_the_assistant_for_a_person(self):
        a=self.run_script('Who owns Project Cedar?',[message(text='I own Project Cedar.'),message(text='Jordan owns Project Cedar.')],context='Historical user source: Project Cedar has USD 1250. Jordan owns it.')
        self.assertEqual(a,'Jordan owns Project Cedar.')

class PaperLengthTests(unittest.TestCase):
    def test_existing_file_receipt_is_not_task_completion_when_word_target_fails(self):
        b=ScriptBrain([message(text='Done.') for _ in range(3)]);state=agent.RunState();state.verified_artifacts=[{'name':'paper.docx','word_count':161,'download_url':'/api/artifacts/'+'a'*32}]
        messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Draft a 200-word analytical paper.'}]
        a=agent.run_loop(messages,state,{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
        self.assertIn('does not meet the requested length',a);self.assertIn('not completed',a)
    def test_word_target_is_not_invented_for_unspecified_paper_length(self):
        b=ScriptBrain([message(text='The draft is available for review.')]);state=agent.RunState();state.verified_artifacts=[{'name':'paper.docx','word_count':161,'download_url':'/api/artifacts/'+'a'*32}]
        messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Draft an analytical paper.'}]
        a=agent.run_loop(messages,state,{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False)
        self.assertNotIn('requested length',a)
