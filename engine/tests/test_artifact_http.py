import io,json,tempfile,threading,unittest,hashlib
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import urllib.request,urllib.error
import server,artifacts
class ArtifactHTTPTests(unittest.TestCase):
    def test_download_requires_login_exact_id_and_unchanged_digest(self):
        with tempfile.TemporaryDirectory() as d,patch.object(artifacts,'ROOT',Path(d)),patch.object(server,'password_is_set',return_value=True),patch.object(server,'_session_valid',side_effect=lambda t:t=='fixture'):
            uid='a'*32;p=Path(d)/uid;p.mkdir();raw=b'Synthetic verified file';(p/'presentation.pptx').write_bytes(raw);(p/'receipt.json').write_text(json.dumps({'sha256':hashlib.sha256(raw).hexdigest()}))
            http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever);thread.start();base='http://127.0.0.1:'+str(http.server_port)+'/api/artifacts/'
            try:
                with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(base+uid)
                self.assertEqual(error.exception.code,401)
                def get(s):return urllib.request.urlopen(urllib.request.Request(base+s,headers={'Cookie':'pa_session=fixture'}))
                with get(uid) as r:self.assertEqual(r.read(),raw);self.assertIn('attachment;',r.headers['Content-Disposition']);self.assertIn('no-store',r.headers['Cache-Control'])
                for invalid in ['..%2Fconfig.json','x'*32]:
                    with self.assertRaises(urllib.error.HTTPError) as error:get(invalid)
                    self.assertEqual(error.exception.code,404)
                (p/'presentation.pptx').write_bytes(b'changed')
                with self.assertRaises(urllib.error.HTTPError) as error:get(uid)
                self.assertEqual(error.exception.code,404)
            finally:http.shutdown();http.server_close();thread.join()
