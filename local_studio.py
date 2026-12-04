"""Loopback-only THANA Studio. Never deploy this personal desktop launcher."""
import io
import re
import wave
import hashlib
import importlib.util
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading

from flask import Flask, Response, jsonify, request, send_file
import imageio_ffmpeg

ROOT = Path(__file__).resolve().parent
VOICE = 'CwhRBWXzGAHq8TQ4Fs17'
spec = importlib.util.spec_from_file_location('eleven_trial', ROOT/'scripts/elevenlabs_trial.py')
provider = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provider)


def encode_mp4(raw):
    if not raw or len(raw)>120*1024*1024 or not (raw.startswith(b'\x1aE\xdf\xa3') or raw[4:8]==b'ftyp'):
        raise ValueError('Invalid video')
    with tempfile.TemporaryDirectory(prefix='thana-studio-encode-') as d:
        src=Path(d)/'in.video';dst=Path(d)/'out.mp4';src.write_bytes(raw)
        args=[imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y','-protocol_whitelist','file,pipe','-threads','2','-i',str(src),'-t','300','-map','0:v:0','-map','0:a:0?','-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2','-c:v','libx264','-preset','fast','-pix_fmt','yuv420p','-c:a','aac','-map_metadata','-1','-movflags','+faststart','-fs','125829120',str(dst)]
        try:result=subprocess.run(args,capture_output=True,timeout=180)
        except (OSError,subprocess.TimeoutExpired) as e:raise ValueError('Conversion unavailable') from e
        if result.returncode or not dst.exists() or dst.stat().st_size>=120*1024*1024:raise ValueError('Invalid video output')
        return dst.read_bytes()


def slow_audio(raw, rate):
    """Render pitch-preserving slow speech once, avoiding browser live stretching."""
    if rate not in (.7, .8, .9) or not raw or len(raw)>6*1024*1024:
        raise ValueError('Invalid slow audio')
    try:
        with wave.open(io.BytesIO(raw), 'rb') as audio:
            if (audio.getnchannels() not in (1,2) or audio.getsampwidth()!=2
                    or not 8000<=audio.getframerate()<=48000
                    or not 0<audio.getnframes()/audio.getframerate()<=30):
                raise ValueError('Invalid audio limits')
    except (wave.Error, EOFError) as e:
        raise ValueError('Use PCM WAV audio') from e
    with tempfile.TemporaryDirectory(prefix='thana-slow-audio-') as d:
        src=Path(d)/'input.wav';dst=Path(d)/'output.wav';src.write_bytes(raw)
        args=[imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y',
              '-protocol_whitelist','file,pipe','-threads','1','-i',str(src),
              '-map','0:a:0','-af',f'atempo={rate}','-t','44','-ar','48000',
              '-ac','1','-c:a','pcm_s16le','-map_metadata','-1',str(dst)]
        try: result=subprocess.run(args,capture_output=True,timeout=30)
        except (OSError,subprocess.TimeoutExpired) as e: raise ValueError('Slow audio unavailable') from e
        if result.returncode or not dst.exists() or not 44<dst.stat().st_size<6*1024*1024:
            raise ValueError('Slow audio conversion failed')
        return dst.read_bytes()


def create_app(key_path=None):
    app = Flask(__name__, static_folder=None)
    app.config['MAX_CONTENT_LENGTH'] = 120*1024*1024
    token = secrets.token_urlsafe(32)
    key_path = Path(key_path or ROOT/'output/video-studio/private/elevenlabs-key.txt')
    lock = threading.Lock()
    cache = {}
    attempts = {'ko':0,'lo':0}

    @app.before_request
    def local_only():
        if request.host != '127.0.0.1:8048' or request.remote_addr != '127.0.0.1':
            return jsonify(error='Local Studio only'), 403
        if request.method != 'GET' and (request.headers.get('Origin') != 'http://127.0.0.1:8048' or not secrets.compare_digest(request.headers.get('X-Thana-Token',''),token)):
            return jsonify(error='Open the local Studio page first'), 403

    @app.after_request
    def private(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "frame-ancestors 'none'"
        return response

    @app.get('/')
    def index():
        return Response('''<!doctype html><html lang="lo"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Thana Studio · Mac</title><link rel="stylesheet" href="/quick-start.css"><link href="https://fonts.googleapis.com/css2?family=Noto+Sans+Lao:wght@400;600;700&family=Noto+Sans+KR:wght@400;700;900&display=swap" rel="stylesheet"><body><main style="max-width:1280px;margin:auto;padding:20px"><p>Thana Studio · ໃຊ້ໃນ Mac ນີ້ · ElevenLabs · 한국어</p><div id="studio"></div></main><script>const state={isAdmin:true};window.ThanaLocalStudio={token:"'''+token+'''"};</script><script src="/video-studio-core.js"></script><script src="/video-studio-layout.js"></script><script src="/video-studio.js"></script><script>document.querySelector('#studio').append(ThanaVideoStudio.render());</script></body></html>''', mimetype='text/html')

    @app.get('/<name>')
    def static_asset(name):
        if name not in {'quick-start.css','video-studio-core.js','video-studio-layout.js','video-studio.js'}:
            return '',404
        return send_file(ROOT/'firebase_release'/name)

    @app.get('/studio-images/birthday-illustration-v1.png')
    def illustration():
        return send_file(ROOT/'firebase_release/studio-images/birthday-illustration-v1.png')

    def private_key():
        if key_path.is_symlink() or not key_path.is_file() or key_path.stat().st_mode & 0o077 or key_path.stat().st_size>512:
            raise ValueError('Private owner-only key file is required')
        key=key_path.read_text().strip()
        if not key.startswith('sk_') or any(c.isspace() for c in key):raise ValueError('Private key required')
        return key

    @app.post('/local/voices')
    def voices():
        language=(request.get_json(silent=True) or {}).get('language','ko')
        if language not in ('ko','lo'):return jsonify(error='Choose Korean or Lao'),400
        try:return jsonify(voices=provider.korean_voices(private_key()) if language=='ko' else provider.lao_voices(private_key()))
        except Exception:return jsonify(error='Cannot load Korean voices. Check key permissions and My Voices.'),502

    @app.post('/local/tts')
    def tts():
        nonlocal attempts
        data=request.get_json(silent=True) or {}
        text=data.get('text');language=data.get('language','ko')
        if data.get('consent') is not True or not isinstance(text,str) or not 1<=len(text.strip())<=240 or language not in ('ko','lo') or not re.search('[가-힣]' if language=='ko' else '[\u0e80-\u0eff]',text):
            return jsonify(error='Confirm sending 1–240 Korean characters to ElevenLabs'),400
        if not lock.acquire(blocking=False):
            return jsonify(error='Another operation is running'),429
        try:
            if key_path.is_symlink() or not key_path.is_file() or key_path.stat().st_mode & 0o077 or key_path.stat().st_size>512:
                return jsonify(error='Private owner-only key file is required'),503
            key=key_path.read_text().strip()
            if not key.startswith('sk_') or any(c.isspace() for c in key):
                return jsonify(error='Enter the secret API key in the private file'),503
            voice=data.get('voice') or VOICE
            if data.get('voice'):
                try:allowed={v['id'] for v in (provider.korean_voices(key) if language=='ko' else provider.lao_voices(key))}
                except Exception:return jsonify(error='Cannot verify selected voice'),502
                if voice not in allowed:return jsonify(error='Choose a Korean voice from your account'),400
            fingerprint=hashlib.sha256((key+'\0'+voice+'\0'+language+'\0'+text.strip()).encode()).hexdigest()
            if fingerprint in cache:
                return Response(cache[fingerprint],mimetype='audio/mpeg')
            if attempts[language]>=20:
                return jsonify(error='20 generation attempts reached; restart only after reviewing usage'),429
            attempts[language]+=1
            try:
                raw=provider.generate(text,voice,key,allow_paid=True,**({'language':'lo'} if language=='lo' else {}))
            except Exception:
                return jsonify(error='ElevenLabs failed: check plan, credits and User Read / Text to Speech permissions. No automatic retry.'),502
            cache[fingerprint]=raw
            return Response(raw,mimetype='audio/mpeg')
        finally:
            lock.release()

    @app.post('/local/slow-audio')
    def slow():
        if request.content_length is None or request.content_length>6*1024*1024:
            return jsonify(error='Audio maximum 6 MB'),413
        if request.mimetype!='audio/wav' or request.args.get('rate') not in {'0.7','0.8','0.9'}:
            return jsonify(error='Choose 70%, 80% or 90% and PCM WAV'),400
        if not lock.acquire(blocking=False):return jsonify(error='Another operation is running'),429
        try:return Response(slow_audio(request.get_data(),float(request.args['rate'])),mimetype='audio/wav')
        except ValueError:return jsonify(error='Slow audio conversion failed'),400
        finally:lock.release()

    @app.post('/local/mp4')
    def mp4():
        if request.mimetype not in {'video/webm','application/octet-stream'}:
            return jsonify(error='Use a Studio WebM recording'),400
        if not lock.acquire(blocking=False):
            return jsonify(error='Another operation is running'),429
        try:
            return Response(encode_mp4(request.get_data()),mimetype='video/mp4')
        except ValueError:
            return jsonify(error='MP4 conversion failed; use a valid Studio recording'),400
        finally:
            lock.release()
    return app


if __name__=='__main__':
    print('Open http://127.0.0.1:8048 — private Mac Studio; keep this window running.')
    create_app().run(host='127.0.0.1',port=8048,debug=False,use_reloader=False)
