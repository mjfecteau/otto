import json,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import server
class LocationHTTPTests(unittest.TestCase):
    def test_location_requires_session_same_origin_and_valid_consent(self):
        with tempfile.TemporaryDirectory() as root,patch.object(server,'ROOT',root),patch.object(server,'password_is_set',return_value=True),patch.object(server,'_session_valid',side_effect=lambda t:t=='synthetic'):
            http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever);thread.start();base='http://127.0.0.1:'+str(http.server_port)
            def call(data=None,cookie=True,origin=None):
                headers={'Content-Type':'application/json'}
                if cookie:headers['Cookie']='pa_session=synthetic'
                if origin:headers['Origin']=origin
                return urllib.request.urlopen(urllib.request.Request(base+'/api/location',data=None if data is None else json.dumps(data).encode(),headers=headers))
            try:
                with self.assertRaises(urllib.error.HTTPError) as error:call(cookie=False)
                self.assertEqual(error.exception.code,401)
                with self.assertRaises(urllib.error.HTTPError) as error:call({'city':'Paris'},origin='https://unrelated.invalid')
                self.assertEqual(error.exception.code,403);self.assertFalse((Path(root)/'location.json').exists())
                with self.assertRaises(urllib.error.HTTPError) as error:call({'latitude':4,'longitude':18})
                self.assertEqual(error.exception.code,400)
                with call({'city':'Bangui, Central African Republic'},origin=base) as response:self.assertTrue(json.load(response)['configured'])
                with call() as response:self.assertEqual(json.load(response)['city'],'Bangui, Central African Republic')
                with call({'clear':True},origin=base) as response:self.assertFalse(json.load(response)['configured'])
            finally:http.shutdown();http.server_close();thread.join()
