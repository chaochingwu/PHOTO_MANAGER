"""Explicitly configured local editors. Launch only an independently verified copy."""
from pathlib import Path
import json
import os
import subprocess
import tempfile

FORMATS={'.jpg','.jpeg','.png','.bmp','.webp','.tiff','.tif','.heic','.heif','.gif'}


def executable(path):
    p=Path(path)
    if not p.is_absolute() or p.suffix.lower()!='.exe' or not p.is_file():
        raise ValueError('請選擇已安裝的本機 EXE 程式。')
    # Reject UNC paths; do not implicitly run remote software.
    if str(p).startswith(('\\\\','//')):
        raise ValueError('不支援網路路徑的外部程式。')
    return p


class EditorRegistry:
    def __init__(self,path):self.path=Path(path)
    def read(self):
        if not self.path.exists():return {}
        data=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or any(not isinstance(k,str) or not k.strip() or not isinstance(v,str) for k,v in data.items()):
            raise ValueError('外部程式設定格式無效。')
        return data
    def write(self,data):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,temp=tempfile.mkstemp(prefix='.editors-',suffix='.json',dir=self.path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            os.replace(temp,self.path)
        finally:
            if os.path.exists(temp):os.unlink(temp)
    def add(self,name,path):
        name=name.strip();p=executable(path);data=self.read()
        if not name or any(name.casefold()==k.casefold() for k in data):raise ValueError('程式名稱不可空白或重複。')
        data[name]=str(p);self.write(data)
    def remove(self,name):
        data=self.read()
        if name not in data:raise ValueError('找不到指定的程式設定。')
        del data[name];self.write(data)


def copy_for_editor(engine,program,source,dest):
    executable(program);source,dest=Path(source),Path(dest)
    if source.suffix.lower() not in FORMATS or source.suffix.lower()!=dest.suffix.lower():
        raise ValueError('僅支援影像，副本必須保留原副檔名。')
    # The common safety engine verifies content and blocks same-file/overwrite.
    result=engine.safe_copy_or_overwrite(source,dest,allow_overwrite=False)
    if result.get('status')!='SUCCESS':raise RuntimeError('未能安全建立編輯副本。')
    return Path(result['dest_path'])


def launch_copy(program,path):
    p=executable(program);path=Path(path)
    if not path.is_file():raise FileNotFoundError('編輯副本不存在。')
    # No shell expansion and no arbitrary argument template.
    return subprocess.Popen([str(p),str(path.absolute())],cwd=str(p.parent),shell=False)
