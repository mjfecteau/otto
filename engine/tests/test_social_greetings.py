import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import conversation

class SocialGreetingTests(unittest.TestCase):
    def test_social_variants_are_local_conversation_even_with_today(self):
        for text in ['how are you today','How are you today?','hey, how are you today?',
                     'Hey Otto! How are you doing today?','Good morning, Otto. How is your day going?',
                     'Otto, how are things today?','Hello, Otto!','Are you doing well today?',
                     'How’s it going today, Otto?','  how   are you today?  ']:
            with self.subTest(text=text):
                self.assertEqual(conversation.category(text),'greeting')
                self.assertFalse(conversation.needs_live_information(text))
                self.assertTrue(conversation.answer(text,Path('/nonexistent')))
    def test_greetings_do_not_consume_actions_or_current_facts(self):
        for text in ['How are you today? Delete /tmp/a.txt','Hey Otto, read /tmp/a.txt',
                     'Hello, what is the weather today?','How are you today and who is the current president of France?',
                     'How are you treating patient symptoms today?']:
            with self.subTest(text=text):self.assertNotEqual(conversation.category(text),'greeting')
        self.assertTrue(conversation.needs_live_information('Hello, what is the weather today?'))
    def test_basic_facts_have_no_action_route(self):
        for text in ['What is 2 + 2?','What is the capital of France?','Why does ice float?',
                     'Explain what HTTP does.','Translate "good morning" into French:']:
            with self.subTest(text=text):
                self.assertTrue(conversation.basic_chat(text))
                self.assertFalse(conversation.action_request(text))

if __name__=='__main__':unittest.main()
