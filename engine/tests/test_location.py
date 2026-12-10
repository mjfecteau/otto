import tempfile
from pathlib import Path
import unittest
import location_context as location

class LocationTests(unittest.TestCase):
    def test_weather_without_location_asks_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as root:
            reply=location.question_if_missing('what is the weather like today',root)
            self.assertIn('Which city',reply);self.assertNotIn('Queens',reply)
    def test_named_city_takes_precedence_over_saved_default(self):
        with tempfile.TemporaryDirectory() as root:
            location.save(root,{'city':'Paris, France'})
            self.assertIsNone(location.question_if_missing('weather in Bangui today',root))
            self.assertEqual(location.prompt_context('weather in Bangui today',root),'')
    def test_device_location_requires_explicit_consent(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):location.save(root,{'latitude':4.123456,'longitude':18.123456})
            self.assertFalse((Path(root)/'location.json').exists())
    def test_only_coarse_coordinates_are_persisted(self):
        with tempfile.TemporaryDirectory() as root:
            location.save(root,{'latitude':4.123456,'longitude':18.123456,'consent':True})
            value=location.load(root);self.assertEqual(value['latitude'],4.12);self.assertEqual(value['longitude'],18.12)
            self.assertEqual((Path(root)/'location.json').stat().st_mode & 0o777,0o600)
    def test_clear_removes_saved_location(self):
        with tempfile.TemporaryDirectory() as root:
            location.save(root,{'city':'Bangui, Central African Republic'})
            self.assertIsNone(location.question_if_missing('weather today',root))
            location.save(root,{'clear':True});self.assertFalse(location.load(root)['configured'])
    def test_context_is_scoped_to_weather(self):
        with tempfile.TemporaryDirectory() as root:
            location.save(root,{'city':'Bangui, Central African Republic'})
            self.assertEqual(location.prompt_context('Create a website',root),'')
            self.assertIn('name the location, source',location.prompt_context('weather today',root))
    def test_invalid_coordinate_and_markup_are_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            for value in [{'latitude':float('nan'),'longitude':10,'consent':True},{'city':'<script>bad</script>'}]:
                with self.assertRaises(ValueError):location.save(root,value)

    def test_weather_app_build_is_not_a_location_lookup(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(location.question_if_missing('Build a weather app',root))
