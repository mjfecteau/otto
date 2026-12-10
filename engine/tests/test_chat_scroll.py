"""Browser checks on long synthetic conversations, no owner data."""
import unittest
import test_conversation_ui as fixture

class ChatScrollTests(unittest.TestCase):
    setUp=fixture.ConversationUITests.setUp
    tearDown=fixture.ConversationUITests.tearDown
    def long_chat(self):
        self.rows[0]['messages']=[m for i in range(14) for m in ({'role':'user','content':f'Question {i}'},{'role':'assistant','content':f'Answer {i}\n\n'+'Synthetic answer. '*55})]
        self.page.evaluate('loadHistory()');self.page.wait_for_function('histItems[0].messages.length===28')
        self.page.locator('#history .hist').first.click();self.bottom()
    def bottom(self):
        self.page.wait_for_function('threadEl.scrollHeight-threadEl.scrollTop-threadEl.clientHeight<4')
    def test_open_and_send_follow_latest_at_bottom(self):
        self.long_chat()
        self.page.evaluate('threadEl.scrollTop=0');self.page.wait_for_function('!followLatest')
        self.page.locator('#task').fill('Next question');self.page.locator('#run').click();self.assertTrue(self.started.wait(2))
        self.page.wait_for_function('view==="live"');self.bottom()
        self.assertLess(self.page.locator('#livePast').inner_text().index('Answer 0'),self.page.locator('#livePast').inner_text().index('Answer 13'))
        self.assertFalse(self.errors,self.errors)
    def test_new_text_and_composer_growth_follow_downward(self):
        self.long_chat()
        self.page.evaluate('histReportEl.append(Object.assign(document.createElement("p"),{textContent:"Newest reply. ".repeat(200)}))');self.bottom()
        self.page.locator('#task').fill('\n'.join('Draft line '+str(i) for i in range(12)));self.bottom()
        self.assertFalse(self.errors,self.errors)
    def test_reading_older_text_is_not_interrupted(self):
        self.long_chat();self.page.evaluate('threadEl.scrollTop=200');self.page.wait_for_function('!followLatest')
        before=self.page.evaluate('threadEl.scrollTop')
        self.page.evaluate('histReportEl.append(Object.assign(document.createElement("p"),{textContent:"New answer ".repeat(200)}))')
        self.page.wait_for_timeout(120)
        self.assertAlmostEqual(self.page.evaluate('threadEl.scrollTop'),before,delta=2)
        self.assertFalse(self.errors,self.errors)

if __name__=='__main__':unittest.main(verbosity=2)
