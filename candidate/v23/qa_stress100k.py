from qa_metrics import track
track()
import json, os, tempfile, time, tracemalloc
from pathlib import Path
from PIL import Image
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from library_scan import scan_files
from details_view import create_details, select_rows
app = QApplication.instance() or QApplication([])
count = 100000
with tempfile.TemporaryDirectory(prefix="prismora_100k_") as tmp:
    root = Path(tmp)
    seed = root / "seed.jpg"
    Image.new("RGB", (32, 32), (30, 60, 90)).save(seed)
    data = seed.read_bytes()
    seed.unlink()
    expected = set()
    for folder in range(100):
        sub = root / f"album_{folder:03d}"
        sub.mkdir()
        for index in range(1000):
            p = sub / f"photo_{index:04d}.jpg"
            p.write_bytes(data)
            expected.add(p)
    tracemalloc.start()
    start = time.perf_counter()
    stats = {}
    paths = scan_files(root, True, stat_cache=stats)
    scan_s = time.perf_counter() - start
    assert len(paths) == count and set(paths) == expected
    assert set(stats) == {str(p) for p in expected}, (len(stats), len(expected))
    assert all(size == len(data) for size, _ in stats.values())
    table, model, proxy = create_details(None)
    start = time.perf_counter()
    model.reset_rows([str(p) for p in paths], stats, clear_metadata=True)
    proxy.sort(0, Qt.SortOrder.AscendingOrder)
    app.processEvents()
    detail_s = time.perf_counter() - start
    assert proxy.rowCount() == count
    order = [proxy.mapToSource(proxy.index(i,0)).row() for i in (0,1,99,100,count//2,count-2,count-1)]
    keys = [(model.name_keys[i],model.path_keys[i]) for i in order]
    assert keys == sorted(keys), 'name sorting order incorrect'
    assert model.raw(0, 2) == len(data), 'details cache lookup failed'
    assert model.raw(count-1, 2) == len(data), 'last row cache lookup failed'
    select_rows(table, [0, 1, 2, count-1])
    assert len(table.selectionModel().selectedRows()) == 4
    select_rows(table, [])
    assert not table.selectionModel().hasSelection()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert not model.metadata
    report = dict(count=count, scan_seconds=scan_s, detail_sort_seconds=detail_s,
                  python_peak_mib=peak/1048576, fixture="100000 tiny generated JPEGs",
                  limits="not full gallery, native RSS, physical USB, or real photo sizes")
    print(json.dumps(report), flush=True)
    out = Path(os.environ["GITHUB_WORKSPACE"]) / "gui-qa" / "stress100k.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    table.close()
    # Paired measurement on the same host, with tracing disabled.
    import types, gc, statistics
    from details_view import DetailModel, DetailSort
    import runpy
    original=types.SimpleNamespace(**runpy.run_path(str(Path(__file__).resolve().parents[1]/'qa'/'reference_details.py')))
    strings=[str(p) for p in paths]
    def sort_trial(model_type, proxy_type):
        m=model_type()
        q=proxy_type()
        q.setSourceModel(m)
        q.setDynamicSortFilter(False)
        start=time.perf_counter()
        m.reset_rows(strings,stats,clear_metadata=True)
        q.sort(0,Qt.SortOrder.AscendingOrder)
        elapsed=time.perf_counter()-start
        assert q.rowCount()==count
        # Full sequence equivalence, outside the timed window.
        sequence=[q.mapToSource(q.index(i,0)).row() for i in range(count)]
        q.setSourceModel(None)
        return elapsed,sequence
    expected_order=sorted(range(count),key=lambda i:(paths[i].name.casefold(),strings[i].casefold()))
    paired={"base":[],"candidate":[]}
    for label in ("base","candidate","candidate","base"):
        gc.collect()
        cls=(original.DetailModel,original.DetailSort) if label=="base" else (DetailModel,DetailSort)
        elapsed,sequence=sort_trial(*cls)
        assert sequence==expected_order, label
        paired[label].append(elapsed)
    report["paired_sort_seconds"]=paired
    report["paired_sort_medians"]={k:statistics.median(v) for k,v in paired.items()}
    # Isolated actual Gallery widget, with real tiny-JPEG decoding of
    # only scheduled visible items; no user catalogue or physical USB.
    os.environ["LOCALAPPDATA"]=str(root/"qa_profile")
    from main import Gallery, Browser, image_preview
    from PySide6.QtWidgets import QListWidgetItem, QAbstractItemView
    from PySide6.QtCore import QSize
    from types import SimpleNamespace
    class ProbeGallery(Gallery):
        rect_calls=0
        def visualItemRect(self,item):
            self.rect_calls+=1
            return super().visualItemRect(item)
    gallery=ProbeGallery()
    gallery.setViewMode(gallery.ViewMode.IconMode)
    gallery.setResizeMode(gallery.ResizeMode.Adjust)
    gallery.setMovement(gallery.Movement.Static)
    gallery.setIconSize(QSize(128,128))
    gallery.setGridSize(QSize(140,155))
    gallery.resize(960,640)
    gallery.setUpdatesEnabled(False)
    start=time.perf_counter()
    for p in paths:
        item=QListWidgetItem(p.name)
        item.setData(Qt.ItemDataRole.UserRole,str(p))
        gallery.addItem(item)
    gallery.setUpdatesEnabled(True)
    gallery.show()
    app.processEvents()
    report["gallery_build_seconds"]=time.perf_counter()-start
    assert gallery.count()==count
    jobs=[]
    probe=SimpleNamespace(gallery=gallery,details_active=lambda:False,busy=False,renaming=False,
        pending=set(),thumbs={},generation=0,media_epoch=0,thumb_size=128,
        media_pool=None,cached_thumbnail=image_preview,
        work=lambda fn,done,fail,pool:jobs.append((fn,done)))
    for row in (0,count//2,count-1):
        gallery.scrollToItem(gallery.item(row),QAbstractItemView.ScrollHint.PositionAtCenter)
        app.processEvents()
        gallery.rect_calls=0
        start=time.perf_counter()
        Browser.queue_thumbs(probe)
        elapsed=time.perf_counter()-start
        assert 0<len(jobs)<=4,(row,len(jobs))
        assert len(probe.pending)<=8
        assert gallery.rect_calls<500,(row,gallery.rect_calls)
        report.setdefault("gallery_viewports",[]).append(
            dict(row=row,queue_seconds=elapsed,rect_calls=gallery.rect_calls,queued=len(jobs)))
        for fn,done in jobs:
            done(fn())
        jobs.clear()
        assert not probe.pending
    assert 0<len(probe.thumbs)<=12
    # Exercise hundreds of disjoint actual viewports. Each callback
    # creates a real QPixmap/QIcon, not a Python-only cache marker.
    start=time.perf_counter();max_icons=0;max_refs=0;decoded=0
    for row in range(100, count-100, 500):
        gallery.scrollToItem(gallery.item(row),QAbstractItemView.ScrollHint.PositionAtCenter)
        app.processEvents()
        gallery.rect_calls=0
        Browser.queue_thumbs(probe)
        assert 0<len(jobs)<=4 and len(probe.pending)<=8
        assert gallery.rect_calls<500
        for fn,done in jobs:
            done(fn());decoded+=1
        jobs.clear()
        assert not probe.pending
        max_icons=max(max_icons,len(probe.thumbs))
        max_refs=max(max_refs,len(gallery.thumbnail_refs))
        assert max_icons<=gallery.THUMB_LIMIT and max_refs<=gallery.THUMB_LIMIT
    assert decoded>gallery.THUMB_LIMIT
    assert set(probe.thumbs)==set(gallery.thumbnail_refs)
    # Verify the item itself no longer owns evicted icons, rather
    # than just shrinking the Python dictionary.
    live=0
    for i in range(gallery.count()):
        item=gallery.item(i)
        if not item.icon().isNull():
            live+=1
            assert item.data(Qt.ItemDataRole.UserRole) in probe.thumbs
    assert 0<live<=gallery.THUMB_LIMIT
    # An async completion from before a model clear is discarded.
    from PySide6.QtCore import QPersistentModelIndex
    from PySide6.QtGui import QIcon
    stale=QPersistentModelIndex(gallery.indexFromItem(gallery.item(0)))
    gallery.clear();probe.thumbs.clear();gallery.clear_thumbnail_refs()
    gallery.remember_thumbnail('stale.jpg',QIcon(),stale,probe.thumbs)
    assert not probe.thumbs and not gallery.thumbnail_refs
    report['thumbnail_retention']={'decoded':decoded,'max_cached_icons':max_icons,'max_item_refs':max_refs,'live_item_icons':live,'limit':gallery.THUMB_LIMIT,'seconds':time.perf_counter()-start,'stale_callback_rejected':True,'scope':'retained Qt icon count, not process RSS or disk cache size'}
    gallery.close()
    print(json.dumps(report),flush=True)
    out.write_text(json.dumps(report,indent=2),encoding="utf-8")

