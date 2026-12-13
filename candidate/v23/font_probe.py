from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase,QFont,QRawFont,QFontMetrics,QTextLayout,QImage,QPainter,QColor
import sys
app=QApplication([])
p=Path(__file__).parent/'assets'/'NotoSansTC-Regular.ttf'
s='檔案編輯檢視匯入批次分類同步工具說明關閉照片資料夾'
i=QFontDatabase.addApplicationFont(str(p))
assert i>=0
f=QFont(QFontDatabase.applicationFontFamilies(i)[0],16)
f.setStyleName('Regular')
raw=QRawFont(str(p),22)
selected=QRawFont.fromFont(f)
print('file',raw.glyphIndexesForString(s),'selected',selected.glyphIndexesForString(s),flush=True)
print('metrics',[(hex(ord(c)),QFontMetrics(f).inFont(c),QFontMetrics(f).inFontUcs4(ord(c))) for c in s],flush=True)
layout=QTextLayout(s,f)
layout.beginLayout()
line=layout.createLine()
line.setLineWidth(1500)
layout.endLayout()
runs=layout.glyphRuns()
print('shaped',[(r.rawFont().familyName(),r.glyphIndexes()) for r in runs],flush=True)
out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
im=QImage(1500,100,QImage.Format.Format_RGB32);im.fill(QColor('white'))
painter=QPainter(im);painter.setFont(f);painter.setPen(QColor('black'));painter.drawText(10,50,s);painter.end()
assert im.save(str(out/'font_probe.png'))
assert all(raw.glyphIndexesForString(s)), 'file missing glyph'
assert runs and all(all(r.glyphIndexes()) for r in runs), 'shaping missing glyph'
