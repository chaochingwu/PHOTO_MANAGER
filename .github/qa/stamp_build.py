"""Stamp CI provenance into Python source before tests and PyInstaller.
Only validated GitHub run metadata is accepted. Never modify user photos.
"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import os
import re


def stamp(root, env):
    commit = env['GITHUB_SHA']
    run = env['GITHUB_RUN_NUMBER']
    attempt = env['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not all(re.fullmatch(r'[1-9][0-9]*', value) for value in (run, attempt)):
        raise ValueError('Invalid build metadata')
    build = f'B{run}.{attempt}'
    date = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S +08:00')
    values = dict(PRODUCT_NAME='PRISMORA', VERSION='2.3 Beta 11 RC2 CANDIDATE', BUILD=build, BUILD_DATE=date, BUILD_COMMIT=commit)
    (root/'candidate/v23/build_info.py').write_text(''.join(f'{key} = {value!r}\n' for key,value in values.items()), encoding='utf-8')
    prefix = f'PRISMORA_V2.3_BETA11_RC2_{build}_{commit[:8]}'
    with open(env['GITHUB_ENV'],'a',encoding='utf-8') as out:
        out.write(f'RELEASE_ZIP={prefix}_Windows.zip\nRELEASE_ARTIFACT={prefix}_RELEASE\nGUI_ARTIFACT={prefix}_GUI\n')
    print(f'{build} {commit} {date}')


if __name__ == '__main__':
    stamp(Path(__file__).resolve().parents[2], os.environ)
