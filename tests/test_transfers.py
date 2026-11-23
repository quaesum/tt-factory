import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server as app


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.original=app.DATA
        app.DATA=Path(self.tmp.name)
        app.init()

    def tearDown(self):
        app.DATA=self.original
        self.tmp.cleanup()

    def test_progress_handles_unknown_size_and_ignores_provider_fields(self):
        t=app.create_transfer(None,'Видео','url')
        app.download_progress(t['id'],'TT_PROGRESS:'+json.dumps({'downloaded_bytes':1024,'speed':512,
                             'eta':None,'info_dict':{'private_provider_data':'do not save'}}))
        result=app.transfers()[0]
        self.assertEqual(result['downloaded'],1024)
        self.assertIsNone(result['total'])
        self.assertEqual(result['status'],'downloading')
        self.assertNotIn('private_provider_data',json.dumps(result))
        app.download_progress(t['id'],'TT_PROGRESS:not json')
        self.assertEqual(app.transfers()[0],result)

    def test_restart_marks_incomplete_transfers_failed_but_keeps_success(self):
        a=app.create_transfer(None,'Незавершённое','file',100)
        b=app.create_transfer(None,'Готовое','url')
        app.update_transfer(b['id'],status='ready',asset_id='asset')
        app.init()
        items={t['id']:t for t in app.transfers()}
        self.assertEqual(items[a['id']]['status'],'failed')
        self.assertIn('перезапуском',items[a['id']]['error'])
        self.assertEqual(items[b['id']]['status'],'ready')

    def test_duplicate_id_does_not_overwrite_existing_progress(self):
        t=app.create_transfer('a'*16,'First','file',100)
        app.update_transfer(t['id'],downloaded=80)
        with self.assertRaises(app.AppError): app.create_transfer(t['id'],'Duplicate','url')
        self.assertEqual(app.transfers()[0]['downloaded'],80)

    def process(self,code=0):
        class Process:
            def __init__(self,args,**kwargs):
                Path(args[args.index('-o')+1]).write_bytes(b'test video')
                self.stdout=io.StringIO('TT_PROGRESS:{"downloaded_bytes":10,"total_bytes":10}\nERROR: provider failed\n' if code else
                                       'TT_PROGRESS:{"downloaded_bytes":10,"total_bytes":10}\n')
                self.code=code
            def wait(self): return self.code
            def poll(self): return self.code
            def kill(self): self.code=-9
        return Process

    def test_success_only_after_video_validation(self):
        def inspect(path,title,category):
            self.assertEqual(app.transfers()[0]['status'],'checking')
            return {'id':'asset','name':title}
        with patch.object(app.subprocess,'Popen',self.process()),patch.object(app,'make_asset',side_effect=inspect):
            asset=app.download_asset({'url':'https://example.com/video.mp4','name':'Видео'})
        self.assertEqual(asset['id'],'asset')
        t=app.transfers()[0]
        self.assertEqual(t['status'],'ready')
        self.assertEqual(t['downloaded'],t['total'])
        self.assertEqual(t['asset_id'],'asset')

    def test_download_error_remains_visible_and_removes_partial_file(self):
        with patch.object(app.subprocess,'Popen',self.process(1)):
            with self.assertRaises(app.AppError): app.download_asset({'url':'https://example.com/video.mp4'})
        self.assertEqual(app.transfers()[0]['status'],'failed')
        self.assertIn('provider failed',app.transfers()[0]['error'])
        self.assertEqual(list((app.DATA/'media').iterdir()),[])

    def test_invalid_video_is_not_reported_ready(self):
        with patch.object(app.subprocess,'Popen',self.process()),patch.object(app,'make_asset',side_effect=app.AppError('Нет видеодорожки')):
            with self.assertRaises(app.AppError): app.download_asset({'url':'https://example.com/video.mp4'})
        self.assertEqual(app.transfers()[0]['status'],'failed')
        self.assertEqual(app.transfers()[0]['error'],'Нет видеодорожки')


if __name__=='__main__': unittest.main()
