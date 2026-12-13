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

    def test_slow_download_can_finish_after_former_deadline(self):
        deadlines=[]
        class Timer:
            def __init__(self,seconds,callback): self.callback=callback
            def start(self): deadlines.append(self.callback)
            def cancel(self): pass
        base=self.process()
        class SlowProcess(base):
            def __init__(self,args,**kwargs):
                super().__init__(args,**kwargs)
                class Output:
                    def __iter__(output):
                        # Simulate reaching every scheduled overall deadline
                        # before the provider finishes sending its video.
                        for callback in deadlines: callback()
                        return iter([])
                    def close(output): pass
                self.stdout=Output()
        with patch.object(app.threading,'Timer',Timer),patch.object(app.subprocess,'Popen',SlowProcess),patch.object(app,'make_asset',return_value={'id':'slow'}):
            result=app.download_asset({'url':'https://example.com/slow.mp4'})
        self.assertEqual(result['id'],'slow')
        self.assertEqual(app.transfers()[0]['status'],'ready')

    def test_file_size_boundary_is_checked_before_streaming(self):
        from unittest.mock import Mock
        for size,accepted in ((5 * 1024**3,True),(5 * 1024**3+1,False)):
            with self.subTest(size=size):
                handler=object.__new__(app.Handler)
                handler.path='/api/assets/upload'
                handler.headers={'X-Studio-Token':app.SESSION,'Content-Length':str(size),'X-Filename':'large.mp4'}
                handler.same_origin=lambda: None
                # An interrupted body checks admission and bounded streaming
                # without allocating or transferring a 5 GB fixture.
                handler.rfile=io.BytesIO(b'')
                handler.send_json=Mock()
                app.Handler.do_POST(handler)
                response=handler.send_json.call_args.args[0]
                if accepted:
                    self.assertEqual(response['error'],'Загрузка прервана')
                    self.assertTrue(any(t['total']==size for t in app.transfers()))
                else:
                    self.assertIn('5 ГБ',response['error'])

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

    def test_cancel_stops_active_download_and_removes_partial_files(self):
        import threading
        started, stopped = threading.Event(), threading.Event()
        class Output:
            def __iter__(self):
                started.set()
                stopped.wait(3)
                return iter([])
            def close(self): pass
        class Process:
            def __init__(self,args,**kwargs):
                target=Path(args[args.index('-o')+1])
                target.with_suffix('.mp4.part').write_bytes(b'partial')
                self.stdout=Output()
            def poll(self): return -9 if stopped.is_set() else None
            def wait(self): return -9
            def kill(self): stopped.set()
        errors=[]
        def work():
            try: app.download_asset({'url':'https://example.com/v','transfer_id':'c'*16})
            except app.AppError as exc: errors.append(str(exc))
        with patch.object(app.subprocess,'Popen',Process):
            thread=threading.Thread(target=work);thread.start()
            self.assertTrue(started.wait(2))
            try: app.cancel_transfer('c'*16)
            finally: stopped.set();thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(app.transfers()[0]['status'],'cancelled')
        self.assertEqual(list((app.DATA/'media').iterdir()),[])
        app.download_progress('c'*16,'TT_PROGRESS:{"downloaded_bytes":100}')
        self.assertEqual(app.transfers()[0]['status'],'cancelled')
        app.init()
        self.assertEqual(app.transfers()[0]['status'],'cancelled')

    def test_cancel_during_validation_rolls_back_asset_and_does_not_report_success(self):
        import threading
        checking, release = threading.Event(), threading.Event()
        def inspect(path,title,category):
            with app.db() as con:
                con.execute('INSERT INTO assets VALUES (?,?)', ('incoming',json.dumps({'id':'incoming'})))
            checking.set();release.wait(3)
            return {'id':'incoming','name':title}
        errors=[]
        def work():
            try: app.download_asset({'url':'https://example.com/v','transfer_id':'d'*16})
            except app.AppError as exc: errors.append(str(exc))
        with patch.object(app.subprocess,'Popen',self.process()),patch.object(app,'make_asset',side_effect=inspect):
            thread=threading.Thread(target=work);thread.start()
            self.assertTrue(checking.wait(2))
            try: app.cancel_transfer('d'*16)
            finally: release.set();thread.join(3)
        self.assertTrue(errors)
        self.assertEqual(app.assets(),[])
        self.assertEqual(app.transfers()[0]['status'],'cancelled')

    def test_finished_download_cannot_be_cancelled_or_deleted(self):
        t=app.create_transfer(None,'Finished','url')
        app.update_transfer(t['id'],status='ready',asset_id='kept')
        self.assertEqual(app.cancel_transfer(t['id'])['status'],'ready')
        self.assertEqual(app.transfers()[0]['asset_id'],'kept')

    def test_cancel_kills_real_loader_and_child_process(self):
        import os
        import sys
        import threading
        real_popen=app.subprocess.Popen
        started=threading.Event()
        processes=[]
        child_ids=[]
        progress=app.download_progress
        def report(tid,line):
            progress(tid,line);started.set()
        def spawn(args,**kwargs):
            target=Path(args[args.index('-o')+1])
            code=('import subprocess,sys,time;from pathlib import Path;'
                  'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]);'
                  'Path(sys.argv[1]).write_text(str(p.pid));'
                  'print(\'TT_PROGRESS:{"downloaded_bytes":1}\',flush=True);time.sleep(60)')
            marker=target.with_suffix('.pid')
            process=real_popen([sys.executable,'-u','-c',code,str(marker)],**kwargs)
            processes.append((process,marker))
            return process
        def work():
            try: app.download_asset({'url':'https://example.com/v','transfer_id':'e'*16})
            except app.AppError: pass
        with patch.object(app.subprocess,'Popen',spawn),patch.object(app,'download_progress',side_effect=report):
            thread=threading.Thread(target=work);thread.start()
            try:
                self.assertTrue(started.wait(3))
                child_ids.append(int(processes[0][1].read_text()))
                app.cancel_transfer('e'*16)
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(processes[0][0].poll())
                for pid in child_ids:
                    state=Path(f'/proc/{pid}/stat')
                    self.assertTrue(not state.exists() or state.read_text().split()[2]=='Z')
            finally:
                for process,_ in processes: app.kill_download(process)
                thread.join(3)
        self.assertEqual(app.transfers()[0]['status'],'cancelled')


if __name__=='__main__': unittest.main()
