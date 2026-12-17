import logging
from organize import duplicate_groups, checked_file, file_identity, check_identity
from takeout import reject_links
from safe_file_engine import compute_sha256

def plan_duplicates(paths, preferred, *, cancel=None, progress=None):
    preferred=reject_links(preferred).resolve(strict=True)
    result=[]
    for group in duplicate_groups(paths,cancel=cancel,progress=progress):
        ordered=sorted({reject_links(p).resolve(strict=True) for p in group},key=lambda p:(not p.is_relative_to(preferred),str(p).casefold(),str(p)))
        keep=ordered[0]; digest=compute_sha256(keep,cancel=cancel)
        result.extend((p,keep,digest) for p in ordered[1:])
    if cancel is not None and cancel.is_set():raise ValueError("去重規劃已取消")
    return result

def recycle_duplicates(plan, trash, *, cancel=None, progress=None):
    moved=[]; errors=[]; plan=tuple(plan)
    for i,(p,keep,digest) in enumerate(plan):
        if progress is not None:progress(i,len(plan),p)
        if cancel is not None and cancel.is_set():
            errors.extend((row[0],'已取消，未處理') for row in plan[i:]);break
        try:
            if p==keep: raise ValueError('保留檔不可回收')
            keeper_id=file_identity(keep); candidate_id=file_identity(p)
            checked_file(keep,digest); checked_file(p,digest)
            if cancel is not None and cancel.is_set():
                errors.extend((row[0],'已取消，未處理') for row in plan[i:]);break
            check_identity(keep,keeper_id);check_identity(p,candidate_id)
            # Bounded progress logging without photo paths. Native faults may
            # bypass Python exceptions; distinguish recycle from UI completion.
            if i==0 or i%100==0 or i==len(plan)-1:logging.info('Dedup native recycle: %d/%d',i+1,len(plan))
            trash(str(p)); moved.append(p)
        except Exception as e: errors.append((p,str(e)))
    if progress is not None:progress(len(moved)+len(errors),len(plan),None)
    return moved,errors


def recycle_after_readers(plan, trash, wait_for_readers, *, cancel=None, progress=None):
    """Run in operation worker; do not mutate while our decoders hold files."""
    plan=tuple(plan)
    logging.info('Dedup waiting for media readers: %d planned',len(plan))
    if cancel is not None and cancel.is_set():
        return [],[(p,'已取消，未處理') for p,_,_ in plan]
    if not wait_for_readers(15000):
        raise OSError('影像讀取尚未停止，未移除任何檔案；請稍後重試。')
    if cancel is not None and cancel.is_set():
        return [],[(p,'已取消，未處理') for p,_,_ in plan]
    logging.info('Dedup media readers idle; recycle begin')
    result=recycle_duplicates(plan,trash,cancel=cancel,progress=progress)
    logging.info('Dedup recycle complete: %d recycled, %d retained',len(result[0]),len(result[1]))
    return result

def recycle_with_display_aliases(plan, displayed, execute, trash, wait_for_readers, *, cancel=None, progress=None):
    """Map canonical plan paths to Gallery spellings before recycling any file.

    Only successful recycle results invalidate display keys. This mapping is
    for presentation, never authorization to recycle or follow a link.
    """
    import os
    from pathlib import Path
    from catalog_search import path_key
    plan = tuple(plan)
    def key(p):
        return os.path.normcase(os.path.abspath(os.fspath(p)))
    aliases = {key(p): [] for p, _, _ in plan}
    names = {Path(p).name.casefold() for p, _, _ in plan}
    parents = {}
    for p in displayed:
        if cancel is not None and cancel.is_set():
            break
        if Path(p).name.casefold() in names:
            canonical = path_key(p, scanned_parents=parents)
            if canonical in aliases:
                aliases[canonical].append(p)
    moved, errors = execute(plan, trash, wait_for_readers, cancel=cancel, progress=progress)
    # Do not resolve a removed file after recycling; its spelling may no longer
    # be expandable by Windows. Keep all known Gallery aliases of moved files.
    removed = list(dict.fromkeys(p for item in moved for p in (item, *aliases.get(key(item), ()))))
    return moved, errors, removed
