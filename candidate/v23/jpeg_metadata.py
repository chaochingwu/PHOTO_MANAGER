"""Lossless JPEG EXIF edit. Original TIFF data stays at its original offsets.
Only EXIF APP1 is replaced; all other JPEG bytes are kept verbatim.
No in-place rewrite: publish a verified new copy with no-clobber engine.
"""
from __future__ import annotations
import datetime as dt
import hashlib, math, struct, tempfile, shutil
from pathlib import Path
from PIL import Image
from safe_file_engine import SafetyError, compute_sha256
from takeout import reject_links

EXIF=b'Exif\0\0'

def exif_span(data):
    if data[:2]!=b'\xff\xd8': raise SafetyError('Not a JPEG')
    pos=2; found=None
    while pos<len(data):
        start=pos
        if data[pos]!=255: raise SafetyError('Invalid JPEG marker')
        while pos<len(data) and data[pos]==255: pos+=1
        if pos>=len(data): raise SafetyError('Truncated JPEG')
        marker=data[pos]; pos+=1
        if marker==0xDA:
            if pos+2>len(data) or int.from_bytes(data[pos:pos+2],'big')<2 or pos+int.from_bytes(data[pos:pos+2],'big')>len(data): raise SafetyError('Invalid SOS')
            return found
        if marker in (0,0xD8,0xD9) or 0xD0<=marker<=0xD7: raise SafetyError('Unexpected JPEG marker')
        if marker==1: continue
        if pos+2>len(data): raise SafetyError('Truncated JPEG segment')
        length=int.from_bytes(data[pos:pos+2],'big'); end=pos+length
        if length<2 or end>len(data): raise SafetyError('Invalid JPEG segment length')
        if marker==0xE2 and data[pos+2:end].startswith(b'MPF\0'):raise SafetyError('Multi-picture JPEG/MPO not supported for metadata editing')
        if marker==0xE1 and data[pos+2:end].startswith(EXIF):
            if found is not None: raise SafetyError('Multiple EXIF APP1 segments; edit refused')
            found=(start,end,data[pos+8:end])
        pos=end
    raise SafetyError('No JPEG scan')

def without_exif(data):
    span=exif_span(data)
    return data[:span[0]]+data[span[1]:] if span else data

class TiffAppend:
    def __init__(self, payload):
        self.b=bytearray(payload or b'II*\0\x08\0\0\0\0\0\0\0\0\0')
        self.endian={b'II':'<',b'MM':'>'}.get(bytes(self.b[:2]))
        if self.endian is None or len(self.b)<8 or self.get('H',2)!=42: raise SafetyError('Unsupported EXIF TIFF header')
        self.original_len=len(self.b)
    def pack(self,fmt,*args): return struct.pack(self.endian+fmt,*args)
    def get(self,fmt,offset):
        n=struct.calcsize(self.endian+fmt)
        if offset<0 or offset+n>len(self.b): raise SafetyError('Invalid EXIF offset')
        return struct.unpack_from(self.endian+fmt,self.b,offset)[0]
    def read_ifd(self,offset):
        if not offset: return {},0
        if offset<8 or offset+2>self.original_len: raise SafetyError('Invalid IFD offset')
        n=self.get('H',offset); end=offset+2+n*12
        if end+4>self.original_len: raise SafetyError('Truncated IFD')
        entries={}
        for p in range(offset+2,end,12):
            tag=self.get('H',p)
            if tag in entries: raise SafetyError('Duplicate EXIF tag')
            entries[tag]=bytes(self.b[p:p+12])
        next_ifd=self.get('I',end)
        if next_ifd and not 8<=next_ifd<self.original_len: raise SafetyError('Invalid next IFD')
        return entries,next_ifd
    def ptr(self,entries,tag):
        entry=entries.get(tag)
        if entry is None:return 0
        _,kind,count,offset=struct.unpack(self.endian+'HHII',entry)
        if kind not in (4,13) or count!=1 or not offset: raise SafetyError('Invalid EXIF IFD pointer')
        return offset
    def append(self,raw):
        if len(self.b)%2:self.b.append(0)
        offset=len(self.b);self.b.extend(raw)
        if len(self.b)+len(EXIF)>65533: raise SafetyError('EXIF APP1 exceeds JPEG limit')
        return offset
    def entry(self,tag,kind,count,raw):
        field=raw.ljust(4,b'\0') if len(raw)<=4 else self.pack('I',self.append(raw))
        return self.pack('HHI',tag,kind,count)+field
    def ifd(self,entries,next_ifd=0):
        return self.append(self.pack('H',len(entries))+b''.join(entries[t] for t in sorted(entries))+self.pack('I',next_ifd))
    def dms(self,value):
        total=round(abs(value)*3600*1000000);d,rem=divmod(total,3600*1000000);m,s=divmod(rem,60*1000000)
        return self.pack('IIIIII',d,1,m,1,s,1000000)
    def edit(self,captured,gps):
        root,nxt=self.read_ifd(self.get('I',4))
        if captured is not None:
            sub,subnext=self.read_ifd(self.ptr(root,0x8769))
            raw=captured.encode('ascii')+b'\0'; sub[0x9003]=self.entry(0x9003,2,len(raw),raw)
            root[0x8769]=self.entry(0x8769,4,1,self.pack('I',self.ifd(sub,subnext)))
        if gps is not None:
            lat,lon=gps; sub,subnext=self.read_ifd(self.ptr(root,0x8825))
            sub.setdefault(0,self.entry(0,1,4,b'\x02\x03\0\0'))
            for tag,ref,val in ((1,'N' if lat>=0 else 'S',lat),(3,'E' if lon>=0 else 'W',lon)):
                sub[tag]=self.entry(tag,2,2,ref.encode()+b'\0');sub[tag+1]=self.entry(tag+1,5,3,self.dms(val))
            root[0x8825]=self.entry(0x8825,4,1,self.pack('I',self.ifd(sub,subnext)))
        offset=self.ifd(root,nxt);self.b[4:8]=self.pack('I',offset)
        return bytes(self.b)

def normalized_date(value):
    if value is None:return None
    try:return dt.datetime.strptime(value,'%Y:%m:%d %H:%M:%S').strftime('%Y:%m:%d %H:%M:%S')
    except (TypeError,ValueError) as e:raise SafetyError('Invalid capture date') from e

def validate_gps(gps):
    if gps is None:return None
    lat,lon=map(float,gps)
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:raise SafetyError('Invalid GPS')
    return lat,lon

def read_values(path):
    with Image.open(path) as im:
        if im.format!='JPEG':raise SafetyError('Only JPEG supported')
        ex=im.getexif();sub=ex.get_ifd(0x8769);g=ex.get_ifd(0x8825)
        date=sub.get(0x9003) or ex.get(0x9003)
        gps=None
        try:
            if g[1] not in ('N','S') or g[3] not in ('E','W'):raise ValueError('bad GPS refs')
            gps=tuple(sum(float(x)/60**i for i,x in enumerate(g[tag]))*(-1 if g[ref] in ('S','W') else 1) for tag,ref in ((2,1),(4,3)))
            gps=validate_gps(gps)
        except (KeyError,ValueError,TypeError,ZeroDivisionError,SafetyError):pass
        return date,gps

def edit_bytes(data,*,captured=None,gps=None):
    captured=normalized_date(captured);gps=validate_gps(gps)
    if captured is None and gps is None:return data
    span=exif_span(data); payload=TiffAppend(span[2] if span else None).edit(captured,gps)
    raw=EXIF+payload; seg=b'\xff\xe1'+struct.pack('>H',len(raw)+2)+raw
    # New APP1 after existing APP0/JFIF (if any), before subsequent segments.
    if span:return data[:span[0]]+seg+data[span[1]:]
    pos=2
    if data[2:4]==b'\xff\xe0':pos=4+int.from_bytes(data[4:6],'big')
    return data[:pos]+seg+data[pos:]

def publish_edit(source,dest,engine,*,captured=None,gps=None,expected_sha=None,missing_only=False):
    """Edit a new JPEG copy. Verify independent decoder and exact non-EXIF bytes."""
    source=reject_links(source);dest=reject_links(dest)
    if source.suffix.lower() not in ('.jpg','.jpeg') or dest.suffix.lower() not in ('.jpg','.jpeg'):raise SafetyError('Only JPEG metadata writing supported')
    if dest.exists() or dest.is_symlink():raise SafetyError('Destination exists; original retained')
    captured=normalized_date(captured);gps=validate_gps(gps)
    if source.stat().st_size>256*1024*1024:raise SafetyError('JPEG exceeds metadata edit size limit (256 MiB)')
    data=source.read_bytes();original_hash=hashlib.sha256(data).hexdigest()
    if expected_sha and original_hash!=expected_sha:raise SafetyError('Source changed after preview')
    if missing_only:
        old_date,old_gps=read_values(source)
        if old_date:
            try:normalized_date(old_date);captured=None
            except SafetyError:pass
        if old_gps is not None:gps=None
    edited=edit_bytes(data,captured=captured,gps=gps)
    if without_exif(edited)!=without_exif(data):raise SafetyError('JPEG non-EXIF bytes changed')
    ancestor=dest.parent
    while not ancestor.exists():ancestor=ancestor.parent
    if shutil.disk_usage(ancestor).free<len(edited)*2:raise SafetyError('Insufficient metadata staging space')
    with tempfile.TemporaryDirectory(prefix='pm_meta_') as tmp:
        staged=Path(tmp)/'edited.jpg';staged.write_bytes(edited)
        date,coords=read_values(staged)
        with Image.open(staged) as im:im.verify()
        if captured and date!=captured:raise SafetyError('Capture date verification failed')
        if gps is not None and (coords is None or any(abs(a-b)>1e-7 for a,b in zip(coords,gps))):raise SafetyError('GPS verification failed')
        if compute_sha256(source)!=original_hash:raise SafetyError('Source changed during metadata edit')
        op=engine.safe_copy_or_overwrite(staged,dest,expected_source_sha256=hashlib.sha256(edited).hexdigest())
        return dict(op,original_sha256=original_hash,metadata_changed=edited!=data,captured_written=captured,gps_written=gps)
