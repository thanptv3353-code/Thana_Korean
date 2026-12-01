import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from local_studio import create_app

class LocalStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.key=Path(self.tmp.name)/'key';self.key.write_text('sk_synthetic_only');self.key.chmod(0o600)
        self.app=create_app(self.key);self.client=self.app.test_client()
        self.base={'base_url':'http://127.0.0.1:8048','environ_overrides':{'REMOTE_ADDR':'127.0.0.1'}}
        page=self.client.get('/',**self.base).text
        self.token=page.split('token:"')[1].split('"')[0]
        self.headers={'Origin':'http://127.0.0.1:8048','X-Thana-Token':self.token}
    def tearDown(self):self.tmp.cleanup()
    def test_loopback_and_csrf(self):
        self.assertEqual(self.client.get('/',base_url='http://evil.example:8048').status_code,403)
        self.assertEqual(self.client.post('/local/tts',json={'text':'안녕','consent':True},**self.base).status_code,403)
        headers={**self.headers,'Origin':'https://evil.example'}
        self.assertEqual(self.client.post('/local/tts',headers=headers,json={'text':'안녕','consent':True},**self.base).status_code,403)
        self.assertEqual(self.client.get('/elevenlabs-key.txt',**self.base).status_code,404)
        self.assertNotIn('sk_synthetic',self.client.get('/',**self.base).text)
    def test_consent_cache_and_private_key(self):
        with patch('local_studio.provider.generate',return_value=b'ID3'+b'x'*200) as gen:
            self.assertEqual(self.client.post('/local/tts',headers=self.headers,json={'text':'안녕'},**self.base).status_code,400)
            for _ in range(2):
                r=self.client.post('/local/tts',headers=self.headers,json={'text':'안녕','consent':True},**self.base)
                self.assertEqual(r.status_code,200);self.assertEqual(r.mimetype,'audio/mpeg')
            self.assertEqual(gen.call_count,1)
            self.key.chmod(0o644)
            self.assertEqual(self.client.post('/local/tts',headers=self.headers,json={'text':'안녕','consent':True},**self.base).status_code,503)
    def test_provider_failure_not_retried_or_exposed(self):
        with patch('local_studio.provider.generate',side_effect=ValueError('sk_synthetic_only')) as gen:
            r=self.client.post('/local/tts',headers=self.headers,json={'text':'안녕','consent':True},**self.base)
            self.assertEqual(r.status_code,502);self.assertNotIn('sk_synthetic',r.text);self.assertEqual(gen.call_count,1)
    def test_invalid_video_never_runs_converter(self):
        with patch('local_studio.subprocess.run') as run:
            r=self.client.post('/local/mp4',headers=self.headers,data=b'not-video',content_type='video/webm',**self.base)
            self.assertEqual(r.status_code,400);run.assert_not_called()
