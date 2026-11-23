import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import server as app

class MaterialsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=app.DATA;app.DATA=Path(self.tmp.name);app.init()
        self.w=app.create({'title':'Моя история','prompt':'Идея','count':1})
        self.w=app.edit(self.w['id'],{'story_parts':[{'title':'Начало','text':'Мой текст','caption':'Моя подпись'}]})
        self.pid=self.w['parts'][0]['id']

    def tearDown(self):
        app.DATA=self.old;self.tmp.cleanup()

    def png(self):
        return app.command(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s=80x80','-frames:v','1','-f','image2pipe','-vcodec','png','-threads','1','-'])

    def test_manual_cover_works_without_chat_job_and_preserves_media(self):
        p=self.w['parts'][0];p.update(audio='kept.wav',video='kept.mp4',draft={'status':'local'});app.save(self.w)
        result=app.upload_cover(self.w['id'],self.pid,self.png())
        p=app.load(self.w['id'])['parts'][0]
        self.assertEqual((p['audio'],p['video'],p['draft']),('kept.wav','kept.mp4',{'status':'local'}))
        probe=json.loads(app.command(['ffprobe','-v','error','-show_entries','stream=width,height','-of','json',str(app.media_path(result['cover']))]))
        self.assertEqual(probe['streams'][0],{'width':1080,'height':1920})
        old=p['cover'];app.upload_cover(self.w['id'],self.pid,self.png())
        self.assertNotEqual(app.load(self.w['id'])['parts'][0]['cover'],old)
        self.assertTrue(app.media_path(old).exists())

    def test_invalid_upload_never_changes_cover(self):
        for raw in (b'',b'not an image',b'\x89PNG\r\n\x1a\ninvalid'):
            with self.assertRaises(app.AppError):app.upload_cover(self.w['id'],self.pid,raw)
        self.assertNotIn('cover',app.load(self.w['id'])['parts'][0])
        self.assertEqual(list((app.DATA/'media').iterdir()),[])

    def test_export_is_complete_stable_and_does_not_change_sources(self):
        app.upload_cover(self.w['id'],self.pid,self.png())
        w=app.load(self.w['id']);p=w['parts'][0]
        for key,name in [('audio','voice.wav'),('video','video.mp4'),('subtitles','subtitles.ass')]:
            app.media_path(name).write_bytes(key.encode());p[key]=name
        app.save(w)
        result=app.export_materials(w['id']);folder=Path(result['path'])
        self.assertEqual((folder/'part-01/caption.txt').read_text(),'Моя подпись')
        self.assertEqual((folder/'part-01/voice.wav').read_bytes(),b'audio')
        self.assertTrue((folder/'part-01/cover.jpg').is_file())
        self.assertTrue((folder/'part-01/video.mp4').is_file())
        self.assertTrue((folder/'part-01/subtitles.ass').is_file())
        self.assertEqual(json.loads((folder/'story.json').read_text())['parts'][0]['id'],self.pid)
        self.assertEqual(app.export_materials(w['id'])['path'],result['path'])
        (folder/'part-01/voice.wav').write_bytes(b'user change')
        self.assertEqual(app.media_path('voice.wav').read_bytes(),b'audio')
        app.edit(w['id'],{'part_id':self.pid,'caption':'Новая подпись'})
        self.assertNotEqual(app.export_materials(w['id'])['path'],result['path'])
        self.assertEqual((folder/'part-01/caption.txt').read_text(),'Моя подпись')

    def test_missing_file_does_not_leave_partial_export(self):
        w=self.w;w['parts'][0]['video']='missing.mp4';app.save(w)
        with self.assertRaisesRegex(app.AppError,'не найден'):app.export_materials(w['id'])
        self.assertFalse((app.DATA/'exports').exists())

    def test_folder_open_failure_returns_usable_path(self):
        with patch.object(app.shutil,'which',return_value=None):
            result=app.export_materials(self.w['id'],True)
        self.assertFalse(result['opened']);self.assertTrue(result['error']);self.assertTrue(Path(result['path']).is_dir())
