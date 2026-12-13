"""Complete naming profile storage. Never stores source deletion or absolute paths."""
from pathlib import Path
import datetime as dt
import json, re
from naming import chain_namer, validate_rules, write_naming_json

LAYOUTS=(None,'','{YYYY}/{DATE}','{YYYY}/{MM}',None,'{YYYY}','{DATE}','{TYPE}/{YYYY}/{DATE}')
DEFAULT={'prefix':'','suffix':'','old':'','replacement':'','regex':False,'sequence':False,'dated':True,'layout':0,'custom':'{YYYY}/{DATE}','date_override':'','location':'','category':'','rules':[]}

def validate_profile(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULT):raise ValueError('不支援的範本欄位')
    p={**DEFAULT,**value}
    for k in ('prefix','suffix','old','replacement','custom','date_override','location','category'):
        if not isinstance(p[k],str) or len(p[k])>500:raise ValueError('範本文字不合法：'+k)
    for k in ('regex','sequence','dated'):
        if type(p[k]) is not bool:raise ValueError('範本選項不合法：'+k)
    if type(p['layout']) is not int or not 0<=p['layout']<len(LAYOUTS):raise ValueError('未知資料夾層級')
    if p['date_override']:
        d=dt.date.fromisoformat(p['date_override'])
        if d.isoformat()!=p['date_override']:raise ValueError('日期請使用 YYYY-MM-DD')
    p['rules']=validate_rules(p['rules'])
    # Test both known and unknown dates, without filesystem writes.
    n=_build(p)
    try:
        for date in ('2024:02:29 12:00:00',None):n(Path('IMG_001.JPG'),0,date)
    except re.error as e:raise ValueError(str(e)) from e
    return p

def _build(p):
    folder=p['custom'] if p['layout']==4 else LAYOUTS[p['layout']]
    return chain_namer(p['rules'],prefix=p['prefix'],suffix=p['suffix'],old=p['old'],replacement=p['replacement'],regex=p['regex'],sequence=p['sequence'],dated=p['dated'],folder_template=folder,date_override=p['date_override'].replace('-',':') or None,location=p['location'],category=p['category'])

def profile_namer(p):return _build(validate_profile(p))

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
