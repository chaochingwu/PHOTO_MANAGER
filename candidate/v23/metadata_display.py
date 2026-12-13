"""Presentation only; never writes source metadata."""
from __future__ import annotations
import json

def pages(meta, record=None, count=1):
    record=record or {}; m=meta or {}
    def text(v):return '未提供' if v is None or v=='' or v=='Unknown_Date' else str(v)
    def field(label,key):return f'{label}：{text(m.get(key))}'
    w,h=m.get('width'),m.get('height'); size=m.get('file_size_bytes')
    summary='\n'.join([field('檔名','file_name'),f'選取：{count} 個',field('格式','format_name'),f'檔案大小：{size:,} bytes（{size/1048576:.2f} MiB）' if isinstance(size,int) else '檔案大小：未提供',f'解析度：{w} × {h} px' if w and h else '解析度：未提供',field('拍攝日期','capture_date'),f'愛心：{"是" if record.get("favorite") else "否"}',f'評等：{record.get("rating",0)} / 5',f'TAG：{", ".join(record.get("tags",[])) or "無"}',field('路徑','file_path')])
    exif='\n'.join(field(label,key) for label,key in [('拍攝日期','capture_date'),('相機品牌','camera_make'),('相機型號','camera_model'),('鏡頭','lens_model'),('ISO','iso'),('光圈','aperture'),('快門','shutter_speed'),('焦距','focal_length'),('方向','orientation')]);exif+=f'\n解析度：{w} × {h} px' if w and h else '\n解析度：未提供'
    gps=m.get('gps') or {}; lat,lon=gps.get('latitude'),gps.get('longitude'); loc=f'緯度：{lat:.6f}\n經度：{lon:.6f}\n緯度方向：{text(gps.get("latitude_ref"))}\n經度方向：{text(gps.get("longitude_ref"))}' if isinstance(lat,(int,float)) and isinstance(lon,(int,float)) else '此檔案未提供可讀取的 GPS 座標。'
    return (summary,exif,loc,json.dumps(m,ensure_ascii=False,indent=2,default=str))
