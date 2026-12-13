"""Explicitly selected exact duplicates; retain originals in a recoverable folder."""
from pathlib import Path
import json, os, uuid
from organize import checked_file, in_recovery, RECOVERY
from safe_file_engine import SafetyError, compute_sha256
from takeout import reject_links

class DuplicateRecovery:
    def __init__(self,engine):
        self.engine=engine; self.logs=engine.state_dir/'duplicate_history';self.logs.mkdir(exist_ok=True)
    def _append(self,log,row):
        with log.open('a',encoding='utf-8') as f:
            f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
    def preview(self,groups,selected):
        chosen={reject_links(p) for p in selected}; actions=[]; seen=set()
        for group in groups:
            paths=tuple(dict.fromkeys(reject_links(p) for p in group)); remove=[p for p in paths if p in chosen]
            if not remove:continue
            keep=[p for p in paths if p not in chosen]
            if not keep:raise SafetyError('每組必須至少保留一份')
            digest=compute_sha256(keep[0]); checked_file(keep[0],digest)
            for p in remove:
                if p in seen or in_recovery(p) or in_recovery(keep[0]):raise SafetyError('重複選取或復原區無效')
                self._check_pair(p);checked_file(p,digest);seen.add(p);actions.append((p,keep[0],digest))
        if seen!=chosen:raise SafetyError('選取檔案不在重複群組')
        return tuple(actions)
    def _check_pair(self,p):
        if p.suffix.lower() in ('.heic','.heif','.mov'):
            extensions={'.heic','.heif'} if p.suffix.lower()=='.mov' else {'.mov'}
            if any(q.stem.casefold()==p.stem.casefold() and q.suffix.lower() in extensions for q in p.parent.iterdir()):raise SafetyError('Live Photo 配對檔暫不支援單獨清除')
    def execute(self,actions):
        actions=tuple(actions);selected={a[0] for a in actions}
        if len(selected)!=len(actions) or any(a[1] in selected for a in actions):raise SafetyError('保留檔不可同時移除')
        for p,k,h in actions:
            if p==k or in_recovery(p) or in_recovery(k):raise SafetyError('無效來源')
            self._check_pair(p);checked_file(p,h);checked_file(k,h)
        log=self.logs/(uuid.uuid4().hex+'.jsonl');self._append(log,{'event':'START'});count=0
        for p,k,h in actions:
            self._check_pair(p);checked_file(p,h);checked_file(k,h)
            folder=reject_links(p.parent/RECOVERY/uuid.uuid4().hex);folder.mkdir(parents=True,exist_ok=False)
            rec=folder/p.name;row={'source':str(p),'keep':str(k),'recovery':str(rec),'sha256':h}
            self._append(log,dict(row,event='PREPARED'));checked_file(p,h);checked_file(k,h)
            if rec.exists():raise SafetyError('復原位置已存在')
            os.rename(p,rec);checked_file(rec,h);self._append(log,dict(row,event='MOVED'));count+=1
        self._append(log,{'event':'END','count':count});return log,count
    def recent(self):return sorted(self.logs.glob('*.jsonl'),key=lambda p:p.stat().st_mtime_ns,reverse=True)
    def undo(self,log):
        log=reject_links(log)
        if log.parent!=self.logs.absolute():raise SafetyError('無效紀錄')
        rows=[json.loads(s) for s in log.read_text(encoding='utf-8').splitlines()];done={r['source'] for r in rows if r['event']=='RESTORED'};count=0
        for r in reversed([r for r in rows if r['event']=='PREPARED']):
            if r['source'] in done:continue
            src,rec=map(Path,(r['source'],r['recovery'])); h=r['sha256']
            if not rec.exists():continue
            if in_recovery(src) or not in_recovery(rec):raise SafetyError('無效復原路徑')
            checked_file(rec,h);reject_links(src)
            if src.exists() or src.is_symlink():raise SafetyError('原位置已有檔案，不覆寫')
            self._append(log,dict(r,event='RESTORE_PREPARED'))
            self.engine.safe_copy_or_overwrite(rec,src,allow_overwrite=False,expected_source_sha256=h);checked_file(src,h)
            self._append(log,dict(r,event='RESTORED'));count+=1
        return count
