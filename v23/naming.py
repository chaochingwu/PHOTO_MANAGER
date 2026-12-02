"""Pure naming preview engine; never mutates files."""
from pathlib import Path
import re
def preview_name(path, rules, index=1):
    p=Path(path)
    name=p.stem
    for rule in rules:
        op=rule['op']
        if op=='replace':name=name.replace(rule['old'],rule['new'])
        elif op=='prefix':name=rule['value']+name
        elif op=='suffix':name+=rule['value']
        elif op=='regex':name=re.sub(rule['pattern'],rule['replacement'],name)
        elif op=='number':name+=str(index).zfill(int(rule.get('width',3)))
        else:raise ValueError(f'Unsupported rule: {op}')
    result=name+p.suffix
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]',result) or result.endswith((' ','.')):
        raise ValueError('Invalid Windows filename')
    if result.split('.')[0].rstrip(' ').upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        raise ValueError('Reserved Windows filename')
    return result
