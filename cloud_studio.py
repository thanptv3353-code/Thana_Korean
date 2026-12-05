"""Private Firebase-admin Studio gateway. Separate from the loopback launcher."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import urllib.request

from flask import Flask, Response, jsonify, request

from local_studio import provider, VOICE, encode_mp4, slow_audio

PROJECT='korean-lao-exam'
ORIGIN='https://thanakorean.com'
_GATE=threading.Lock()


def google_json(url, token=None, payload=None):
    headers={'Accept':'application/json'}
    if token:headers['Authorization']='Bearer '+token
    data=None
    if payload is not None:
        data=json.dumps(payload).encode();headers['Content-Type']='application/json'
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url,data=data,headers=headers),timeout=15) as r:
        raw=r.read(1024*1024+1)
        if len(raw)>1024*1024:raise ValueError('Oversized identity response')
        return json.loads(raw)


def admin_uid(token, api_key):
    # Google validates the ID token; Firestore checks the live profile on every request.
    result=google_json('https://identitytoolkit.googleapis.com/v1/accounts:lookup?key='+api_key,payload={'idToken':token})
    users=result.get('users',[])
    if len(users)!=1 or users[0].get('disabled'):raise ValueError('Invalid identity')
    uid=users[0].get('localId','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',uid):raise ValueError('Invalid identity')
    profile=google_json('https://firestore.googleapis.com/v1/projects/'+PROJECT+'/databases/(default)/documents/thana_users/'+uid,token=token)
    fields=profile.get('fields',{})
    if fields.get('role',{}).get('stringValue')!='admin' or fields.get('deletedAt',{}).get('timestampValue') or fields.get('deletedAt',{}).get('integerValue'):
        raise ValueError('Admin required')
    return uid


def create_app():
    app=Flask(__name__,static_folder=None)
    app.config['MAX_CONTENT_LENGTH']=120*1024*1024
    app.config['STUDIO_DAILY_SPEECH_LIMIT']=1000
    database=Path(os.environ.get('THANA_STUDIO_USAGE_DB',str(Path(tempfile.gettempdir())/'thana-studio-usage.sqlite3')))
    database.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE IF NOT EXISTS usage (uid TEXT, day TEXT, attempts INTEGER NOT NULL, PRIMARY KEY(uid,day))')
    cache={}
    voice_cache={}

    def available_voices(key,language='ko'):
        fingerprint=hashlib.sha256((key+language).encode()).hexdigest()
        cached=voice_cache.get(fingerprint)
        if not cached or time.monotonic()-cached[0]>300:
            cached=(time.monotonic(),(provider.korean_voices(key) if language=='ko' else provider.lao_voices(key)));voice_cache[fingerprint]=cached
        return cached[1]

    @app.before_request
    def guard():
        if request.path=='/health':return
        if request.headers.get('Origin')!=ORIGIN:return jsonify(error='Open Studio on thanakorean.com'),403
        if request.method=='OPTIONS':return Response(status=204)
        if os.environ.get('THANA_CLOUD_STUDIO_ENABLED')!='1':return jsonify(error='Online Studio is not configured'),503
        api_key=os.environ.get('THANA_FIREBASE_WEB_API_KEY','')
        if not re.fullmatch(r'AIza[A-Za-z0-9_-]{35}',api_key):return jsonify(error='Identity configuration required'),503
        header=request.headers.get('Authorization','')
        if not header.startswith('Bearer ') or not 20<len(header)<8192:return jsonify(error='Admin sign-in required'),401
        try:request.studio_uid=admin_uid(header[7:],api_key)
        except Exception:return jsonify(error='Admin sign-in required'),403

    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        if request.headers.get('Origin')==ORIGIN:
            response.headers['Access-Control-Allow-Origin']=ORIGIN
            response.headers['Vary']='Origin'
            response.headers['Access-Control-Allow-Headers']='Authorization, Content-Type'
            response.headers['Access-Control-Allow-Methods']='POST, OPTIONS'
        return response

    @app.get('/health')
    def health():return jsonify(status='ok',service='thana-studio-gateway')

    @app.route('/api/studio/voices',methods=['POST','OPTIONS'])
    def voices():
        key=os.environ.get('ELEVENLABS_API_KEY','')
        if not key.startswith('sk_'):return jsonify(error='ElevenLabs secret is not configured'),503
        language=(request.get_json(silent=True) or {}).get('language','ko')
        if language not in ('ko','lo'):return jsonify(error='Choose Korean or Lao'),400
        try:return jsonify(voices=available_voices(key,language))
        except Exception:return jsonify(error='Cannot load Korean voices. Check ElevenLabs Voices Read permission and saved Korean voices.'),502

    @app.route('/api/studio/tts',methods=['POST','OPTIONS'])
    def tts():
        if request.content_length is None or request.content_length>4096:return jsonify(error='Text request too large'),413
        data=request.get_json(silent=True) or {};text=data.get('text');language=data.get('language','ko')
        if data.get('consent') is not True or not isinstance(text,str) or not 1<=len(text.strip())<=240 or language not in ('ko','lo') or not re.search('[가-힣]' if language=='ko' else '[\u0e80-\u0eff]',text):
            return jsonify(error='Confirm sending 1–240 Korean or Lao characters'),400
        key=os.environ.get('ELEVENLABS_API_KEY','')
        if not key.startswith('sk_') or any(c.isspace() for c in key):return jsonify(error='ElevenLabs secret is not configured'),503
        if not _GATE.acquire(blocking=False):return jsonify(error='Another audio request is running; try again shortly'),429
        try:
            voice=data.get('voice') or os.environ.get('THANA_STUDIO_VOICE',VOICE)
            if not isinstance(voice,str) or not re.fullmatch(r'[A-Za-z0-9]{10,64}',voice):return jsonify(error='Invalid voice'),400
            if data.get('voice'):
                try:allowed={v['id'] for v in available_voices(key,language)}
                except Exception:return jsonify(error='Cannot verify selected voice'),502
                if voice not in allowed:return jsonify(error='Choose an available voice from your account'),400
            if not re.fullmatch(r'[A-Za-z0-9]{10,64}',voice):return jsonify(error='Voice configuration required'),503
            fingerprint=hashlib.sha256((request.studio_uid+'\0'+voice+'\0'+key+'\0'+language+'\0'+text.strip()).encode()).hexdigest()
            if fingerprint in cache:return Response(cache[fingerprint],mimetype='audio/mpeg')
            day=time.strftime('%Y-%m-%d',time.gmtime());usage_uid=request.studio_uid if language=='ko' else request.studio_uid+':lo'
            with sqlite3.connect(database) as db:
                db.execute('BEGIN IMMEDIATE')
                used=db.execute('SELECT attempts FROM usage WHERE uid=? AND day=?',(usage_uid,day)).fetchone()
                if used and used[0]>=app.config['STUDIO_DAILY_SPEECH_LIMIT']:return jsonify(error=f"Daily limit: {app.config['STUDIO_DAILY_SPEECH_LIMIT']} speech attempts"),429
                db.execute('INSERT INTO usage VALUES (?,?,1) ON CONFLICT(uid,day) DO UPDATE SET attempts=attempts+1',(usage_uid,day))
            try:raw=provider.generate(text,voice,key,allow_paid=os.environ.get('THANA_STUDIO_ALLOW_PAID','1')=='1',**({'language':'lo'} if language=='lo' else {}))
            except Exception:return jsonify(error='Lao speech requires Eleven v4 access; check plan, quota and key permissions' if language=='lo' else 'ElevenLabs unavailable: check plan, quota and key permissions'),502
            cache[fingerprint]=raw
            while len(cache)>20:cache.pop(next(iter(cache)))
            return Response(raw,mimetype='audio/mpeg')
        finally:_GATE.release()
    @app.route('/api/studio/slow-audio',methods=['POST','OPTIONS'])
    def slow():
        if request.content_length is None or request.content_length>6*1024*1024:
            return jsonify(error='Audio maximum 6 MB'),413
        if request.mimetype!='audio/wav' or request.args.get('rate') not in {'0.7','0.8','0.9'}:
            return jsonify(error='Choose 70%, 80% or 90% and PCM WAV'),400
        if not _GATE.acquire(blocking=False):return jsonify(error='Another operation is running'),429
        try:return Response(slow_audio(request.get_data(),float(request.args['rate'])),mimetype='audio/wav')
        except ValueError:return jsonify(error='Slow audio conversion failed'),400
        finally:_GATE.release()
    @app.route('/api/studio/mp4',methods=['POST','OPTIONS'])
    def mp4():
        if request.mimetype not in {'video/webm','video/mp4'}:return jsonify(error='Use a Studio recording'),400
        if not _GATE.acquire(blocking=False):return jsonify(error='Another operation is running'),429
        try:
            return Response(encode_mp4(request.get_data()),mimetype='video/mp4')
        except ValueError:return jsonify(error='MP4 conversion failed or exceeded limits'),400
        finally:_GATE.release()
    return app
