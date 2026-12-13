import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import server as app


class VoiceProfilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=app.DATA;app.DATA=Path(self.tmp.name);app.init()
        self.source=app.DATA/'reference.wav';self.source.write_bytes(b'reference')

    def tearDown(self):
        app.DATA=self.old;self.tmp.cleanup()

    def create(self):
        def convert(args,**kwargs):Path(args[-1]).write_bytes(b'converted reference')
        with patch.object(app,'duration',return_value=8),patch.object(app,'command',side_effect=convert):
            return app.create_voice(self.source,'Рассказчица','Точная расшифровка образца.')

    def test_profile_snapshots_sample_and_assigns_to_workflow(self):
        v=self.create()
        self.source.unlink()
        self.assertTrue(app.media_path(v['reference_file']).is_file())
        w=app.create({'title':'История','prompt':'Идея','voice_profile_id':v['id']})
        self.assertEqual(w['voice']['profile_id'],v['id'])
        self.assertEqual(w['voice']['reference_text'],'Точная расшифровка образца.')
        self.assertEqual(w['voice']['instructions'],'')

    def test_short_reference_rejected_without_creating_profile(self):
        with patch.object(app,'duration',return_value=1):
            with self.assertRaises(app.AppError):app.create_voice(self.source,'Голос','Текст.')
        self.assertEqual(app.voices(),[])

    def test_base_profile_rejects_unsupported_delivery_instruction(self):
        v=self.create()
        w=app.create({'title':'История','prompt':'Идея','voice_profile_id':v['id']})
        with self.assertRaisesRegex(app.AppError,'подачу из образца'):
            app.edit(w['id'],{'voice':{'voice':'vivian','speed':1,'instructions':'Шёпотом'}})
        self.assertEqual(app.load(w['id'])['voice']['instructions'],'')

    def test_preview_uses_real_duration_to_calibrate_rate(self):
        v=self.create()
        with patch.object(app,'synthesize_audio',return_value=15):
            app.preview_voice(v['id'],{'text':' '.join(['слово']*30)})
            deadline=time.time()+2
            while v['id'] in app.VOICE_ACTIVE and time.time()<deadline:time.sleep(.01)
        result=app.load_voice(v['id'])
        self.assertEqual(result['status'],'ready')
        self.assertEqual(result['preview']['duration'],15)
        self.assertEqual(result['words_per_minute'],120)

    def test_preview_failure_is_visible(self):
        v=self.create()
        with patch.object(app,'synthesize_audio',side_effect=app.AppError('Qwen недоступен')):
            app.preview_voice(v['id'],{'text':'Пробная реплика.'})
            deadline=time.time()+2
            while v['id'] in app.VOICE_ACTIVE and time.time()<deadline:time.sleep(.01)
        result=app.load_voice(v['id'])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['error'],'Qwen недоступен')

    def test_saved_profile_forces_base_reference_contract(self):
        v=self.create()
        settings=app.settings()|{'gradio_python':__import__('sys').executable,'gradio_model':'VoiceDesign 1.7B'}
        voice={'voice':'vivian','instructions':'','speed':1,'reference_file':v['reference_file'],'reference_text':v['reference_text']}
        with patch.object(app,'settings',return_value=settings),patch.object(app.subprocess,'run') as process,patch.object(app,'duration',return_value=7):
            process.return_value.returncode=0
            app.synthesize_audio('Тест',voice,app.media_path('preview.wav'))
        config=json.loads(process.call_args.kwargs['input'])
        self.assertEqual(config['gradio_model'],'Base 1.7B · по образцу')
        self.assertEqual(config['reference_audio'],str(app.media_path(v['reference_file'])))
        self.assertEqual(config['reference_text'],v['reference_text'])

    def test_expressive_profile_uses_fish_with_direction_without_changing_story_text(self):
        v=self.create()
        app.save_voice(v | {'fish_expressive': True})
        w=app.create({'title':'История','prompt':'Идея','voice_profile_id':v['id']})
        original='Она выдержала паузу. [pause 250ms] Потом ответила.'
        part={'index':1,'text':original,'audio':''}
        w['parts']=[part]
        with patch.dict(app.os.environ, {'OPENROUTER_API_KEY':'test'}), \
             patch.object(app,'request',return_value=b'a'*1200) as request, \
             patch.object(app,'run_process',return_value=app.subprocess.CompletedProcess([],0)), \
             patch.object(app,'duration',return_value=7):
            app.speech(w,part)
        url,payload=request.call_args.args
        self.assertEqual(url,app.OPENROUTER_SPEECH_URL)
        self.assertEqual(payload['model'],'fish-audio/s3-pro:free')
        self.assertIn('emotionally expressive storytelling',payload['input'])
        self.assertTrue(payload['input'].endswith('Она выдержала паузу. Потом ответила.'))
        self.assertEqual(payload['input_references'][-1],{'type':'text','text':v['reference_text']})
        self.assertEqual(part['text'],original)

    def test_rename_keeps_preview_and_existing_workflow_snapshot(self):
        v=self.create()
        v.update(status='ready',preview={'audio':'preview.wav','text':'Проба','duration':10},words_per_minute=145)
        app.save_voice(v)
        w=app.create({'title':'История','prompt':'Идея','voice_profile_id':v['id']})
        result=app.edit_voice(v['id'],{'name':'Новое название'})
        self.assertEqual(app.load_voice(v['id'])['name'],'Новое название')
        self.assertEqual(result['preview'],v['preview'])
        self.assertEqual(result['words_per_minute'],145)
        self.assertEqual(app.load(w['id'])['voice']['profile_name'],'Рассказчица')

    def test_changed_reference_invalidates_audition_without_altering_workflow(self):
        v=self.create()
        v.update(status='ready',preview={'audio':'old.wav'},words_per_minute=145,audition={'status':'approved'})
        app.save_voice(v)
        w=app.create({'title':'История','prompt':'Идея','voice_profile_id':v['id']})
        result=app.edit_voice(v['id'],{'reference_text':'Исправленная точная расшифровка.'})
        self.assertIsNone(result['preview'])
        self.assertEqual(result['status'],'reference_ready')
        self.assertEqual(result['words_per_minute'],132)
        self.assertNotIn('audition',result)
        self.assertEqual(app.load(w['id'])['voice']['reference_text'],v['reference_text'])

    def test_invalid_or_busy_settings_leave_voice_unchanged(self):
        v=self.create()
        for body in ({'name':''},{'reference_text':''},{'name':'x'*101}):
            with self.assertRaises(app.AppError):app.edit_voice(v['id'],body)
            self.assertEqual(app.load_voice(v['id']),v)
        app.VOICE_ACTIVE.add(v['id'])
        try:
            with self.assertRaises(app.AppError):app.edit_voice(v['id'],{'name':'Изменение'})
        finally:
            app.VOICE_ACTIVE.discard(v['id'])
        self.assertEqual(app.load_voice(v['id']),v)


if __name__=='__main__':unittest.main()
