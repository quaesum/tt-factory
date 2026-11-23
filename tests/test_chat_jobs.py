import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server as app


class ChatJobsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = app.DATA
        app.DATA = Path(self.tmp.name)
        app.init()
        self.w = app.create({'title':'ChatGPT', 'prompt':'Семейная тайна', 'count':2, 'seconds':90, 'story_provider':'chatgpt'})

    def tearDown(self):
        app.DATA = self.old
        self.tmp.cleanup()

    def story(self):
        w = app.start(self.w['id'], 'pipeline')
        job = w['chat_jobs']['story']
        return {'kind':'story', 'job_id':job['id'], 'parts':[
            {'title':f'Часть {i+1}', 'text':' '.join(['слово']*198), 'caption':'#история'} for i in range(2)]}

    def test_chat_mode_never_calls_local_llm_and_wait_survives_restart(self):
        with patch.object(app, 'request', side_effect=AssertionError('No API calls')):
            result = self.story()
        app.init()
        w = app.load(self.w['id'])
        self.assertFalse(w['running'])
        self.assertNotIn(w['id'], app.ACTIVE)
        self.assertEqual(w['chat_jobs']['story']['status'], 'waiting')
        self.assertEqual(app.prepare_chat_job(w['id'],'story')['chat_jobs']['story']['id'],result['job_id'])
        saved = app.complete_chat_job(w['id'], result)
        self.assertEqual(len(saved['parts']),2)
        self.assertEqual(saved['chat_jobs']['story']['status'],'completed')
        with self.assertRaises(app.AppError):
            app.complete_chat_job(w['id'],result)

    def test_any_short_part_rejects_entire_story_then_retry_succeeds(self):
        body = self.story()
        body['parts'][1]['text'] = 'Только одно предложение.'
        with self.assertRaisesRegex(app.AppError,'Часть 2'):
            app.complete_chat_job(self.w['id'],body)
        self.assertEqual(app.load(self.w['id'])['parts'],[])
        body['parts'][1]['text'] = ' '.join(['слово']*198)
        self.assertEqual(len(app.complete_chat_job(self.w['id'],body)['parts']),2)

    def test_changed_voice_rate_invalidates_story_job(self):
        body = self.story()
        w = app.load(self.w['id']);w['voice']['words_per_minute']=100;app.save(w)
        with self.assertRaisesRegex(app.AppError,'изменились'):
            app.complete_chat_job(w['id'],body)

    def test_cover_import_normalizes_image_and_tracks_each_part(self):
        w = app.complete_chat_job(self.w['id'],self.story())
        w = app.prepare_chat_job(w['id'],'covers')
        # Real PNG fixture generated and decoded through ffmpeg.
        png = app.command(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s=80x80','-frames:v','1','-f','image2pipe','-vcodec','png','-threads','1','-'])
        for i,p in enumerate(w['parts']):
            w = app.complete_chat_job(w['id'],{'kind':'covers','job_id':w['chat_jobs']['covers']['id'],
                'part_id':p['id'],'image_base64':base64.b64encode(png).decode()})
            cover = app.media_path(w['parts'][i]['cover'])
            probe = app.command(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=width,height','-of','json',str(cover)])
            self.assertEqual(json.loads(probe)['streams'][0],{'width':1080,'height':1920})
            self.assertEqual(w['chat_jobs']['covers']['status'],'waiting' if i==0 else 'completed')

    def test_stale_cover_job_rejects_changed_story_and_invalid_files(self):
        w = app.complete_chat_job(self.w['id'],self.story())
        w = app.prepare_chat_job(w['id'],'covers')
        body = {'kind':'covers','job_id':w['chat_jobs']['covers']['id'],'part_id':w['parts'][0]['id'],'image_base64':'not-base64'}
        with self.assertRaisesRegex(app.AppError,'PNG'):
            app.complete_chat_job(w['id'],body)
        app.edit(w['id'],{'part_id':w['parts'][0]['id'],'text':'Другая история.'})
        with self.assertRaisesRegex(app.AppError,'изменились'):
            app.complete_chat_job(w['id'],body)
        new = app.prepare_chat_job(w['id'],'covers')
        self.assertNotEqual(new['chat_jobs']['covers']['id'],body['job_id'])

    def test_manual_existing_story_cannot_be_overwritten(self):
        body = self.story()
        app.edit(self.w['id'],{'story_parts':[{'text':'Моя часть.'},{'text':'Конец.'}]})
        with self.assertRaisesRegex(app.AppError,'новой истории'):
            app.complete_chat_job(self.w['id'],body)
