"""Private local Korean TTS trial. Never place the key in Hosting/browser source."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import urllib.request
import urllib.error

API = 'https://api.elevenlabs.io/v1/'


def call(path, key, payload=None, *, version='v1'):
    if version not in {'v1','v2'}:raise ValueError('Invalid API version')
    headers = {'xi-api-key': key, 'Accept': 'application/json' if payload is None else 'audio/mpeg'}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request('https://api.elevenlabs.io/' + version + '/' + path, data=data, headers=headers)
    # Refuse redirects so the secret cannot follow an external Location.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    with urllib.request.build_opener(NoRedirect).open(req, timeout=45) as response:
        raw = response.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError('Provider response too large')
        return raw, response.headers.get_content_type()


def korean_voices(key):
    # Return only Korean-labelled voices available in this account, never provider URLs.
    data=json.loads(call('voices?page_size=100&language=ko',key,version='v2')[0])
    voices=[]
    for item in data.get('voices',[]):
        labels=item.get('labels') or {}
        if str(labels.get('language','')).lower() not in {'ko','kor','korean','한국어'}:continue
        voice=item.get('voice_id','')
        if not re.fullmatch(r'[A-Za-z0-9]{10,64}',voice):continue
        if item.get('is_owner') or item.get('category') in {'cloned','generated'}:continue
        voices.append({'id':voice,'name':str(item.get('name') or '한국어')[:100],
                       'gender':str(labels.get('gender',''))[:30],
                       'accent':str(labels.get('accent',''))[:60]})
    return sorted(voices,key=lambda v:v['name'])


def lao_voices(key):
    # Stock account voices can speak Lao with v4; do not label them native Lao.
    data=json.loads(call('voices?page_size=100',key,version='v2')[0])
    voices=[]
    for item in data.get('voices',[]):
        voice=item.get('voice_id','');labels=item.get('labels') or {}
        if not re.fullmatch(r'[A-Za-z0-9]{10,64}',voice) or item.get('is_owner') or item.get('category') in {'cloned','generated'}:continue
        voices.append({'id':voice,'name':str(item.get('name') or 'Voice')[:100],
                       'gender':str(labels.get('gender',''))[:30], 'accent':str(labels.get('accent',''))[:60]})
    return sorted(voices,key=lambda v:v['name'])


def generate(text, voice, key, allow_paid=False, language='ko'):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 240 or language not in ('ko','lo') or not re.search('[가-힣]' if language=='ko' else '[\u0e80-\u0eff]', text):
        raise ValueError('Use 1–240 characters of Korean text')
    if not re.fullmatch(r'[A-Za-z0-9]{10,64}', voice):
        raise ValueError('Invalid voice ID')
    subscription = json.loads(call('user/subscription', key)[0])
    if subscription.get('tier') != 'free' and not allow_paid:
        raise ValueError('This trial only permits a Free account')
    remaining = subscription.get('character_limit', 0) - subscription.get('character_count', 0)
    if remaining < len(text) * 2:
        raise ValueError('Insufficient included credits; no generation requested')
    raw, kind = call('text-to-speech/' + voice + '?output_format=mp3_44100_128', key,
                     {'text': text.strip(), 'model_id': 'eleven_multilingual_v2' if language=='ko' else 'eleven_v4',
                      'language_code': language, 'voice_settings': {'stability': .5, 'similarity_boost': .75}})
    if kind not in ('audio/mpeg', 'audio/mp3') or len(raw) < 100:
        raise ValueError('Provider did not return MP3 audio')
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key-file', type=Path, help='Private owner-only UTF-8 key file; never a public asset')
    parser.add_argument('--text', required=True)
    parser.add_argument('--voice', required=True, help='Korean stock voice ID from ElevenLabs')
    parser.add_argument('--output', required=True, type=Path, help='Private output path outside public Hosting')
    args = parser.parse_args()
    workspace = Path(__file__).resolve().parents[1]
    target = args.output.expanduser().resolve()
    # output/ is excluded from source bundles; otherwise require a directory outside this repo.
    if workspace in target.parents and workspace / 'output' not in target.parents:
        parser.error('Use output/ or a private directory outside this repository')
    if target.exists():
        parser.error('Output already exists; choose a new filename')
    if args.key_file:
        private = args.key_file.expanduser()
        if private.is_symlink() or not private.is_file() or private.stat().st_mode & 0o077 or private.stat().st_size > 512:
            parser.error('Key file must be a private owner-only file, maximum 512 bytes')
        key = private.read_text(encoding='utf-8').strip()
        if not key or any(c.isspace() for c in key):
            parser.error('Key file is empty or invalid; enter the key privately first')
    else:
        key = os.environ.get('ELEVENLABS_API_KEY') or getpass.getpass('ElevenLabs API key (hidden, not saved): ')
    try:
        raw = generate(args.text, args.voice, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(raw)
        print('Saved Korean trial audio:', target)
    except (ValueError, urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        parser.exit(1, 'Trial failed. Check Free plan, quota, key permissions and Korean voice availability. No automatic retries.\n')


if __name__ == '__main__':
    main()
