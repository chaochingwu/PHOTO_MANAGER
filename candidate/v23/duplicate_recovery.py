"""Recoverable exact-duplicate removal with idempotent metadata merge."""
from pathlib import Path
import hashlib
import json
import os
import uuid

from organize import checked_file, in_recovery, RECOVERY
from safe_file_engine import SafetyError, compute_sha256
from takeout import reject_links
from takeout import MEDIA


def _migration_id(log: Path, record: dict) -> str:
    if record.get("migration_id"):
        return str(record["migration_id"])
    raw="\\0".join((log.name,str(record.get("source","")),str(record.get("keep",""))))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _restore_temp_path(source: Path, raw_path) -> Path:
    temp=reject_links(Path(raw_path))
    if temp.parent!=source.parent or not temp.name.startswith(f".{source.name}.prismora-restore-") or not temp.name.endswith(".tmp"):
        raise SafetyError("重複檔案復原暫存路徑不合法")
    return temp


def reconcile_duplicate_metadata(db, logs_dir: Path | str) -> dict:
    """Recover metadata merges after a crash between moving a duplicate and SQLite."""
    root=Path(logs_dir)
    report={"merged":0,"already_applied":0,"no_metadata":0,"warnings":[]}
    if not root.exists():
        return report
    for log in sorted(root.glob("*.jsonl")):
        try:
            rows=[json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception as exc:
            report["warnings"].append(f"{log.name}: Journal 無法解析：{exc}")
            continue
        prepared={}
        events={}
        for row in rows:
            source=row.get("source")
            event=row.get("event")
            if not source or not event:
                continue
            if event=="PREPARED":
                prepared[source]=row
            else:
                events.setdefault(source,[]).append(row)
        for source,record in prepared.items():
            try:
                key=_migration_id(log,record)
                history=events.get(source,[])
                original=reject_links(Path(record["source"]))
                keeper=reject_links(Path(record["keep"]))
                recovery=reject_links(Path(record["recovery"]))
                digest=record["sha256"]
                if in_recovery(original) or in_recovery(keeper) or not in_recovery(recovery):
                    raise SafetyError("重複檔案、保留檔或復原路徑不合法")
                if original.suffix.lower() not in MEDIA or keeper.suffix.lower() not in MEDIA:
                    raise SafetyError("重複清理 Journal 含非媒體檔")
                if recovery.parent.parent!=original.parent/RECOVERY or recovery.name!=original.name:
                    raise SafetyError("重複檔案復原路徑與來源不一致")
                restored_event=next((e for e in reversed(history) if e.get("event")=="RESTORED"),None)
                restore_intent=next((e for e in reversed(history) if e.get("event")=="RESTORE_PUBLISH_PREPARED"),None)
                restore_complete=bool(restored_event)
                if not restore_complete and restore_intent and original.exists():
                    from organize import check_identity
                    check_identity(original,restore_intent.get("temp_identity"))
                    checked_file(original,digest)
                    restore_complete=True
                if db.has_duplicate_metadata_migration(key):
                    prior_outcome=db.get_duplicate_metadata_outcome(key)
                    if prior_outcome!="DUPLICATE_HASH_MISMATCH" and not restore_complete and not original.exists() and db.get_photo(original) and recovery.exists():
                        checked_file(recovery,digest)
                        db.relocate_photo(original,recovery,migration_id=key+":recovery-path",expected_sha256=digest)
                    if restore_complete:
                        checked_file(original,digest)
                        db.relocate_photo(recovery,original,migration_id=key+":undo",expected_sha256=digest)
                    report["already_applied"]+=1
                    continue
                moved=any(e.get("event") in ("MOVED","RESTORED") for e in history)
                if not moved and (original.exists() or not recovery.exists()):
                    continue
                if not recovery.is_file() or not keeper.is_file():
                    raise SafetyError("重複檔案或保留檔不存在，Metadata 未合併")
                checked_file(recovery,digest)
                checked_file(keeper,digest)
                outcome=db.merge_duplicate_metadata(original,keeper,recovery,digest,migration_id=key)
                if outcome=="NO_DUPLICATE_METADATA":
                    report["no_metadata"]+=1
                else:
                    report["merged"]+=1
                if restore_complete:
                    db.relocate_photo(recovery,original,migration_id=key+":undo",expected_sha256=digest)
                if outcome in ("DUPLICATE_HASH_MISMATCH","ARCHIVED_KEEPER_STALE_CREATED"):
                    report["warnings"].append(f"{log.name}:{source}: Metadata 結果 {outcome}，請核對封存紀錄。")
            except Exception as exc:
                report["warnings"].append(f"{log.name}:{source}: {exc}")
    return report


class DuplicateRecovery:
    def __init__(self,engine):
        self.engine=engine
        self.logs=engine.state_dir/'duplicate_history'
        self.logs.mkdir(parents=True,exist_ok=True)

    def _append(self,log,row):
        with log.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(row,ensure_ascii=False,default=str)+'\n')
            stream.flush()
            os.fsync(stream.fileno())

    def preview(self,groups,selected):
        chosen={reject_links(p) for p in selected}
        actions=[]
        seen=set()
        for group in groups:
            paths=tuple(dict.fromkeys(reject_links(p) for p in group))
            remove=[p for p in paths if p in chosen]
            if not remove:
                continue
            keep=[p for p in paths if p not in chosen]
            if not keep:
                raise SafetyError('每組必須至少保留一份')
            digest=compute_sha256(keep[0])
            checked_file(keep[0],digest)
            for p in remove:
                if p in seen or in_recovery(p) or in_recovery(keep[0]):
                    raise SafetyError('重複選取或復原區無效')
                self._check_pair(p)
                self._check_pair(keep[0])
                checked_file(p,digest)
                seen.add(p)
                actions.append((p,keep[0],digest))
        if seen!=chosen:
            raise SafetyError('選取檔案不在重複群組')
        return tuple(actions)

    def _check_pair(self,p):
        ext=p.suffix.lower()
        stills={'.heic','.heif','.jpg','.jpeg'}
        paired=stills if ext=='.mov' else ({'.mov'} if ext in stills else set())
        if paired and any(q.stem.casefold()==p.stem.casefold() and q.suffix.lower() in paired for q in p.parent.iterdir()):
            raise SafetyError('Live Photo 配對檔暫不支援單獨清除')

    def execute(self,actions,*,db=None,cancel=None,progress=None,return_details=False):
        actions=tuple(actions)
        selected={a[0] for a in actions}
        if len(selected)!=len(actions) or any(a[1] in selected for a in actions):
            raise SafetyError('保留檔不可同時移除')
        from collections import OrderedDict
        from auto_dedup import _live_pair
        pair_cache=OrderedDict()
        for index,(p,k,digest) in enumerate(actions):
            if cancel is not None and cancel.is_set():
                if return_details:return None,[],[(p,'已取消，未處理') for p,_,_ in actions]
                raise SafetyError('重複清理預檢已取消')
            if p==k or in_recovery(p) or in_recovery(k):
                raise SafetyError('無效來源')
            if p.suffix.lower() not in MEDIA or k.suffix.lower() not in MEDIA:
                raise SafetyError('僅允許媒體檔案參與重複清理')
            if _live_pair(p,cache=pair_cache,cancel=cancel) or _live_pair(k,cache=pair_cache,cancel=cancel):
                raise SafetyError('Live Photo 配對檔暫不支援單獨清除')
            checked_file(p,digest)
            checked_file(k,digest)
        log=self.logs/(uuid.uuid4().hex+'.jsonl')
        self._append(log,{'event':'START','count':len(actions)})
        moved=[]
        errors=[]
        for index,(p,k,digest) in enumerate(actions):
            if cancel is not None and cancel.is_set():
                errors.extend((item[0],'已取消，未處理') for item in actions[index:])
                break
            if progress is not None:
                progress(index,len(actions),p)
            folder=None
            record=None
            try:
                self._check_pair(p)
                self._check_pair(k)
                checked_file(p,digest)
                checked_file(k,digest)
                folder=reject_links(p.parent/RECOVERY/uuid.uuid4().hex)
                folder.mkdir(parents=True,exist_ok=False)
                recovery=folder/p.name
                migration_id=f'{log.stem}:{index}'
                record={'source':str(p),'keep':str(k),'recovery':str(recovery),'sha256':digest,'migration_id':migration_id}
                self._append(log,dict(record,event='PREPARED'))
                if recovery.exists() or recovery.is_symlink():
                    raise SafetyError('復原位置已存在')
                os.rename(p,recovery)
                moved.append(p)
                checked_file(recovery,digest)
                checked_file(k,digest)
                self._append(log,dict(record,event='MOVED'))
                if db is not None:
                    outcome=db.merge_duplicate_metadata(p,k,recovery,digest,migration_id=migration_id)
                    if outcome in ('DUPLICATE_HASH_MISMATCH','ARCHIVED_KEEPER_STALE_CREATED'):
                        errors.append((p,f'Metadata 結果 {outcome}；原始紀錄已保留'))
            except Exception as exc:
                if record is not None and not p.exists() and Path(record['recovery']).exists() and p not in moved:
                    moved.append(p)
                errors.append((p,str(exc)))
            if progress is not None:
                progress(index+1,len(actions),p)
        try:
            self._append(log,{'event':'END','count':len(moved),'errors':len(errors)})
        except OSError:
            pass
        return (log,moved,errors) if return_details else (log,len(moved))

    def recent(self):
        return sorted(self.logs.glob('*.jsonl'),key=lambda p:p.stat().st_mtime_ns,reverse=True)

    def undo(self,log,*,db=None):
        log=reject_links(log)
        if log.parent!=self.logs.absolute():
            raise SafetyError('無效紀錄')
        rows=[json.loads(line) for line in log.read_text(encoding='utf-8').splitlines() if line.strip()]
        restored={r['source']:r for r in rows if r.get('event')=='RESTORED'}
        restore_intents={r['source']:r for r in rows if r.get('event')=='RESTORE_PUBLISH_PREPARED'}
        restore_prepared={r['source']:r for r in rows if r.get('event')=='RESTORE_PREPARED'}
        count=0
        from organize import file_identity,check_identity,native_move
        for record in reversed([r for r in rows if r.get('event')=='PREPARED']):
            src,recovery=map(Path,(record['source'],record['recovery']))
            digest=record['sha256']
            if record['source'] in restored:
                continue
            if not recovery.exists():
                continue
            if in_recovery(src) or not in_recovery(recovery) or src.suffix.lower() not in MEDIA:
                raise SafetyError('無效復原路徑')
            if recovery.parent.parent!=src.parent/RECOVERY or recovery.name!=src.name:
                raise SafetyError('復原路徑與原始檔案不一致')
            checked_file(recovery,digest)
            reject_links(src)
            intent=restore_intents.get(record['source'])
            if intent:
                temp=_restore_temp_path(src,intent['temp'])
                expected=intent.get('temp_identity')
                if src.exists():
                    if not expected:
                        raise SafetyError('復原目的已存在且缺少身分紀錄，不覆寫')
                    check_identity(src,expected)
                    checked_file(src,digest)
                    if db is not None:
                        db.relocate_photo(recovery,src,migration_id=record.get('migration_id',_migration_id(log,record))+":undo",expected_sha256=digest)
                    self._append(log,dict(record,event='RESTORED',restored_identity=expected))
                    count+=1
                    continue
                if temp.exists():
                    if expected:
                        check_identity(temp,expected)
                    checked_file(temp,digest)
                    identity=file_identity(temp)
                    native_move(temp,src,identity)
                    check_identity(src,identity)
                    checked_file(src,digest)
                    if db is not None:
                        db.relocate_photo(recovery,src,migration_id=record.get('migration_id',_migration_id(log,record))+":undo",expected_sha256=digest)
                    self._append(log,dict(record,event='RESTORED',restored_identity=identity))
                    count+=1
                    continue
                raise SafetyError('復原暫存檔不存在，保留復原副本')
            prepared=restore_prepared.get(record['source'])
            if prepared:
                temp=_restore_temp_path(src,prepared['temp'])
                if temp.exists():
                    checked_file(temp,digest)
                    identity=file_identity(temp)
                    self._append(log,dict(record,event='RESTORE_PUBLISH_PREPARED',temp=str(temp),temp_identity=identity))
                    native_move(temp,src,identity)
                    check_identity(src,identity)
                    checked_file(src,digest)
                    if db is not None:
                        db.relocate_photo(recovery,src,migration_id=record.get('migration_id',_migration_id(log,record))+":undo",expected_sha256=digest)
                    self._append(log,dict(record,event='RESTORED',restored_identity=identity))
                    count+=1
                    continue
            if src.exists() or src.is_symlink():
                raise SafetyError('原位置已有檔案，不覆寫')
            temp=src.with_name(f'.{src.name}.prismora-restore-{uuid.uuid4().hex}.tmp')
            self._append(log,dict(record,event='RESTORE_PREPARED',temp=str(temp)))
            self.engine.safe_copy_or_overwrite(recovery,temp,allow_overwrite=False,expected_source_sha256=digest)
            checked_file(temp,digest)
            identity=file_identity(temp)
            self._append(log,dict(record,event='RESTORE_PUBLISH_PREPARED',temp=str(temp),temp_identity=identity))
            native_move(temp,src,identity)
            check_identity(src,identity)
            checked_file(src,digest)
            if db is not None:
                db.relocate_photo(recovery,src,migration_id=record.get('migration_id',_migration_id(log,record))+":undo",expected_sha256=digest)
            self._append(log,dict(record,event='RESTORED',restored_identity=identity))
            count+=1
        return count
