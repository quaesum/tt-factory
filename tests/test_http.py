"""Loopback integration tests; enable with TT_HTTP_TEST=1 when sockets are allowed."""
import json
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import urllib.parse
import wave
from http.server import ThreadingHTTPServer

import server as app


@unittest.skipUnless(os.environ.get('TT_HTTP_TEST') == '1', 'Set TT_HTTP_TEST=1 for loopback integration tests')
class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.old=app.DATA
        app.DATA=Path(cls.tmp.name)
        app.init()
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        cls.port=cls.http.server_port
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close(); cls.thread.join()
        app.DATA=cls.old
        cls.tmp.cleanup()

    def request(self,path,body=None,headers=None):
        h=dict(headers or {})
        raw=None
        if body is not None:
            raw=json.dumps(body).encode()
            h['Content-Type']='application/json'
        req=urllib.request.Request(f'http://127.0.0.1:{self.port}{path}',data=raw,headers=h)
        return urllib.request.urlopen(req,timeout=5)

    def test_html_and_state_no_secrets(self):
        with self.request('/') as r:
            self.assertIn('TT Factory',r.read().decode())
        with self.request('/api/state') as r:
            state=json.load(r)
        self.assertEqual(state['csrf'],app.SESSION)
        self.assertNotIn('TIKTOK_ACCESS_TOKEN',json.dumps(state))

    def test_mutation_requires_session_token(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/workflows',{'title':'test','prompt':'test'})
        self.assertEqual(caught.exception.code,400)
        caught.exception.close()

    def test_other_origins_rejected_even_with_token(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/workflows',{'title':'test','prompt':'test'},
                         {'X-Studio-Token':app.SESSION,'Origin':'https://unrelated.example'})
        caught.exception.close()

    def test_workflow_create_and_manual_story(self):
        headers={'X-Studio-Token':app.SESSION}
        with self.request('/api/workflows',{'title':'Manual','prompt':'My story','count':1},headers) as r:
            self.assertEqual(r.status,201)
            w=json.load(r)
        with self.request(f"/api/workflows/{w['id']}/edit",{'story_parts':[{'text':'Моя история.'}]},headers) as r:
            saved=json.load(r)
        self.assertEqual(saved['parts'][0]['text'],'Моя история.')

    def test_manual_cover_raw_upload_and_materials_export(self):
        headers={'X-Studio-Token':app.SESSION}
        with self.request('/api/workflows',{'title':'Cover upload','prompt':'Story','count':1},headers) as r:
            w=json.load(r)
        with self.request(f"/api/workflows/{w['id']}/edit",{'story_parts':[{'text':'Текст истории.'}]},headers) as r:
            w=json.load(r)
        png=app.command(['ffmpeg','-v','error','-f','lavfi','-i','color=c=red:s=64x64','-frames:v','1','-f','image2pipe','-vcodec','png','-threads','1','-'])
        req=urllib.request.Request(f"http://127.0.0.1:{self.port}/api/workflows/{w['id']}/parts/{w['parts'][0]['id']}/cover",data=png,headers=headers)
        with urllib.request.urlopen(req,timeout=10) as r:
            uploaded=json.load(r)
        with self.request('/media/'+uploaded['cover']) as r:
            self.assertTrue(r.read().startswith(b'\xff\xd8'))
        with self.request(f"/api/workflows/{w['id']}/materials",{},headers) as r:
            result=json.load(r)
        self.assertTrue((Path(result['path'])/'part-01/cover.jpg').is_file())
        self.assertFalse(result['opened'])

    def test_byte_ranges_for_audio_and_video_seeking(self):
        app.media_path('range.mp4').write_bytes(b'0123456789')
        with self.request('/media/range.mp4',headers={'Range':'bytes=2-5'}) as r:
            self.assertEqual(r.status,206)
            self.assertEqual(r.headers['Content-Range'],'bytes 2-5/10')
            self.assertEqual(r.headers.get('Cache-Control'),'no-store')
            self.assertEqual(r.read(),b'2345')

    def test_static_path_traversal_is_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/../server.py')
        caught.exception.close()

    def test_file_transfer_stays_checking_until_inspection_finishes(self):
        tid='b'*16
        def inspect(path,name,category):
            item=next(t for t in app.transfers() if t['id']==tid)
            self.assertEqual(item['status'],'checking')
            return {'id':'uploaded-asset'}
        req=urllib.request.Request(f'http://127.0.0.1:{self.port}/api/assets/upload',data=b'test video',
              headers={'X-Studio-Token':app.SESSION,'X-Filename':'video.mp4','X-Transfer-Id':tid})
        with patch.object(app,'make_asset',side_effect=inspect):
            with urllib.request.urlopen(req,timeout=5) as response:
                self.assertEqual(response.status,200)
        with self.request('/api/state') as response:
            state=json.load(response)
        t=next(t for t in state['transfers'] if t['id']==tid)
        self.assertEqual(t['status'],'ready')
        self.assertEqual(t['downloaded'],len(b'test video'))

    def test_file_inspection_error_is_persisted(self):
        tid='c'*16
        req=urllib.request.Request(f'http://127.0.0.1:{self.port}/api/assets/upload',data=b'bad video',
              headers={'X-Studio-Token':app.SESSION,'X-Filename':'bad.mp4','X-Transfer-Id':tid})
        with patch.object(app,'make_asset',side_effect=app.AppError('В файле нет видеодорожки')):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req,timeout=5)
            caught.exception.close()
        t=next(t for t in app.transfers() if t['id']==tid)
        self.assertEqual(t['status'],'failed')
        self.assertEqual(t['error'],'В файле нет видеодорожки')

    def test_upload_voice_profile_and_select_it_for_workflow(self):
        stream=io.BytesIO()
        with wave.open(stream,'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(24000)
            audio.writeframes(b'\0\0'*24000*4)
        req=urllib.request.Request(f'http://127.0.0.1:{self.port}/api/voices/upload',data=stream.getvalue(),
              headers={'X-Studio-Token':app.SESSION,'X-Voice-Name':urllib.parse.quote('Мой голос'),
                       'X-Reference-Text':urllib.parse.quote('Точная расшифровка записи.')})
        with urllib.request.urlopen(req,timeout=10) as response:
            self.assertEqual(response.status,201)
            voice=json.load(response)
        self.assertTrue(app.media_path(voice['reference_file']).is_file())
        w=app.create({'title':'История с голосом','prompt':'Идея','voice_profile_id':voice['id']})
        self.assertEqual(w['voice']['reference_file'],voice['reference_file'])
        self.assertEqual(w['voice']['reference_text'],'Точная расшифровка записи.')


if __name__=='__main__':
    unittest.main()
