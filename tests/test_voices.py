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


if __name__=='__main__':unittest.main()
