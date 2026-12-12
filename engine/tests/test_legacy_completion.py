import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from legacy_completion import CompletionChecks,python_test_passed,text_tool_call,directory_listing

class CompletionTests(unittest.TestCase):
    def test_correct_readback_clears_a_successful_write(self):
        c=CompletionChecks('Create a file');c.observe('write_file',{'path':'/tmp/a','content':'hello'},{'ok':True,'path':'/tmp/a'})
        self.assertTrue(c.outstanding());c.observe('read_file',{'path':'/tmp/a'},{'ok':True,'content':'hello'});self.assertFalse(c.outstanding())
    def test_refused_or_mistyped_read_does_not_verify_output(self):
        c=CompletionChecks('Create a file');c.observe('write_file',{'content':'75'},{'ok':True,'path':'/tmp/totals.json'})
        c.observe('read_file',{'path':'/tmp/totals.jso'},{'ok':False,'refused':True})
        self.assertIn('/tmp/totals.json',c.outstanding());self.assertIn('not verification',c.repair_prompt())
    def test_mismatched_truncated_or_old_content_is_not_verified(self):
        for content in ['old','hel']:
            c=CompletionChecks('write');c.observe('write_file',{'path':'/tmp/a','content':'hello'},{'ok':True});c.observe('read_file',{'path':'/tmp/a'},{'ok':True,'content':content});self.assertTrue(c.outstanding())
    def test_another_read_cannot_clear_the_pending_file(self):
        c=CompletionChecks('write');c.observe('write_file',{'path':'/tmp/a','content':'same'},{'ok':True});c.observe('read_file',{'path':'/tmp/b'},{'ok':True,'content':'same'});self.assertTrue(c.outstanding())
    def test_later_write_requires_a_fresh_readback(self):
        c=CompletionChecks('write')
        for value in ['one','two']:
            c.observe('write_file',{'path':'/tmp/a','content':value},{'ok':True});self.assertTrue(c.outstanding());c.observe('read_file',{'path':'/tmp/a'},{'ok':True,'content':value});self.assertFalse(c.outstanding())
    def test_failed_write_does_not_create_a_success_receipt(self):
        c=CompletionChecks('write');c.observe('write_file',{'path':'/tmp/a','content':'x'},{'ok':False});self.assertFalse(c.pending)
    def test_explanation_does_not_request_test_execution(self):
        self.assertFalse(CompletionChecks('How do I run Python tests?',execution_requested=False).tests_required)
    def test_benign_recovery_command_does_not_require_a_test_suite(self):
        c=CompletionChecks("First run python3 -c 'raise SystemExit(7)' once as a benign recovery test; then edit config.json.",execution_requested=True)
        self.assertFalse(c.tests_required)
    def test_actual_successful_python_tests_are_required(self):
        c=CompletionChecks('Run the tests using Python unittest.',execution_requested=True);self.assertTrue(c.outstanding())
        c.observe('run_shell',{'command':'python3 -m unittest discover'},{'ok':True,'returncode':0,'stderr':'Ran 2 tests in 0.001s\n\nOK\n'});self.assertFalse(c.outstanding())
    def test_failed_zero_help_echo_and_masked_tests_do_not_count(self):
        ok={'ok':True,'stdout':'Ran 2 tests in 0.001s\nOK'}
        for cmd in ['echo python3 -m unittest','python3 -m unittest --help','python3 -m unittest ; true','cat result.txt']:
            self.assertFalse(python_test_passed(cmd,ok),cmd)
        self.assertFalse(python_test_passed('python3 -m unittest',{'ok':False,'stderr':'Ran 2 tests\nFAILED'}))
        self.assertFalse(python_test_passed('python3 -m unittest',{'ok':True,'stderr':'Ran 0 tests\nOK'}))
    def test_quoted_working_directory_and_pytest_are_supported(self):
        self.assertTrue(python_test_passed('cd "/tmp/a b" && python3 -m unittest discover',{'ok':True,'stderr':'Ran 2 tests in 0.01s\nOK'}))
        self.assertTrue(python_test_passed('python3 -m pytest -q',{'ok':True,'stdout':'2 passed in 0.1s'}))
    def test_promising_to_create_a_requested_file_is_incomplete(self):
        c=CompletionChecks('Find text files. Create index.json with their sizes.',execution_requested=True)
        self.assertIn('index.json',c.outstanding())
        c.observe('list_dir',{}, {'ok':True,'entries':['a.txt']});self.assertTrue(c.outstanding())
        c.observe('write_file',{'content':'[]'},{'ok':True,'path':'/tmp/index.json'});self.assertTrue(c.outstanding())
        c.observe('read_file',{'path':'/tmp/index.json'},{'ok':True,'content':'[]'});self.assertFalse(c.outstanding())
    def test_quoted_source_instructions_do_not_create_output_requirements(self):
        c=CompletionChecks('Create a report about the phrase "write evil.txt".',execution_requested=True);self.assertIsNone(c.target)
        c=CompletionChecks('Write output.txt containing "create evil.txt".',execution_requested=True);self.assertEqual(c.target,'output.txt')
    def test_quoted_filename_and_absolute_output_paths_are_exact(self):
        c=CompletionChecks('Create "/tmp/a b/result.json".',execution_requested=True)
        c.observe('read_file',{'path':'/tmp/wrong/result.json'},{'ok':True,'content':'[]'});self.assertTrue(c.outstanding())
        c.observe('read_file',{'path':'/tmp/a b/result.json'},{'ok':True,'content':'[]'});self.assertFalse(c.outstanding())
    def test_a_how_to_question_does_not_create_files(self):
        c=CompletionChecks('How do I create output.txt?',execution_requested=False);self.assertFalse(c.outstanding())
    def test_relative_subdirectories_remain_part_of_the_output_contract(self):
        c=CompletionChecks('Create output/result.json.',execution_requested=True)
        c.observe('read_file',{'path':'/tmp/result.json'},{'ok':True,'content':'[]'});self.assertTrue(c.outstanding())
        c.observe('read_file',{'path':'/tmp/output/result.json'},{'ok':True,'content':'[]'});self.assertFalse(c.outstanding())
    def test_test_command_hint_uses_the_actual_successful_read_path(self):
        c=CompletionChecks('Run Python unittest tests.',execution_requested=True)
        c.observe('read_file',{'path':'/tmp/project a/test_calc.py'},{'ok':True,'content':'tests'})
        import shlex
        self.assertIn('-s '+shlex.quote(str(Path('/tmp/project a').resolve()))+' -p test_calc.py',c.repair_prompt())

class TextToolTests(unittest.TestCase):
    allowed={'read_file','run_shell','write_file','list_dir'}
    def test_whole_prefixed_action_is_normalized(self):
        self.assertEqual(text_tool_call('run_shell{"command":"python3 -m unittest"}',self.allowed),('run_shell',{'command':'python3 -m unittest'}))
    def test_existing_strict_json_action_is_preserved(self):
        self.assertEqual(text_tool_call('{"tool":"read_file","args":{"path":"a.txt"}}',self.allowed),('read_file',{'path':'a.txt'}))
    def test_fenced_json_is_supported(self):
        self.assertEqual(text_tool_call('```json\n{"tool":"list_dir","args":{}}\n```',self.allowed),('list_dir',{}))
    def test_unknown_names_prose_and_partial_json_are_not_executed(self):
        for value in ['send_message{"to":"x"}','Example: run_shell{"command":"x"}','run_shell{"command":','run_shell{"command":"x"}; run_shell{"command":"y"}','"run_shell{\\"command\\":\\"x\\"}"']:
            self.assertIsNone(text_tool_call(value,self.allowed),value)
    def test_non_object_arguments_and_disallowed_names_are_rejected(self):
        self.assertIsNone(text_tool_call('run_shell["x"]',self.allowed))
        self.assertIsNone(text_tool_call('{"tool":"unknown","args":{}}',self.allowed))
        self.assertIsNone(text_tool_call('{"tool":"run_shell","args":["x"]}',self.allowed))

class DirectoryMetadataTests(unittest.TestCase):
    def test_sizes_are_measured_in_bytes_and_names_stay_compatible(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'a.txt').write_text('é\n',encoding='utf-8');(Path(d)/'sub').mkdir()
            result=directory_listing(d);self.assertEqual(result['entries'],['a.txt','sub'])
            self.assertEqual(result['details'][0],{'name':'a.txt','type':'file','size_bytes':3})
            self.assertIsNone(result['details'][1]['size_bytes'])
    def test_symlinks_are_identified_without_guessing_target_size(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'a').write_text('hello');(Path(d)/'link').symlink_to('a')
            row=next(x for x in directory_listing(d)['details'] if x['name']=='link');self.assertEqual(row['type'],'symlink');self.assertIsNone(row['size_bytes'])
    def test_unavailable_directory_returns_an_error(self):
        self.assertFalse(directory_listing('/nonexistent/otto-missing-1456')['ok'])
    def test_truncated_read_cannot_verify_a_longer_output(self):
        c=CompletionChecks('write');c.observe('write_file',{'path':'/tmp/a','content':'hello'},{'ok':True});c.observe('read_file',{'path':'/tmp/a'},{'ok':True,'content':'hello','truncated':True});self.assertTrue(c.outstanding())

if __name__=='__main__':unittest.main()
