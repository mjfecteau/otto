import http.cookiejar,json,os,shutil,sys,tempfile,threading,time,unittest,urllib.error,urllib.parse,urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
RUNTIME=Path(__file__).resolve().parents[1]/'runtime';sys.path.insert(0,str(RUNTIME));import server
class Model(BaseHTTPRequestHandler):
 mode='ok';requests=[]
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers['Content-Length'])));Model.requests.append(data)
  if self.mode!='ok':
   self.send_response(int(self.mode));self.end_headers();self.wfile.write(b'fixture service unavailable');return
  history=' '.join(x.get('content','') or '' for x in data['messages'] if x['role']=='user');last=data['messages'][-1]['content']
  text='Noted.' if last.startswith('Remember') else '7429' if 'lime-7429' in history else 'Not provided in this chat.'
  out=json.dumps({'choices':[{'message':{'role':'assistant','content':text}}]}).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(out)));self.end_headers();self.wfile.write(out)
 def log_message(self,*a):pass
class HTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name)
  for p in RUNTIME.glob('*.py'):shutil.copyfile(p,cls.root/p.name)
  shutil.copyfile(RUNTIME/'index.html',cls.root/'index.html')
  (cls.root/'logs').mkdir();(cls.root/'memory').mkdir();(cls.root/'memory/MEMORY.md').write_text('Synthetic profile; no owner data.')
  cls.model=ThreadingHTTPServer(('127.0.0.1',0),Model);threading.Thread(target=cls.model.serve_forever,daemon=True).start()
  cfg={'max_steps':4,'brains':{'local':{'base_url':'http://127.0.0.1:'+str(cls.model.server_port)+'/v1','model':'fixture','timeout_secs':5,'location':'MSI EdgeXpert'},'frontier':{'base_url':'http://127.0.0.1:9','model':'disabled','api_key_env':'OTTO_HTTP_DISABLED_20261212'}}};(cls.root/'config.json').write_text(json.dumps(cfg))
  cls.patches=[patch.object(server,'ROOT',str(cls.root)),patch.object(server,'AUTH_FILE',str(cls.root/'auth.json')),patch.object(server,'RUNS',server.RunManager())]
  for p in cls.patches:p.start()
  server._set_password('synthetic-existing-password');cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);threading.Thread(target=cls.http.serve_forever,daemon=True).start();cls.base='http://127.0.0.1:'+str(cls.http.server_port);cls.cookie=http.cookiejar.CookieJar();cls.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cls.cookie));cls.client.open(cls.base+'/login',data=urllib.parse.urlencode({'password':'synthetic-existing-password'}).encode()).read()
 @classmethod
 def tearDownClass(cls):
  cls.http.shutdown();cls.http.server_close();cls.model.shutdown();cls.model.server_close()
  for p in reversed(cls.patches):p.stop()
  cls.temp.cleanup()
 def request(self,path,data=None):
  req=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json'})
  with self.client.open(req,timeout=10) as response:return json.load(response)
 def run_turn(self,task,parent=None):
  self.assertTrue(self.request('/api/run',{'task':task,'brain':'local','parent_run':parent})['ok']);deadline=time.monotonic()+15
  while time.monotonic()<deadline:
   result=self.request('/api/run/poll?since=0')
   if not result['running'] and result['report'] is not None:return result
   time.sleep(.05)
  self.fail('Fixture agent did not finish')
 def test_01_authentication_still_protects_chat_context(self):
  with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(self.base+'/api/chat/context?stamp=20261212-120000')
  self.assertEqual(error.exception.code,401)
 def test_02_real_http_followup_includes_prior_turn_and_new_chat_is_separate(self):
  one=self.run_turn('Remember this parcel reference: lime-7429.');two=self.run_turn('What number was in that parcel reference?',one['info']['stamp']);self.assertEqual(two['report'],'7429');self.assertFalse(two['info']['failed']);context=self.request('/api/chat/context?stamp='+two['info']['stamp'])['messages'];self.assertEqual(len(context),4);self.assertEqual([x['role'] for x in context],['user','assistant','user','assistant']);self.assertEqual(self.run_turn('What is my parcel number?')['report'],'Not provided in this chat.')
  transcript=self.root/'logs'/('transcript-'+two['info']['stamp']+'.json');self.assertEqual(transcript.stat().st_mode & 0o777,0o600)
 def test_03_persistent_outage_is_visible_and_bounded(self):
  Model.mode='503';before=len(Model.requests)
  try:result=self.run_turn('What is a parcel?')
  finally:Model.mode='ok'
  self.assertTrue(result['info']['failed']);self.assertIn('could not reconnect',result['report']);self.assertEqual(len(Model.requests)-before,3)
 def test_04_missing_model_fails_once_with_actionable_message(self):
  Model.mode='404';before=len(Model.requests)
  try:result=self.run_turn('What is a parcel?')
  finally:Model.mode='ok'
  self.assertTrue(result['info']['failed']);self.assertIn('selected model is unavailable',result['report']);self.assertEqual(len(Model.requests)-before,1)
 def test_05_invalid_parent_is_rejected_before_launch(self):
  with self.assertRaises(urllib.error.HTTPError):self.request('/api/run',{'task':'Hello','brain':'local','parent_run':'../auth'})
  self.assertFalse(server.RUNS.running())
 def test_06_current_followup_is_used_as_history_label(self):
  result=self.run_turn('What is a parcel?');entry=next(x for x in self.request('/api/history') if x['stamp']==result['info']['stamp']);self.assertEqual(entry['task'],'What is a parcel?')
 def test_07_status_exposes_configured_inference_location(self):
  self.assertEqual(self.request('/api/status')['inference_location'],'MSI EdgeXpert')
if __name__=='__main__':unittest.main(verbosity=2)
