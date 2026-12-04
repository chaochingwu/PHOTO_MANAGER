from pathlib import Path
import re
for name in ('main.py','gui_qa.py'):
    p=Path('candidate/v23')/name
    s=p.read_text(encoding='utf-8')
    s,n=re.subn(r'\.inFont\(\s*c\s*\)', '.inFontUcs4(ord(c))',s)
    assert n>0, name
    assert not re.search(r'\.inFont\(\s*c\s*\)',s),name
    p.write_text(s,encoding='utf-8')
    print(name,n)
