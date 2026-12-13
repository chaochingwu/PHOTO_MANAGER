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
            trash(str(p)); moved.append(p)
        except Exception as e: errors.append((p,str(e)))
    if progress is not None:progress(len(moved)+len(errors),len(plan),None)
    return moved,errors
