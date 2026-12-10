import os,ssl,unittest
from unittest.mock import patch
from types import SimpleNamespace
import trust_store
class TrustStoreTests(unittest.TestCase):
 def test_missing_python_trust_uses_a_real_verified_ca_bundle(self):
  with patch.dict(os.environ,{},clear=True),patch.object(ssl,'get_default_verify_paths',return_value=SimpleNamespace(cafile=None,capath=None)):
   self.assertEqual(trust_store.configure(),'bundled-mozilla')
   ctx=ssl.create_default_context(cafile=os.environ['SSL_CERT_FILE'])
   self.assertTrue(ctx.check_hostname);self.assertEqual(ctx.verify_mode,ssl.CERT_REQUIRED);self.assertGreater(len(ctx.get_ca_certs()),10)
 def test_operator_certificate_configuration_is_never_overridden(self):
  with patch.dict(os.environ,{'SSL_CERT_FILE':'/operator/custom-ca.pem'},clear=True):
   self.assertEqual(trust_store.configure(),'operator-configured');self.assertEqual(os.environ['SSL_CERT_FILE'],'/operator/custom-ca.pem')
 def test_existing_system_trust_is_preserved(self):
  with patch.dict(os.environ,{},clear=True),patch.object(ssl,'get_default_verify_paths',return_value=SimpleNamespace(cafile='/system/ca.pem',capath=None)):
   self.assertEqual(trust_store.configure(),'system');self.assertNotIn('SSL_CERT_FILE',os.environ)
