"""Read-only Google Takeout staging and unambiguous sidecar matching."""
from __future__ import annotations
import datetime as dt
import json, shutil, stat, tempfile, zipfile, re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from collections import defaultdict
from safe_file_engine import SafetyError

MEDIA = {'.jpg','.jpeg','.heic','.heif','.png','.gif','.webp','.tif','.tiff','.bmp','.dng','.raw','.mov','.mp4','.m4v','.avi','.mkv','.3gp'}

def safe_relative(value):
    s = str(value).replace('\\','/')
    p = PurePosixPath(s)
    w = PureWindowsPath(s)
    if not s or p.is_absolute() or w.drive or any(x in ('','.', '..') for x in s.split('/')):
        raise SafetyError(f'Unsafe relative path: {value}')
    for part in p.parts:
        if (part.endswith((' ','.')) or any(ord(c)<32 or c in '<>:"|?*' for c in part)
            or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", part, re.I)):
            raise SafetyError(f'Invalid Windows path component: {part}')
    return Path(*p.parts)

def reject_links(path):
    path = Path(path).absolute()
    for p in (path, *path.parents):
        if p.is_symlink() or (p.exists() and getattr(p.lstat(),'st_file_attributes',0)&0x400):
            raise SafetyError(f'Linked/reparse path rejected: {p}')
    return path

def media_groups(sources, source_groups=None):
    """Pair unique HEIC/HEIF+MOV within the same logical source folder."""
    buckets = {}
    source_groups = source_groups or {}
    for src in sources:
        buckets.setdefault((source_groups.get(src, str(src.parent)), src.stem.casefold()), []).append(src)
    for group in buckets.values():
        if len(group) == 2 and {p.suffix.lower() for p in group} in ({'.heic', '.mov'}, {'.heif', '.mov'}):
            yield sorted(group, key=lambda p: p.suffix.lower() == '.mov')
        else:
            yield from ([p] for p in group)

def reserve_media_targets(stem, candidates, reserved, *, number_conflicts=True):
    """Shared no-overwrite allocation for a single file or a Live Photo pair.
    The caller supplies validated (source, destination) pairs for each stem.
    """
    counter = 0
    while True:
        pairs = candidates(stem + (f'_{counter}' if counter else ''))
        keys = [str(dst).casefold() for _, dst in pairs]
        if len(keys) != len(set(keys)):
            raise SafetyError('Duplicate target names')
        if all(not dst.exists() and not dst.is_symlink() and key not in reserved
               for (_, dst), key in zip(pairs, keys)):
            reserved.update(keys)
            return pairs
        if not number_conflicts:
            raise SafetyError(f'同名衝突（不覆寫）：{stem}')
        counter += 1

@dataclass(frozen=True)
class TakeoutItem:
    path: Path
    logical_path: str
    sidecar: Path|None
    captured: str|None
    gps: tuple[float,float]|None
    warning: str = ''

class SidecarIndex:
    # Preserve the original exact-first and ambiguity rules across
    # split archives in the same logical album.
    def __init__(self,candidates):
        self.names=defaultdict(list)
        self.prefixes=defaultdict(list)
        for name,path in candidates:
            key=name.casefold()
            self.names[key].append(path)
            stem=key.removesuffix('.json').removesuffix('.supplemental-metadata')
            if len(stem)>=20:self.prefixes[stem].append(path)
        self.lengths=sorted({len(stem) for stem in self.prefixes})
    def matches(self,name):
        name=name.casefold()
        exact=self.names.get(name+'.json',[])+self.names.get(name+'.supplemental-metadata.json',[])
        if exact:return exact
        result=[]
        for n in self.lengths:
            if n>len(name):break
            result.extend(self.prefixes.get(name[:n],()))
        return result

class TakeoutWorkspace:
    """Explicit lifetime: use with ...; archive originals never modified."""
    def __init__(self, archives, *, timezone=dt.timezone.utc):
        self.archives = tuple(reject_links(a) for a in archives)
        self.timezone = timezone
        self._tmp = None
        self.items = []
    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='pm_takeout_')
        try:
            self.items = self._extract(Path(self._tmp.name))
            return self
        except BaseException:
            self._tmp.cleanup(); self._tmp=None; raise
    def __exit__(self,*args):
        if self._tmp: self._tmp.cleanup(); self._tmp=None
    def _extract(self, root):
        # Validate all archives and sum expanded sizes before extracting anything.
        total=0
        def members(z):
            seen=set()
            for info in z.infolist():
                rel=safe_relative(info.filename.rstrip('/'))
                if stat.S_ISLNK(info.external_attr >> 16): raise SafetyError('ZIP symlink blocked')
                if info.is_dir(): continue
                if rel.suffix.lower() not in MEDIA|{'.json'}: continue
                key=rel.as_posix().casefold()
                if key in seen: raise SafetyError(f'Duplicate ZIP member: {rel}')
                seen.add(key)
                yield info,rel
        identities=[]
        for archive in self.archives:
            st=archive.stat()
            identities.append((st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns))
            with zipfile.ZipFile(archive) as z:
                for info,rel in members(z):
                    total+=info.file_size
        if total>shutil.disk_usage(root).free: raise SafetyError('Insufficient extraction space')
        media=[]; sidecars=defaultdict(list)
        remaining=total
        for i,archive in enumerate(self.archives):
            st=reject_links(archive).stat()
            if (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)!=identities[i]:
                raise SafetyError('ZIP changed after preflight')
            if remaining>shutil.disk_usage(root).free:
                raise SafetyError('Insufficient extraction space')
            with zipfile.ZipFile(archive) as z:
                for info,rel in members(z):
                    if info.file_size>remaining or info.file_size>shutil.disk_usage(root).free:
                        raise SafetyError('Insufficient extraction space or ZIP changed')
                    remaining-=info.file_size
                    dest=root/str(i)/rel
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(info) as src,dest.open('xb') as out: shutil.copyfileobj(src,out)
                    if dest.stat().st_size!=info.file_size: raise SafetyError('ZIP size mismatch')
                    logical=rel.as_posix()
                    if rel.suffix.lower()=='.json': sidecars[rel.parent.as_posix().casefold()].append((rel.name,dest))
                    else: media.append((logical,dest))
        result=[]
        indexes={album:SidecarIndex(rows) for album,rows in sidecars.items()}
        for logical,p in media:
            rel=PurePosixPath(logical)
            index=indexes.get(rel.parent.as_posix().casefold())
            matches=index.matches(rel.name) if index is not None else []
            side=matches[0] if len(matches)==1 else None
            captured=None; gps=None; warning='Ambiguous JSON' if len(matches)>1 else ''
            if side:
                data={}
                try:
                    data=json.loads(side.read_text(encoding='utf-8'))
                    timestamp=int(data['photoTakenTime']['timestamp'])
                    captured=dt.datetime.fromtimestamp(timestamp,self.timezone).strftime('%Y:%m:%d %H:%M:%S')
                except (ValueError,TypeError,KeyError,OverflowError,OSError,AttributeError):
                    warning='Invalid or missing photoTakenTime'
                try:
                    g=data.get('geoDataExif') or data.get('geoData') or {}; lat=float(g['latitude']); lon=float(g['longitude'])
                    if -90<=lat<=90 and -180<=lon<=180 and (lat or lon): gps=(lat,lon)
                except (ValueError,TypeError,KeyError,AttributeError,UnboundLocalError): pass
            result.append(TakeoutItem(p,logical,side,captured,gps,warning))
        return result
