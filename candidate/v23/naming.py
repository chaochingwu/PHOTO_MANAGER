"""Read-only, chained naming rules for the V2.3 copy preview."""
from pathlib import Path
import re, json, os, tempfile
from takeout import safe_relative

def preview_name(path, rules, index=1):
    p=Path(path); stem=p.stem
    for rule in rules:
        kind=rule['kind']; value=str(rule.get('value',''))
        if kind=='prefix': stem=value+stem
        elif kind=='suffix': stem+=value
        elif kind=='replace': stem=stem.replace(str(rule.get('old','')),value) if rule.get('old') else stem
        elif kind=='regex': stem=re.sub(str(rule['pattern']),value,stem)
        elif kind=='number':
            n=int(rule.get('start',1))+(index-1)*int(rule.get('step',1)); stem+=f'_{n:0{int(rule.get("width",3))}d}'
        elif kind=='insert':
            pos=max(0,min(len(stem),int(rule.get('position',0)))); stem=stem[:pos]+value+stem[pos:]
        elif kind=='delete':
            pos=max(0,int(rule.get('position',0))); count=max(0,int(rule.get('count',0))); stem=stem[:pos]+stem[pos+count:]
        elif kind=='move':
            pos=max(0,int(rule.get('position',0))); count=max(0,int(rule.get('count',0))); part=stem[pos:pos+count]; stem=stem[:pos]+stem[pos+count:]; target=max(0,min(len(stem),int(rule.get('target',0)))); stem=stem[:target]+part+stem[target:]
        elif kind=='upper': stem=stem.upper()
        elif kind=='lower': stem=stem.lower()
        else: raise ValueError('Unsupported rule: '+kind)
    if not stem or '/' in stem or '\\' in stem: raise ValueError('Invalid filename')
    return str(safe_relative(stem+p.suffix))

def custom_namer(prefix='', suffix='', old='', replacement='', regex=False, sequence=False, dated=True, folder_template=None, date_override=None, location="", category=""):
    from import_export import default_naming_rule
    labels={}
    for key,value in (('LOCATION',location),('CATEGORY',category)):
        value=value.strip()
        if value:
            part=safe_relative(value)
            if len(part.parts)!=1 or part.name.casefold()=='.photo_manager_recovery':raise ValueError('地點或分類必須是單一合法資料夾名稱')
        labels[key]=value or ('Unknown_Location' if key=='LOCATION' else 'Uncategorized')
    rules=[]
    if old: rules.append({'kind':'regex','pattern':old,'value':replacement} if regex else {'kind':'replace','old':old,'value':replacement})
    if prefix: rules.append({'kind':'prefix','value':prefix})
    if suffix: rules.append({'kind':'suffix','value':suffix})
    if sequence: rules.append({'kind':'number','width':3})
    def name(path,index,date):
        date=date_override or date
        base=Path(default_naming_rule(path,index,date)) if dated else Path(path.name)
        if folder_template is not None:
            import datetime
            try:
                d=datetime.datetime.strptime((date or '')[:10].replace('-',':'),'%Y:%m:%d'); fields={'YYYY':d.strftime('%Y'),'MM':d.strftime('%m'),'DD':d.strftime('%d'),'DATE':d.strftime('%Y-%m-%d'),'YM':d.strftime('%Y-%m')}
            except ValueError: fields={k:'Unknown_Date' for k in ('YYYY','MM','DD','DATE','YM')}
            fields.update(TYPE='VIDEOS' if Path(path).suffix.lower() in ('.mov','.mp4','.m4v','.avi','.mkv','.3gp') else 'PHOTOS', EXT=Path(path).suffix.lstrip('.').lower() or 'unknown')
            fields.update(labels)
            from string import Formatter
            if any(field not in fields or spec or conv for _,field,spec,conv in Formatter().parse(folder_template) if field is not None): raise ValueError('不支援的資料夾欄位')
            folder=folder_template.format(**fields)
            rel=safe_relative(folder) if folder else Path('.')
            if any(part.casefold()=='.photo_manager_recovery' for part in rel.parts):raise ValueError('禁止使用復原區名稱')
            base=rel/base.name
        return str(base.parent/preview_name(base,rules,index+1)) if base.parent!=Path('.') else preview_name(base,rules,index+1)
    return name

# Ordered editable rules, persisted as data rather than executable code.
RULE_KINDS=('prefix','suffix','replace','regex','number','insert','delete','upper','lower','move')
def validate_rules(rules):
    if not isinstance(rules,list) or len(rules)>100:raise ValueError('規則須為清單，最多100項')
    result=[]
    for r in rules:
        if not isinstance(r,dict) or r.get('kind') not in RULE_KINDS:raise ValueError('未知命名規則')
        kind=r['kind']; clean={'kind':kind}
        for k in ('value','old','pattern'):
            if k in r:
                if not isinstance(r[k],str) or len(r[k])>500:raise ValueError('規則文字不合法')
                clean[k]=r[k]
        for k in ('width','position','count','target','start','step'):
            if k in r:
                n=int(r[k]);limit=12 if k=='width' else 1000000
                if not 0<=n<=limit or (k in ('width','step') and n<1):raise ValueError('規則數值超出範圍')
                clean[k]=n
        if kind=='regex':
            if not clean.get('pattern'):raise ValueError('正規式不可空白')
            try:re.compile(clean['pattern'])
            except re.error as e:raise ValueError(str(e)) from e
        result.append(clean)
    return result

def chain_namer(rules,**options):
    rules=validate_rules(rules);base=custom_namer(**options)
    def name(path,index,date):
        p=Path(base(path,index,date));return str(p.parent/preview_name(p,rules,index+1))
    return name

def write_naming_json(path, data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.naming_',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

class NamingPresets:
    def __init__(self,path):self.path=Path(path)
    def load(self):
        if not self.path.exists():return {}
        data=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data,dict):raise ValueError('範本資料格式錯誤')
        return {str(k):validate_rules(v) for k,v in data.items()}
    def save(self,name,rules):
        if not name.strip() or len(name)>80:raise ValueError('範本名稱不合法')
        data=self.load();data[name]=validate_rules(rules);write_naming_json(self.path,data)
