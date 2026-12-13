import copy
import json
import os
import shutil
import struct
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import server as app
from qwen_bridge import synthesize


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data = app.DATA
        app.DATA = Path(self.tmp.name)
        app.init()
        self.w = app.create({'title': 'Тайна квартиры', 'prompt': 'Три соседки и одна тайна', 'count': 3})

    def tearDown(self):
        app.DATA = self.old_data
        self.tmp.cleanup()

    def generated(self):
        parts = [{'title': f'Часть {i}', 'text': ('Сегодня я вернулась домой. ' * 25).strip(), 'caption': 'История #тайна'} for i in range(3)]
        plan = {'characters': [{'name': 'Я', 'role': 'соседка', 'look': 'тридцать лет'}], 'conflict': 'Тайна', 'secret': 'Ключ',
                'twist': 'Ключ чужой', 'finale': 'Правда', 'beats': [{'summary': f'Часть {i}', 'ending': 'Дверь'} for i in range(3)]}
        meta = {'parts': [{'caption': 'Соседка прячет ключ', 'hashtags': ['соседи'], 'cover_title': 'Чужой ключ',
                           'cover_scene': 'Дверь', 'emotion': 'тревога'}] * 3}
        replies = [plan] + [{'parts': [p]} for p in parts] + [meta]
        with patch.object(app, 'request', side_effect=[{'choices': [{'message': {'content': json.dumps(r)}}]} for r in replies]):
            app.generate(self.w)
        return self.w['parts']

    def test_creation_persists_voice_and_parts_count(self):
        self.assertEqual(app.load(self.w['id'])['count'], 3)
        self.assertEqual(self.w['voice']['voice'], 'vivian')

    def test_bad_settings_are_atomic(self):
        before = app.settings()
        for payload in ({'speed': 50}, {'tts_url': 'file:///tmp/a'}, {'gradio_seed': 'nan'}, {'unexpected': 'x'}):
            with self.assertRaises(app.AppError):
                app.update_settings(payload)
            self.assertEqual(app.settings(), before)

    def test_generation_requires_exact_part_count(self):
        with patch.object(app, 'request', return_value={'choices':[{'message':{'content':'{"parts":[]}'}}]}):
            with self.assertRaises(app.AppError):
                app.generate(self.w)
        self.assertEqual(app.load(self.w['id'])['parts'], [])

    def test_generation_keeps_one_publication_per_part(self):
        parts = self.generated()
        self.assertEqual(len(parts), 3)
        self.assertEqual(len({p['id'] for p in parts}), 3)
        self.assertTrue(all(p['draft'] is None for p in parts))

    def test_word_error_rate_and_pause_tags(self):
        self.assertEqual(app.compare('Я [pause 300ms] пришла домой.', 'Я пришла домой'), 0)
        self.assertAlmostEqual(app.compare('Я пришла домой', 'Я ушла домой'), 1/3, places=3)
        self.assertEqual(app.compare('Ёжик!', 'ежик'), 0)

    def test_asr_does_not_certify_pronunciation(self):
        p = self.generated()[0]
        p['audio'] = 'test.wav'
        app.media_path(p['audio']).write_bytes(b'RIFF audio')
        with patch.object(app, 'settings', return_value=app.settings() | {'asr_adapter':'http'}), patch.object(app, 'request', return_value={'text': p['text']}):
            app.check(self.w, p)
        self.assertTrue(p['check']['passed'])
        self.assertFalse(p['check']['approved'])

    def test_unapproved_audio_blocks_render(self):
        p = self.generated()[0]
        p['audio'] = 'a.wav'
        p['check'] = {'passed': True, 'approved': False}
        with patch.object(app, 'command') as cmd:
            with self.assertRaises(app.AppError):
                app.render(self.w, p)
        cmd.assert_not_called()

    def test_edit_invalidates_derived_media(self):
        p = self.generated()[0]
        p.update(audio='a.wav', check={'approved':True}, video='v.mp4', clip={'start':0}, draft={'status':'local'})
        app.save(self.w)
        changed = app.edit(self.w['id'], {'part_id': p['id'], 'text': 'Совсем другой текст.'})['parts'][0]
        self.assertEqual(changed['audio'], '')
        self.assertIsNone(changed['draft'])
        self.assertIsNone(changed['clip'])

    def test_sent_draft_cannot_be_edited(self):
        p = self.generated()[0]
        p['draft'] = {'status':'processing', 'publish_id':'123'}
        app.save(self.w)
        with self.assertRaises(app.AppError):
            app.edit(self.w['id'], {'part_id':p['id'], 'text':'Новый текст'})

    def test_unique_segments_across_workflows_and_insufficient_background(self):
        p = self.generated()[0]
        asset = {'id':'asset', 'duration':100}
        p['clip'] = app.allocate(self.w, p, asset, 40)
        app.save(self.w)
        other = app.create({'title':'Другая', 'prompt':'История'})
        q = {'id':'other-part'}
        clip = app.allocate(other, q, asset, 35)
        self.assertEqual(clip['start'], 40)
        other['parts'] = [q | {'clip':clip}]
        app.save(other)
        with self.assertRaises(app.AppError):
            app.allocate(self.w, self.w['parts'][1], asset, 30)

    def test_fractional_audio_duration_never_reuses_a_background_frame(self):
        p=self.generated()[0]
        asset={'id':'asset','duration':10}
        p['clip']=app.allocate(self.w,p,asset,1.0004)
        app.save(self.w)
        second=app.allocate(self.w,self.w['parts'][1],asset,1.0004)
        self.assertGreaterEqual(second['start'],p['clip']['duration'])
        self.assertAlmostEqual(second['start']*30,round(second['start']*30))

    def test_render_maps_only_voice_track(self):
        p = self.generated()[0]
        p.update(audio='a.wav', duration=10, check={'approved':True,'words':[{'word':'Сегодня','start':0,'end':1}]})
        self.w['asset_id'] = 'asset'
        asset = {'id':'asset', 'file':'source.mp4', 'duration':100}
        with patch.object(app, 'narration_audio_filter', return_value='atempo=1,loudnorm=I=-14:TP=-1.5:LRA=7'), patch.object(app, 'assets', return_value=[asset]), patch.object(app, 'duration', return_value=10), patch.object(app, 'command') as cmd:
            app.render(self.w, p)
        args = cmd.call_args[0][0]
        self.assertIn('1:a:0', args)
        self.assertIn('loudnorm=I=-14:TP=-1.5:LRA=7', args[args.index('-af')+1])
        self.assertNotIn('0:a:0', args)
        self.assertTrue(any('scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,ass=' in str(a) for a in args))

    def test_draft_preparation_idempotent(self):
        p = self.generated()[0]
        p['video'] = 'ready.mp4'
        app.prepare_draft(self.w, p)
        first = copy.deepcopy(p['draft'])
        app.prepare_draft(self.w, p)
        self.assertEqual(first, p['draft'])
        self.assertEqual(p['draft']['status'], 'local')

    def test_uncertain_tiktok_upload_blocks_duplicates(self):
        p = self.generated()[0]
        p['video'] = 'v.mp4'
        app.media_path('v.mp4').write_bytes(b'a' * 100)
        with patch.object(app, 'tiktok', return_value={'upload_url':'https://open-upload.tiktokapis.com/video/?upload=1','publish_id':'pid'}), patch.object(app, 'request', side_effect=app.AppError('Network')):
            with self.assertRaises(app.AppError):
                app.upload_draft(self.w, p)
        saved = app.load(self.w['id'])['parts'][0]['draft']
        self.assertEqual(saved['publish_id'], 'pid')
        self.assertEqual(saved['status'], 'uploading')
        with self.assertRaises(app.AppError):
            app.upload_draft(self.w, p)

    def test_tiktok_upload_chunks_follow_official_remainder_rule(self):
        p = self.generated()[0]
        p['video'] = 'large.mp4'
        with app.media_path(p['video']).open('wb') as f:
            f.truncate(25 * 1024 * 1024 + 123)
        with patch.object(app, 'tiktok', return_value={'upload_url':'https://open-upload.tiktokapis.com/video/','publish_id':'pid'}) as init, patch.object(app, 'request', return_value=b'') as upload:
            app.upload_draft(self.w, p)
        info = init.call_args[0][0]['source_info']
        self.assertEqual(info['total_chunk_count'], 2)
        self.assertEqual(len(upload.call_args_list[0].kwargs['raw']), 10*1024*1024)
        self.assertEqual(len(upload.call_args_list[1].kwargs['raw']), 15*1024*1024+123)
        self.assertEqual(p['draft']['status'], 'processing')

    def test_tiktok_inbox_requires_observed_remote_status(self):
        p = self.generated()[0]
        p['draft'] = {'status':'processing','publish_id':'pid'}
        with patch.object(app, 'tiktok', return_value={'status':'SEND_TO_USER_INBOX'}):
            app.refresh_draft(self.w, p)
        self.assertEqual(p['draft']['status'], 'inbox')

    def test_gradio_contract_exact_order_and_pause_preserved(self):
        ref=app.DATA/'ref.wav'; ref.write_bytes(b'ref')
        output=app.DATA/'downloaded.wav'; output.write_bytes(b'RIFF test')
        config=app.settings() | {'gradio_device':'GPU','reference_audio':str(ref), 'root':str(app.ROOT), 'text':'Я [pause 300ms] пришла.', 'output':str(app.DATA/'voice.wav')}
        calls=[]
        class Job:
            def done(self): return True
            def result(self): return str(output),'Готово'
        class Client:
            def __init__(self,*args,**kwargs): pass
            def submit(self,*args,**kwargs):
                calls.append((args,kwargs)); return Job()
        synthesize(config,Client,lambda p: {'file':p})
        args,kwargs=calls[0]
        self.assertEqual(args[:7], (config['text'],'vivian','GPU',137,'continuous','eco','Base 1.7B · по образцу'))
        self.assertEqual(args[10], config['reference_text'])
        self.assertEqual(kwargs, {'api_name':'/synthesize'})
        self.assertEqual(Path(config['output']).read_bytes(), b'RIFF test')

    def test_jobs_dont_start_twice(self):
        app.ACTIVE.add(self.w['id'])
        try:
            with self.assertRaises(app.AppError): app.start(self.w['id'], 'generate')
        finally:
            app.ACTIVE.discard(self.w['id'])

    def test_pipeline_processes_all_audio_before_review_stop(self):
        self.generated()
        def voice(w,p):
            p['audio']='fake.wav'; app.save(w)
        def asr(w,p):
            p['check']={'approved':False}; app.save(w)
        with patch.dict(app.STAGES, {'speech':voice,'check':asr}):
            app.start(self.w['id'],'pipeline')
            deadline=time.time()+3
            while self.w['id'] in app.ACTIVE and time.time()<deadline: time.sleep(.01)
        w=app.load(self.w['id'])
        self.assertFalse(w['running'])
        self.assertTrue(all(p['audio'] and p['check'] for p in w['parts']))
        self.assertTrue(w['error'])

    def test_media_path_rejects_traversal(self):
        for name in ('../studio.sqlite3','/etc/passwd','.secret','a/b.wav'):
            with self.assertRaises(app.AppError): app.media_path(name)

    def test_manual_story_and_clone_reset_media(self):
        w=app.edit(self.w['id'],{'story_parts':[{'text':f'Моя история {i}'} for i in range(3)]})
        w['parts'][0].update(audio='voice.wav',video='ready.mp4',check={'approved':True},draft={'status':'inbox'})
        app.save(w)
        cloned=app.clone(w['id'])
        self.assertEqual(cloned['parts'][0]['text'],w['parts'][0]['text'])
        self.assertNotEqual(cloned['parts'][0]['id'],w['parts'][0]['id'])
        self.assertEqual(cloned['parts'][0]['audio'],'')
        self.assertIsNone(cloned['parts'][0]['draft'])

    def test_subtitles_required_and_injection_escaped(self):
        p=self.generated()[0]
        p['duration']=10
        with self.assertRaises(app.AppError): app.subtitles(p)
        p['text']=r'{\pos(0,0)}опасно'
        p['check']={'words':[{'word':r'{\pos(0,0)}опасно','start':.3,'end':1.7}]}
        content=app.subtitles(p).read_text()
        self.assertIn('0:00:00.30,0:00:01.70',content)
        self.assertNotIn(r'{\pos',content)
        self.assertIn('PlayResX: 1080',content)
        self.assertIn('PlayResY: 1920',content)

    def test_subtitle_groups_limit_words_and_pause_gap(self):
        p=self.generated()[0]
        p['duration']=30
        p['text']=' '.join(f'слово{i}' for i in range(14))
        p['check']={'words':[{'word':f'слово{i}','start':i,'end':i+.5} for i in range(14)]}
        lines=[x for x in app.subtitles(p).read_text().splitlines() if x.startswith('Dialogue:')]
        self.assertGreaterEqual(len(lines),3)
        for line in lines:
            self.assertLessEqual(len(line.split(',,')[-1].split()),6)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Media tools not installed')
    def test_real_ffmpeg_pipeline_unique_background_and_voice_only(self):
        source = app.media_path('background.mp4')
        app.command(['ffmpeg','-y','-f','lavfi','-i','testsrc2=size=180x320:rate=30',
                     '-f','lavfi','-i','sine=frequency=400:sample_rate=24000',
                     '-t','5','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',
                     '-c:a','aac',str(source)])
        asset = app.make_asset(source, 'Test background', 'unboxing')
        self.w['asset_id'] = asset['id']
        parts = self.generated()
        for p in parts[:2]:
            voice = app.media_path(f"voice-{p['index']}.wav")
            app.command(['ffmpeg','-y','-f','lavfi','-i','sine=frequency=800:sample_rate=24000',
                         '-t','1.2',str(voice)])
            p.update(audio=voice.name, duration=app.duration(voice), check={'approved':True,'words':[{'word':'Тест','start':0,'end':1.1}]})
            app.save(self.w)
            app.render(self.w,p)
            app.prepare_draft(self.w,p)
            probe=json.loads(app.command(['ffprobe','-v','error','-show_streams','-of','json',str(app.media_path(p['video']))]))
            self.assertEqual(len(probe['streams']),2)
            video=next(s for s in probe['streams'] if s['codec_type']=='video')
            self.assertEqual((video['width'],video['height']),(1080,1920))
            self.assertEqual(video['r_frame_rate'],'30/1')
            pcm=app.command(['ffmpeg','-v','error','-i',str(app.media_path(p['video'])),
                             '-map','0:a:0','-t','1','-ac','1','-ar','8000','-f','s16le','pipe:1'])
            samples=struct.unpack('<'+'h'*(len(pcm)//2),pcm)
            crossings=sum(a<0<=b for a,b in zip(samples,samples[1:]))
            self.assertTrue(780 < crossings < 820, f'Expected voice-only 800Hz, got {crossings}')
        self.assertGreaterEqual(parts[1]['clip']['start'],parts[0]['clip']['start']+parts[0]['clip']['duration'])


if __name__ == '__main__':
    unittest.main()
