"""Complete naming profile storage. Never stores source deletion or absolute paths."""
from pathlib import Path
import datetime as dt
import json, re
from naming import chain_namer, custom_namer, preview_name, validate_rules, write_naming_json
from batch_rename_rules import render_stem
from takeout import safe_relative

LAYOUTS=(None,'','{YYYY}/{DATE}','{YYYY}/{MM}',None,'{YYYY}','{DATE}','{TYPE}/{YYYY}/{DATE}')
DEFAULT={'prefix':'','suffix':'','old':'','replacement':'','regex':False,'sequence':False,'dated':True,'layout':0,'custom':'{YYYY}/{DATE}','date_override':'','location':'','category':'','rules':[],'template':'','start':1,'digits':3,'screenshot_folder_enabled':False,'screenshot_folder':'SCREENSHOTS','screenshot_name_mode':0}

def validate_profile(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULT):raise ValueError('不支援的範本欄位')
    p={**DEFAULT,**value}
    for k in ('prefix','suffix','old','replacement','custom','date_override','location','category','template','screenshot_folder'):
        if not isinstance(p[k],str) or len(p[k])>500:raise ValueError('範本文字不合法：'+k)
    for k in ('regex','sequence','dated','screenshot_folder_enabled'):
        if type(p[k]) is not bool:raise ValueError('範本選項不合法：'+k)
    if type(p['layout']) is not int or not 0<=p['layout']<len(LAYOUTS):raise ValueError('未知資料夾層級')
    if type(p['screenshot_name_mode']) is not int or not 0<=p['screenshot_name_mode']<=3:raise ValueError('未知截圖命名格式')
    folder=safe_relative(p['screenshot_folder'])
    if len(folder.parts)!=1 or folder.name.casefold()=='.photo_manager_recovery':raise ValueError('截圖資料夾須為單一合法資料夾名稱')
    if p['date_override']:
        d=dt.date.fromisoformat(p['date_override'])
        if d.isoformat()!=p['date_override']:raise ValueError('日期請使用 YYYY-MM-DD')
    if type(p['start']) is not int or not 0<=p['start']<=999999999 or type(p['digits']) is not int or not 1<=p['digits']<=9:raise ValueError('流水號設定不合法')
    if p['template'] and not p['template'].strip():raise ValueError('命名模板不可空白')
    p['rules']=validate_rules(p['rules'])
    # Test both known and unknown dates, without filesystem writes.
    n=_build(p)
    try:
        for date in ('2024:02:29 12:00:00',None):
            if date is None and '%D' in p['template'] and not p['date_override']:continue # Unknown actual capture date must stop at planning.
            n(Path('IMG_001.JPG'),0,date)
    except re.error as e:raise ValueError(str(e)) from e
    return p

def _build(p, *, allow_unknown_capture=False):
    folder=p['custom'] if p['layout']==4 else LAYOUTS[p['layout']]
    options=dict(dated=p['dated'],folder_template=folder,date_override=p['date_override'].replace('-',':') or None,location=p['location'],category=p['category'])
    if not p['template']:
        return chain_namer(p['rules'],prefix=p['prefix'],suffix=p['suffix'],old=p['old'],replacement=p['replacement'],regex=p['regex'],sequence=p['sequence'],**options)
    # Template uses the original stem, not the default dated name. Folder rules remain independent.
    folder_namer=custom_namer(**options)
    rules=[]
    if p['old']:rules.append({'kind':'regex','pattern':p['old'],'value':p['replacement']} if p['regex'] else {'kind':'replace','old':p['old'],'value':p['replacement']})
    if p['prefix']:rules.append({'kind':'prefix','value':p['prefix']})
    if p['suffix']:rules.append({'kind':'suffix','value':p['suffix']})
    if p['sequence']:rules.append({'kind':'number','width':3})
    rules.extend(p['rules'])
    def name(path,index,date):
        path=Path(path);effective=p['date_override'] or (date or '')[:10].replace(':','-')
        stem=render_stem(path,p['template'],p['start']+index,p['digits'],effective or None,capture_source=allow_unknown_capture and not p['date_override'])
        if not stem or '/' in stem or '\\' in stem:raise ValueError('命名模板只能產生檔名，不可包含資料夾')
        filename=preview_name(safe_relative(stem+path.suffix),rules,index+1)
        return str(Path(folder_namer(path,index,date)).parent/filename)
    return name

def profile_namer(p):return _build(validate_profile(p))

def archive_namer(p, paths, overrides=None):
    from screenshot_archive import ArchiveNamer
    p=validate_profile(p)
    return ArchiveNamer(_build(p,allow_unknown_capture=True),p,paths,overrides)

class NamingProfiles:
    def __init__(self,path):self.path=Path(path)
    def load(self):
        if not self.path.exists():return {}
        data=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or data.get('version')!=1 or not isinstance(data.get('profiles'),dict):raise ValueError('不支援的完整範本格式')
        return {k:validate_profile(v) for k,v in data['profiles'].items()}
    def _write(self,profiles):
        write_naming_json(self.path,{'version':1,'profiles':profiles})
    def save(self,name,profile,*,replace=False):
        if not isinstance(name,str) or not name.strip() or len(name)>80:raise ValueError('範本名稱不合法')
        p=validate_profile(profile);data=self.load();name=name.strip()
        if name in data and not replace:raise ValueError('已有同名範本')
        data[name]=p;self._write(data)
    def delete(self,name):
        data=self.load()
        if name not in data:raise KeyError(name)
        del data[name];self._write(data)
