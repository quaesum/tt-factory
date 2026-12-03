"""Source-scoped locks and recoverable deletion of application-owned files."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import threading

SOURCE_LOCK=threading.RLock()
SOURCE_ACTIVE={}
SOURCE_EXCLUSIVE=set()


def source_key(store,asset_id): return (str(store.data.resolve()),asset_id)

@contextmanager
def source_job(store,asset_id,exclusive=False):
    key=source_key(store,asset_id)
    with SOURCE_LOCK:
        if key in SOURCE_EXCLUSIVE or exclusive and SOURCE_ACTIVE.get(key):raise ValueError('Исходник уже используется или скачивается')
        if store.asset(asset_id).get('file_state') in ('deleting','restoring'): raise ValueError('Исходник удаляется')
        SOURCE_ACTIVE[key]=SOURCE_ACTIVE.get(key,0)+1
        if exclusive:SOURCE_EXCLUSIVE.add(key)
    try: yield
    finally:
        with SOURCE_LOCK:
            SOURCE_ACTIVE[key]-=1
            if not SOURCE_ACTIVE[key]: SOURCE_ACTIVE.pop(key)
            if exclusive:SOURCE_EXCLUSIVE.discard(key)


def remove_file(path): path.unlink(missing_ok=True)


def safe_path(root,path):
    root=Path(root).resolve(); path=Path(path)
    # Every parent is checked before resolution, not only the final link.
    try: rel=path.absolute().relative_to(root)
    except ValueError: raise ValueError('Файл находится вне управляемой папки') from None
    cur=root
    for part in rel.parts:
        if part in ('..','.'): raise ValueError('Недопустимый путь очистки')
        cur=cur/part
        if cur.is_symlink(): raise ValueError('Очистка символических ссылок запрещена')
    if not path.resolve().is_relative_to(root): raise ValueError('Путь вышел за пределы управляемой папки')
    return path


class SourceManager:
    def __init__(self,store,export_dir): self.store=store; self.export_dir=Path(export_dir)
    def _check(self,aid):
        if SOURCE_ACTIVE.get(source_key(self.store,aid)): raise ValueError('Исходник используется активной задачей')
        for w in self.store.list():
            if w['source_asset_id']==aid and w.get('deleting'):raise ValueError('Сначала завершите удаление workflow')
            if w['source_asset_id']==aid and w.get('running'): raise ValueError('Дождитесь завершения обработки исходника')
        with self.store.db() as c:
            stories=[json.loads(r['body']) for r in c.execute('SELECT body FROM workflows')]
            transfers=[json.loads(r['body']) for r in c.execute('SELECT body FROM transfers')]
        if any(w.get('asset_id')==aid or any((p.get('clip') or {}).get('asset_id')==aid for p in w.get('parts',[])) for w in stories):
            raise ValueError('Исходник используется в True Stories. Сначала смените фон истории')
        if any(t.get('asset_id')==aid and t.get('status') not in ('ready','failed','cancelled') for t in transfers): raise ValueError('Исходник ещё скачивается')
    def delete_source(self,asset_id,mode,confirmed=False):
        if mode not in ('file','permanent'): raise ValueError('Неизвестный режим удаления')
        if mode=='permanent' and confirmed is not True: raise ValueError('Подтвердите удаление исходника и всех нарезок')
        with SOURCE_LOCK:
            self._check(asset_id); asset=self.store.asset(asset_id)
            if asset.get('file_state')=='restoring':raise ValueError('Исходник скачивается')
            if mode=='file':
                if asset.get('file_state')=='deleting': raise ValueError('Продолжите полное удаление')
                if asset.get('file'): remove_file(safe_path(self.store.data/'media',self.store.media_path(asset['file'])))
                asset.update(file=None,file_state='deleted');self.store.save_asset(asset)
                return {'deleted':'file','asset_id':asset_id}
            with self.store.db() as c: row=c.execute('SELECT body FROM source_deletions WHERE id=?',(asset_id,)).fetchone()
            if row: cleanup=json.loads(row['body'])
            else:
                workflows=[w for w in self.store.list() if w['source_asset_id']==asset_id]
                files={asset['file']} if asset.get('file') else set()
                for w in workflows:
                    files.update(w.get('artifacts',[]))
                    for out in w.get('outputs',[]): files.update(out[k] for k in ('video','subtitles','preview') if out.get(k))
                # Preserve any file explicitly referenced by a different source.
                with self.store.db() as c: assets=[json.loads(r['body']) for r in c.execute('SELECT body FROM assets')]
                shared={a.get('file') for a in assets if a['id']!=asset_id}
                for w in self.store.list():
                    if w['source_asset_id']!=asset_id: shared.update(w.get('artifacts',[]))
                files-=shared
                for name in files: safe_path(self.store.data/'media',self.store.media_path(name))
                cleanup={'files':sorted(files),'workflows':[w['id'] for w in workflows], 'temp_dirs':[p.name for p in (self.store.data/'tmp').glob('asr-'+asset_id+'-*')]}
                asset['file_state']='deleting'
                with self.store.db() as c:
                    c.execute('INSERT INTO source_deletions VALUES (?,?)',(asset_id,json.dumps(cleanup)))
                    c.execute('UPDATE assets SET body=? WHERE id=?',(json.dumps(asset),asset_id))
            return self._cleanup(asset_id,cleanup)
    def _cleanup(self,aid,cleanup):
        for name in cleanup['files']: remove_file(safe_path(self.store.data/'media',self.store.media_path(name)))
        for name in cleanup.get('temp_dirs',[]):
            if Path(name).name!=name:raise ValueError('Неверный временный путь')
            folder=safe_path(self.store.data/'tmp',self.store.data/'tmp'/name)
            if folder.exists():shutil.rmtree(folder)
        for wid in cleanup['workflows']:
            if len(wid)!=16 or any(c not in '0123456789abcdef' for c in wid): raise ValueError('Неверный идентификатор папки экспорта')
            folder=safe_path(self.export_dir,self.export_dir/wid)
            if folder.exists(): shutil.rmtree(folder)
        with self.store.db() as c:
            for wid in cleanup['workflows']: c.execute('DELETE FROM clip_workflows WHERE id=?',(wid,))
            for row in c.execute('SELECT id,body FROM transfers').fetchall():
                transfer=json.loads(row['body'])
                if transfer.get('asset_id')==aid: c.execute('DELETE FROM transfers WHERE id=?',(row['id'],))
            c.execute('DELETE FROM assets WHERE id=?',(aid,));c.execute('DELETE FROM source_deletions WHERE id=?',(aid,))
        return {'deleted':'permanent','asset_id':aid}
    def discard_restoration(self,asset):
        with SOURCE_LOCK:
            if asset.get('file'):remove_file(safe_path(self.store.data/'media',self.store.media_path(asset['file'])))
            with self.store.db() as c:
                for row in c.execute('SELECT id,body FROM transfers').fetchall():
                    t=json.loads(row['body'])
                    if t.get('asset_id')==asset['id']:
                        t.update(asset_id=asset.get('restore_target_id'),status='failed',error='Повторное скачивание не завершено')
                        c.execute('UPDATE transfers SET body=? WHERE id=?',(json.dumps(t),row['id']))
                c.execute('DELETE FROM assets WHERE id=?',(asset['id'],))
    def resume_restorations(self):
        with self.store.db() as c:assets=[json.loads(r['body']) for r in c.execute('SELECT body FROM assets')]
        for asset in assets:
            if asset.get('file_state')=='restoring':
                try:self.discard_restoration(asset)
                except (OSError,ValueError):pass

    def resume_source_deletions(self):
        with self.store.db() as c: rows=c.execute('SELECT id,body FROM source_deletions').fetchall()
        errors=[]
        for r in rows:
            try:
                with SOURCE_LOCK: self._cleanup(r['id'],json.loads(r['body']))
            except (OSError,ValueError) as exc: errors.append({'asset_id':r['id'],'error':str(exc)[:300]})
        return errors
