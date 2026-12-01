import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('trial',Path(__file__).parents[1]/'scripts/elevenlabs_trial.py')
trial=importlib.util.module_from_spec(spec);spec.loader.exec_module(trial)

class ElevenLabsTrialTests(unittest.TestCase):
    def test_free_generation(self):
        with patch.object(trial,'call',side_effect=[(json.dumps({'tier':'free','character_limit':10000,'character_count':0}).encode(),'application/json'),(b'ID3'+b'x'*200,'audio/mpeg')]) as call:
            self.assertTrue(trial.generate('안녕하세요.','a'*20,'secret').startswith(b'ID3'))
            payload=call.call_args.args[2]
            self.assertEqual(payload['language_code'],'ko')
            self.assertNotIn('secret',json.dumps(payload))
    def test_paid_and_exhausted_accounts_never_generate(self):
        for tier,remaining in [('starter',10000),('free',0)]:
            with patch.object(trial,'call',return_value=(json.dumps({'tier':tier,'character_limit':remaining,'character_count':0}).encode(),'application/json')) as call:
                with self.assertRaises(ValueError):trial.generate('안녕하세요.','a'*20,'secret')
                self.assertEqual(call.call_count,1)
    def test_invalid_input_never_calls_provider(self):
        with patch.object(trial,'call') as call:
            for text,voice in [('hello','a'*20),('안녕','../voice'),('가'*241,'a'*20)]:
                with self.assertRaises(ValueError):trial.generate(text,voice,'secret')
            call.assert_not_called()

    def test_korean_catalog_excludes_non_korean_and_unsafe_data(self):
        data={'voices':[{'voice_id':'a'*20,'name':'한국어','labels':{'language':'ko','gender':'female'},'category':'professional','preview_url':'https://private.example'}, {'voice_id':'b'*20,'name':'English','labels':{'language':'en'}}, {'voice_id':'../bad','labels':{'language':'ko'}}]}
        with patch.object(trial,'call',return_value=(json.dumps(data).encode(),'application/json')):
            result=trial.korean_voices('synthetic')
            self.assertEqual(len(result),1);self.assertEqual(result[0]['id'],'a'*20);self.assertNotIn('preview_url',result[0])
    def test_paid_generation_is_explicit_and_credit_bounded(self):
        with patch.object(trial,'call',side_effect=[(json.dumps({'tier':'starter','character_limit':30000,'character_count':0}).encode(),'application/json'),(b'ID3'+b'x'*200,'audio/mpeg')]) as call:
            self.assertTrue(trial.generate('안녕하세요.','a'*20,'synthetic',allow_paid=True))
            self.assertEqual(call.call_count,2)
