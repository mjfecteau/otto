import unittest
from unittest.mock import patch
import model_catalog as catalog
class ModelCatalogTests(unittest.TestCase):
    def test_text_picker_excludes_audio_image_and_embedding_models(self):
        for name in ['gpt-6.2-sol','gpt-6-luna','gpt-6.1-terra','gpt-4.1-mini','o3']:self.assertTrue(catalog.text_model(name),name)
        for name in ['gpt-live-1.1','gpt-image-2.6-sunburst','gpt-audio','gpt-4o-transcribe','text-embedding-3-small','gpt-realtime-2']:self.assertFalse(catalog.text_model(name),name)
    def test_unknown_selection_never_invokes_a_model_or_new_endpoint(self):
        with patch.object(catalog,'catalog',return_value={'models':[]}):
            result=catalog.probe('https://unrelated.invalid/model');self.assertFalse(result['ok'])
