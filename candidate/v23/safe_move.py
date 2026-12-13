"""Same-volume move only; never copy/delete across volumes."""
import os
from pathlib import Path

def move_files(paths, folder, db, rename=None):
    folder=Path(folder).resolve(strict=True)
    if rename is None:
        if os.name!='nt': raise RuntimeError('僅支援 Windows 移動')
        rename=os.rename
    pairs=[]; seen=set()
    # One destination enumeration, not one enumeration per source file.
    occupied={p.name.casefold() for p in folder.iterdir()}
    destination_device=folder.stat().st_dev
    for src in map(Path,paths):
        if src.is_symlink() or not src.is_file(): raise ValueError(str(src))
        src=src.resolve(strict=True); dst=folder/src.name
        if src.parent==folder: raise ValueError('來源與目的資料夾相同')
        if src.stat().st_dev!=destination_device: raise ValueError('暫不支援跨磁碟移動，請使用複製')
        key=dst.name.casefold()
        if key in seen or key in occupied: raise FileExistsError(str(dst))
        seen.add(key); pairs.append((src,dst))
    done=[]
    try:
        with db.transaction() as conn:
            for src,dst in pairs:
                old,new=db._norm_path(src),db._norm_path(dst)
                if conn.execute('SELECT 1 FROM photos WHERE file_path=?',(new,)).fetchone(): raise ValueError('目的索引已存在')
                rename(src,dst); done.append((src,dst))
                conn.execute('UPDATE photos SET file_path=? WHERE file_path=?',(new,old))
    except Exception as exc:
        failures=[]
        for src,dst in reversed(done):
            try: rename(dst,src)
            except Exception as err: failures.append(f'{dst} -> {src}: {err}')
        if failures: raise RuntimeError('移動回退失敗，請保留檔案並人工確認：'+'; '.join(failures)) from exc
        raise
    return done
