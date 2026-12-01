import os
import tempfile
import unittest
from unittest.mock import patch
from cloud_studio import create_app, admin_uid

class CloudStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'THANA_STUDIO_USAGE_DB':self.tmp.name+'/usage.sqlite3','THANA_CLOUD_STUDIO_ENABLED':'1','THANA_FIREBASE_WEB_API_KEY':'AIza'+'a'*35,'ELEVENLABS_API_KEY':'sk_synthetic','THANA_STUDIO_ALLOW_PAID':'0'})
        self.env.start();self.app=create_app();self.client=self.app.test_client();self.headers={'Origin':'https://thanakorean.com','Authorization':'Bearer '+'a'*30}
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def test_origin_auth_and_preflight(self):
        self.assertEqual(self.client.post('/api/studio/tts',json={}).status_code,403)
        self.assertEqual(self.client.post('/api/studio/tts',headers={'Origin':'https://thanakorean.com'},json={}).status_code,401)
        with patch('cloud_studio.admin_uid',side_effect=ValueError):
            self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json={}).status_code,403)
        self.assertEqual(self.client.options('/api/studio/tts',headers={'Origin':'https://thanakorean.com'}).status_code,204)
    def test_role_from_live_profile_not_client(self):
        for role in ['student','admin']:
            with patch('cloud_studio.google_json',side_effect=[{'users':[{'localId':'uid1'}]},{'fields':{'role':{'stringValue':role}}}]):
                if role=='student':
                    with self.assertRaises(ValueError):admin_uid('token','public-key')
                else:self.assertEqual(admin_uid('token','public-key'),'uid1')
    def test_synthesis_cached_and_bounded(self):
        with patch('cloud_studio.admin_uid',return_value='uid1'),patch('cloud_studio.provider.generate',return_value=b'ID3'+b'x'*200) as gen:
            data={'text':'안녕하세요.','consent':True}
            for _ in range(2):self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json=data).status_code,200)
            self.assertEqual(gen.call_count,1);self.assertEqual(gen.call_args.kwargs,{'allow_paid':False})
            for n in range(19):self.client.post('/api/studio/tts',headers=self.headers,json={'text':'안녕 '+str(n),'consent':True})
            self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json={'text':'안녕 limit','consent':True}).status_code,429)
    def test_no_provider_without_consent_or_korean(self):
        with patch('cloud_studio.admin_uid',return_value='uid1'),patch('cloud_studio.provider.generate') as gen:
            for data in [{'text':'안녕'},{'text':'Hello','consent':True}]:self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json=data).status_code,400)
            gen.assert_not_called()
    def test_video_guard_and_converter(self):
        with patch('cloud_studio.admin_uid',return_value='uid1'),patch('cloud_studio.encode_mp4',return_value=b'fake-video') as encode:
            self.assertEqual(self.client.post('/api/studio/mp4',headers=self.headers,data=b'x',content_type='text/plain').status_code,400)
            self.assertEqual(self.client.post('/api/studio/mp4',headers=self.headers,data=b'webm',content_type='video/webm').status_code,200)
            encode.assert_called_once_with(b'webm')

    def test_korean_catalog_and_selected_voice(self):
        voices=[{'id':'KoreanVoice1234567890','name':'한국어','gender':'male','accent':'seoul'}]
        with patch('cloud_studio.admin_uid',return_value='uid1'),patch('cloud_studio.provider.korean_voices',return_value=voices),patch('cloud_studio.provider.generate',return_value=b'ID3'+b'x'*200) as gen:
            self.assertEqual(self.client.post('/api/studio/voices',headers=self.headers,json={}).json['voices'],voices)
            self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json={'text':'안녕','voice':'UnlistedVoice123456','consent':True}).status_code,400)
            gen.assert_not_called()
            with patch.dict(os.environ,{'THANA_STUDIO_ALLOW_PAID':'1'}):
                self.assertEqual(self.client.post('/api/studio/tts',headers=self.headers,json={'text':'안녕','voice':voices[0]['id'],'consent':True}).status_code,200)
                self.assertEqual(gen.call_args.args[1],voices[0]['id']);self.assertTrue(gen.call_args.kwargs['allow_paid'])
    def test_catalog_error_hides_provider_secrets(self):
        with patch('cloud_studio.admin_uid',return_value='uid1'),patch('cloud_studio.provider.korean_voices',side_effect=ValueError('sk_secret')):
            result=self.client.post('/api/studio/voices',headers=self.headers,json={})
            self.assertEqual(result.status_code,502);self.assertNotIn('sk_secret',result.text)
