"""Delete one typed project; optionally clean only unshared project-owned files."""
import json
from pathlib import Path
import re
import shutil
from clip_sources import SOURCE_LOCK,safe_path,remove_file


def strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,dict):
        for item in value.values():yield from strings(item)
    elif isinstance(value,list):
        for item in value:yield from strings(item)


def owned_media(value):
    if isinstance(value,dict):
        for key,item in value.items():
            if key in ('audio','video','cover','subtitles','preview','speech_progress') and isinstance(item,str) and item:
                yield item
            elif key=='artifacts' and isinstance(item,list):
                for name in item:
                    if not isinstance(name,str):raise ValueError('Неверный список файлов проекта')
                    yield name
            elif key not in ('voice','transcript','chat_analysis'):
                yield from owned_media(item)
    elif isinstance(value,list):
        for item in value:yield from owned_media(item)


class ProjectDeleter:
    TABLES={'stories':'workflows','clips':'clip_workflows'}
    def __init__(self,store,root):
        self.store=store;self.root=Path(root).resolve()
        with store.db() as c:c.execute('CREATE TABLE IF NOT EXISTS project_deletions(id TEXT PRIMARY KEY,body TEXT NOT NULL)')

    def records(self):
        with self.store.db() as c:
            tables={r['name'] for r in c.execute("select name from sqlite_master where type='table'")}
            return [(table,r['id'],json.loads(r['body'])) for table in ('workflows','clip_workflows','assets','voices','settings','transfers') if table in tables for r in c.execute('select id,body from '+table)]

    def folders(self,kind,wid):
        if kind=='clips':return [(self.root/'export'/'smart-clips',self.root/'export'/'smart-clips'/wid)]
        return [(self.root/'export',self.root/'export'/wid),
                (self.store.data/'exports',self.store.data/'exports'/wid),
                (self.root/'output'/'generated-covers',self.root/'output'/'generated-covers'/wid)]

    def delete(self,kind,wid,delete_files=False,confirmed=False):
        if kind not in self.TABLES or not isinstance(wid,str) or not re.fullmatch('[a-f0-9]{16}',wid):raise ValueError('Неверный workflow')
        if type(delete_files) is not bool or confirmed is not True:raise ValueError('Подтвердите удаление workflow')
        table=self.TABLES[kind];key=kind+':'+wid
        with SOURCE_LOCK:
            records=self.records();w=next((v for t,i,v in records if t==table and i==wid),None)
            if w is None:raise ValueError('Workflow не найден')
            if w.get('running'):raise ValueError('Дождитесь завершения workflow перед удалением')
            with self.store.db() as c:row=c.execute('select body from project_deletions where id=?',(key,)).fetchone()
            if row:
                journal=json.loads(row['body'])
                if not delete_files:raise ValueError('Удаление файлов уже начато. Повторите его завершение.')
            elif not delete_files:
                with self.store.db() as c:c.execute('delete from '+table+' where id=?',(wid,))
                return {'deleted':True,'delete_files':False,'kind':kind,'id':wid}
            else:journal={'files':sorted(set(owned_media(w)))}
            other=[v for t,i,v in records if not(t==table and i==wid)]
            references=list(s for record in other for s in strings(record))
            shared={Path(s).name for s in references}
            media=self.store.data/'media'
            paths=[safe_path(media,self.store.media_path(name)) for name in journal['files'] if name not in shared]
            folders=[]
            for parent,folder in self.folders(kind,wid):
                folder=safe_path(parent,folder)
                # Other projects may explicitly reference a prior export snapshot.
                if any(Path(s).is_absolute() and Path(s).is_relative_to(folder) for s in references):continue
                if folder.exists():
                    if any(p.is_symlink() for p in folder.rglob('*')):raise ValueError('Символические ссылки в папке проекта запрещены')
                    folders.append(folder)
            if not row:
                w.update(deleting=True,deleting_with_files=True,error='Удаление workflow не завершено. Повторите удаление при файловой ошибке.')
                with self.store.db() as c:
                    c.execute('insert into project_deletions values (?,?)',(key,json.dumps(journal)))
                    c.execute('update '+table+' set body=? where id=?',(json.dumps(w,ensure_ascii=False),wid))
            for path in paths:remove_file(path)
            for folder in folders:shutil.rmtree(folder)
            with self.store.db() as c:
                c.execute('delete from '+table+' where id=?',(wid,))
                c.execute('delete from project_deletions where id=?',(key,))
            return {'deleted':True,'delete_files':True,'kind':kind,'id':wid}

    def recover(self):
        with self.store.db() as c:keys=[r['id'] for r in c.execute('select id from project_deletions')]
        errors=[]
        for key in keys:
            try:
                kind,wid=key.split(':',1);self.delete(kind,wid,True,True)
            except (OSError,ValueError) as exc:errors.append(str(exc))
        return errors
