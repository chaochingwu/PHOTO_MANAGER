import logging
from collections import OrderedDict
from pathlib import Path
from organize import duplicate_groups, checked_file, file_identity, check_identity
from takeout import MEDIA, reject_links
from safe_file_engine import SafetyError, compute_sha256

def media_scope(visible, selected=()):
    """Only current visible media; a nonempty selection never falls back to all."""
    visible = tuple(dict.fromkeys(Path(p) for p in visible))
    selected = tuple(Path(p) for p in selected)
    allowed = set(visible)
    candidates = selected if selected else visible
    return tuple(dict.fromkeys(p for p in candidates
                               if p in allowed and p.suffix.lower() in MEDIA))

# The application's supported Live Photo format is HEIC/HEIF + MOV.
# Also protect same-stem JPEG + MOV conservatively: older devices may use JPEG.
_LIVE_STILLS={'.heic','.heif','.jpg','.jpeg'}
_LIVE_EXTS=_LIVE_STILLS|{'.mov'}

def _live_pair(path, *, cache=None, cancel=None):
    """Inspect the real sibling directory, not the filtered Gallery/selection.

    Case-insensitive stem/extension matching deliberately protects ambiguous
    pairs too. A directory read failure is not evidence of an absent companion.
    The cache is scoped to planning only; execution reads the directory anew.
    """
    p=Path(path)
    ext=p.suffix.lower()
    if ext not in _LIVE_EXTS:return False
    parent=reject_links(p.parent).resolve(strict=True)
    if cache is None:
        wanted=_LIVE_STILLS if ext=='.mov' else {'.mov'}
        stem=p.stem.casefold()
        for q in parent.iterdir():
            if cancel is not None and cancel.is_set():
                raise SafetyError('去重作業已取消')
            if q.suffix.lower() in wanted and q.stem.casefold()==stem:
                return True
        return False
    if parent in cache:
        siblings=cache[parent]
        cache.move_to_end(parent)
    else:
        siblings={}
        for q in parent.iterdir():
            if cancel is not None and cancel.is_set():
                raise SafetyError('去重規劃已取消')
            suffix=q.suffix.lower()
            if suffix in _LIVE_EXTS:
                siblings.setdefault(q.stem.casefold(),set()).add(suffix)
        if cache is not None:
            cache[parent]=siblings
            if len(cache)>8:cache.popitem(last=False)
    extensions=siblings.get(p.stem.casefold(),set())
    return bool(extensions & _LIVE_STILLS) if ext=='.mov' else '.mov' in extensions

def plan_duplicates(paths, preferred, *, cancel=None, progress=None):
    preferred=reject_links(preferred).resolve(strict=True)
    result=[]
    # Bound directory metadata retained during planning. Eviction only causes
    # a fresh read; it never treats a missing cache entry as an absent pair.
    pair_cache=OrderedDict()
    for group in duplicate_groups((Path(p) for p in paths if Path(p).suffix.lower() in MEDIA),cancel=cancel,progress=progress):
        ordered=sorted({reject_links(p).resolve(strict=True) for p in group},key=lambda p:(not p.is_relative_to(preferred),str(p).casefold(),str(p)))
        # Protect both halves even when only one is selected/visible. Do not
        # choose a paired item as keeper for an independent recycle plan.
        ordered=[p for p in ordered if not _live_pair(p,cache=pair_cache,cancel=cancel)]
        if len(ordered)<2:continue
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
            if Path(p).suffix.lower() not in MEDIA or Path(keep).suffix.lower() not in MEDIA:
                raise ValueError('去重僅允許支援的照片及影片')
            keeper_id=file_identity(keep); candidate_id=file_identity(p)
            checked_file(keep,digest); checked_file(p,digest)
            if cancel is not None and cancel.is_set():
                errors.extend((row[0],'已取消，未處理') for row in plan[i:]);break
            # Fresh sibling checks before any recycle; never trust the preview
            # cache when a companion may have appeared since approval.
            if _live_pair(p,cancel=cancel) or _live_pair(keep,cancel=cancel):
                raise SafetyError('Live Photo 配對檔保留，不支援單獨回收')
            if cancel is not None and cancel.is_set():
                errors.extend((row[0],'已取消，未處理') for row in plan[i:]);break
            check_identity(keep,keeper_id);check_identity(p,candidate_id)
            # Bounded progress logging without photo paths. Native faults may
            # bypass Python exceptions; distinguish recycle from UI completion.
            if i==0 or i%100==0 or i==len(plan)-1:logging.info('Dedup native recycle: %d/%d',i+1,len(plan))
            try:
                trash(str(p))
            except OSError as exc:
                # Retry only a reported name collision, never an ambiguous
                # missing source or a changed candidate/keeper.
                if not (isinstance(exc, FileExistsError) or getattr(exc,'winerror',None) in (80,183) or str(exc).strip().rstrip('.').casefold()=='the file exists'):
                    raise
                if cancel is not None and cancel.is_set():raise SafetyError('去重作業已取消')
                check_identity(keep,keeper_id);check_identity(p,candidate_id)
                checked_file(keep,digest);checked_file(p,digest)
                if _live_pair(p,cancel=cancel) or _live_pair(keep,cancel=cancel):
                    raise SafetyError('Live Photo 配對檔保留，不支援單獨回收')
                if cancel is not None and cancel.is_set():raise SafetyError('去重作業已取消')
                check_identity(keep,keeper_id);check_identity(p,candidate_id)
                logging.warning('Dedup native recycle collision: one verified retry')
                trash(str(p))
            moved.append(p)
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
