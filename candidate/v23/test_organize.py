import tempfile, unittest
from pathlib import Path
from organize import RecoverableOrganizer, preview_organize, duplicate_groups
from safe_file_engine import SafeFileEngine, SafetyError
from folder_sync import FolderSyncManager

class OrganizeTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.root=Path(self.t.name);self.a=self.root/'a';self.b=self.root/'b';self.a.mkdir();self.b.mkdir();self.engine=SafeFileEngine(self.root/'state');self.m=RecoverableOrganizer(self.engine)
        self.p=self.a/'old.jpg';self.p.write_bytes(b'photo')
    def tearDown(self):self.t.cleanup()
    def plan(self,root=None):return preview_organize([self.p],root or self.a,lambda p,i,d:'new.jpg',in_place=root is None)
    def test_rename_undo(self):
        log,rows=self.m.execute(self.plan());self.assertFalse(self.p.exists());self.assertEqual((self.a/'new.jpg').read_bytes(),b'photo');self.assertEqual(Path(rows[0]['recovery']).read_bytes(),b'photo');self.assertEqual(len(self.m.undo(log)),1);self.assertEqual(self.p.read_bytes(),b'photo');self.assertFalse((self.a/'new.jpg').exists());self.assertEqual(self.m.undo(log),[])
    def test_copy_then_recovery(self):
        log,rows=self.m.execute(self.plan(self.b)); self.assertFalse(self.p.exists());self.assertTrue((self.b/'new.jpg').exists());self.assertTrue(Path(rows[0]['recovery']).exists())
    def test_destination_race(self):
        plan=self.plan();(self.a/'new.jpg').write_bytes(b'other');self.assertRaises(SafetyError,self.m.execute,plan);self.assertEqual(self.p.read_bytes(),b'photo');self.assertEqual((self.a/'new.jpg').read_bytes(),b'other')
    def test_source_change(self):
        plan=self.plan();self.p.write_bytes(b'edited');self.assertRaises(SafetyError,self.m.execute,plan);self.assertFalse((self.a/'new.jpg').exists())
    def test_undo_changed(self):
        log,rows=self.m.execute(self.plan());(self.a/'new.jpg').write_bytes(b'edited');self.assertRaises(SafetyError,self.m.undo,log);self.assertTrue(Path(rows[0]['recovery']).exists());self.assertEqual((self.a/'new.jpg').read_bytes(),b'edited')
    def test_undo_original_conflict(self):
        log,rows=self.m.execute(self.plan());self.p.write_bytes(b'new original');self.assertRaises(SafetyError,self.m.undo,log);self.assertEqual(self.p.read_bytes(),b'new original')
    def test_duplicate_report(self):
        q=self.a/'duplicate.jpg';q.write_bytes(b'photo'); r=self.a/'different.jpg';r.write_bytes(b'other');self.assertEqual(duplicate_groups([self.p,q,r]),[(self.p,q)])
    def test_sync_skips_recovery(self):
        self.m.execute(self.plan());rows=FolderSyncManager(self.a,self.b,self.engine).preview_supplement();self.assertEqual([r[0] for r in rows],['new.jpg'])
    def test_pair(self):
        x=self.a/'i.heic';y=self.a/'i.mov';x.write_bytes(b'1');y.write_bytes(b'2');p=preview_organize([x,y],self.a,lambda p,i,d:'paired.heic',in_place=True);self.assertEqual([a.dest.stem for a in p],['paired','paired'])
    def test_noop(self):self.assertEqual(preview_organize([self.p],self.a,lambda p,i,d:p.name,in_place=True),())
    def test_number_conflicts_preserves_existing(self):
        other=self.a/'new.jpg';other.write_bytes(b'keep')
        with self.assertRaises(SafetyError):self.plan()
        plan=preview_organize([self.p],self.a,lambda *a:'new.jpg',in_place=True,number_conflicts=True)
        self.assertEqual(plan[0].dest.name,'new_1.jpg')
        self.m.execute(plan)
        self.assertEqual(other.read_bytes(),b'keep')
        self.assertEqual(plan[0].dest.read_bytes(),b'photo')
    def test_pair_collision_reserves_both(self):
        x=self.a/'i.heic';y=self.a/'i.mov';x.write_bytes(b'1');y.write_bytes(b'2')
        (self.b/'paired.mov').write_bytes(b'keep')
        plan=preview_organize([x,y],self.b,lambda *a:'paired.heic',number_conflicts=True)
        self.assertEqual([a.dest.stem for a in plan],['paired_1','paired_1'])
        self.assertEqual((self.b/'paired.mov').read_bytes(),b'keep')
    def test_cancel_between_files_and_undo(self):
        import threading,json
        q=self.a/'second.jpg';q.write_bytes(b'next');cancel=threading.Event();seen=[]
        plan=preview_organize([self.p,q],self.b,lambda p,i,d:f'new{i}.jpg')
        def progress(n,total,path):
            seen.append(n)
            if n==1:cancel.set()
        log,rows=self.m.execute(plan,cancel=cancel,progress=progress)
        self.assertEqual(seen,[0,1]);self.assertEqual(len(rows),1);self.assertTrue(q.exists());self.assertFalse(plan[1].dest.exists())
        self.assertEqual(json.loads(log.read_text().splitlines()[-1])['event'],'STOPPED')
        self.assertEqual(len(self.m.undo(log)),1);self.assertEqual(self.p.read_bytes(),b'photo')
    def test_pre_cancel_no_writes(self):
        import threading
        cancel=threading.Event();cancel.set()
        log,rows=self.m.execute(self.plan(),cancel=cancel)
        self.assertEqual((log,rows),(None,[]));self.assertTrue(self.p.exists());self.assertFalse((self.a/'new.jpg').exists());self.assertEqual(self.m.recent(),[])
    def test_cancel_waits_until_live_pair_completed(self):
        import threading
        x=self.a/'i.heic';y=self.a/'i.mov';x.write_bytes(b'1');y.write_bytes(b'2');cancel=threading.Event()
        plan=preview_organize([x,y,self.p],self.b,lambda p,i,d:f'new{i}'+p.suffix)
        def progress(n,total,path):
            if n==1:cancel.set()
        log,rows=self.m.execute(plan,cancel=cancel,progress=progress)
        self.assertEqual(len(rows),2);self.assertTrue(self.p.exists());self.assertFalse(plan[2].dest.exists())
        self.assertEqual((self.b/'new0.heic').read_bytes(),b'1');self.assertEqual((self.b/'new0.mov').read_bytes(),b'2')

    def native_plan(self):
        return preview_organize([self.p],self.b,lambda *a:'nested/new.jpg',native=True)
    def test_native_no_copy_or_hash_and_undo(self):
        from unittest.mock import patch
        before=self.p.stat().st_ino
        with patch('organize.compute_sha256',side_effect=AssertionError('unexpected hash')), patch.object(self.engine,'safe_copy_or_overwrite',side_effect=AssertionError('unexpected copy')):
            plan=self.native_plan();self.assertIsNotNone(plan[0].identity)
            log,rows=self.m.execute(plan);self.assertFalse(self.p.exists());self.assertEqual(plan[0].dest.stat().st_ino,before);self.assertEqual(rows[0]['mode'],'native')
            self.assertEqual(len(self.m.undo(log)),1);self.assertEqual(self.p.stat().st_ino,before);self.assertFalse(plan[0].dest.exists());self.assertEqual(self.m.undo(log),[])
    def test_native_collision_after_preview(self):
        plan=self.native_plan();plan[0].dest.parent.mkdir();plan[0].dest.write_bytes(b'keep')
        self.assertRaises(SafetyError,self.m.execute,plan);self.assertEqual(self.p.read_bytes(),b'photo');self.assertEqual(plan[0].dest.read_bytes(),b'keep')
    def test_native_edited_after_preview(self):
        plan=self.native_plan();self.p.write_bytes(b'changed')
        self.assertRaises(SafetyError,self.m.execute,plan);self.assertFalse(plan[0].dest.exists())
    def test_native_undo_edited_destination(self):
        plan=self.native_plan();log,rows=self.m.execute(plan);plan[0].dest.write_bytes(b'changed')
        self.assertRaises(SafetyError,self.m.undo,log);self.assertEqual(plan[0].dest.read_bytes(),b'changed');self.assertFalse(self.p.exists())
    def test_native_undo_conflict(self):
        plan=self.native_plan();log,rows=self.m.execute(plan);self.p.write_bytes(b'keep')
        self.assertRaises(SafetyError,self.m.undo,log);self.assertEqual(self.p.read_bytes(),b'keep');self.assertEqual(plan[0].dest.read_bytes(),b'photo')
    def test_native_prepared_interruption_recovery(self):
        from unittest.mock import patch
        plan=self.native_plan();original=self.m._append
        def append(log,r):
            if r.get('event')=='MOVED':raise OSError('simulated interrupted journal')
            original(log,r)
        with patch.object(self.m,'_append',side_effect=append):
            self.assertRaises(OSError,self.m.execute,plan)
        self.assertEqual(len(self.m.undo(self.m.recent()[0])),1);self.assertEqual(self.p.read_bytes(),b'photo')

    def test_preview_cancel_during_progress_keeps_sources(self):
        from threading import Event
        cancel=Event();q=self.a/'next.jpg';q.write_bytes(b'next')
        def report(n,total,path):cancel.set()
        with self.assertRaises(SafetyError):
            preview_organize([self.p,q],self.b,lambda p,i,d:f'new{i}.jpg',native=True,cancel=cancel,progress=report)
        self.assertEqual(self.p.read_bytes(),b'photo');self.assertEqual(q.read_bytes(),b'next');self.assertEqual(list(self.b.iterdir()),[]);self.assertEqual(self.m.recent(),[])

    def test_preflight_cancel_before_journal(self):
        from threading import Event
        cancel=Event();plan=self.native_plan()
        log,rows=self.m.execute(plan,cancel=cancel,preflight_progress=lambda *args:cancel.set())
        self.assertEqual((log,rows),(None,[]));self.assertEqual(self.m.recent(),[]);self.assertTrue(self.p.exists());self.assertFalse(plan[0].dest.exists())

    def test_cancel_at_first_publication_event(self):
        from threading import Event
        cancel=Event();plan=self.native_plan()
        log,rows=self.m.execute(plan,cancel=cancel,progress=lambda *args:cancel.set())
        self.assertEqual(rows,[]);self.assertTrue(self.p.exists());self.assertFalse(plan[0].dest.exists());self.assertIn('STOPPED',log.read_text())

    def test_location_and_extension_native_roundtrip(self):
        from naming_profiles import profile_namer
        from organize import select_organize_formats
        q=self.a/'keep.png';q.write_bytes(b'png')
        selected=select_organize_formats([self.p,q],{'.JPG'})
        namer=profile_namer({'layout':4,'custom':'{LOCATION}/{CATEGORY}/{DATE}','location':'竹北','category':'家庭','date_override':'2024-02-29'})
        plan=preview_organize(selected,self.a,namer,in_place=True,native=True)
        self.assertEqual(len(plan),1)
        target=self.a/'竹北'/'家庭'/'2024-02-29'/'2024-02-29_001.JPG'
        self.assertEqual(plan[0].dest,target)
        before=self.p.stat().st_ino
        log,rows=self.m.execute(plan)
        self.assertEqual(len(rows),1);self.assertEqual(target.read_bytes(),b'photo');self.assertEqual(target.stat().st_ino,before)
        self.assertEqual(q.read_bytes(),b'png')
        self.m.undo(log);self.assertEqual(self.p.read_bytes(),b'photo');self.assertFalse(target.exists())
    def test_filter_does_not_split_selected_live_photo(self):
        from organize import select_organize_formats
        x=self.a/'i.heic';y=self.a/'i.mov';x.write_bytes(b'1');y.write_bytes(b'2')
        with self.assertRaises(SafetyError):select_organize_formats([x,y],{'.heic'})
        self.assertEqual(select_organize_formats([x,y,self.p],{'.heic','.mov'}),[x,y])
        self.assertEqual(select_organize_formats([x,y,self.p],{'.jpg'}),[self.p])

    def test_undo_resumes_when_parking_fails(self):
        from unittest.mock import patch
        log,rows=self.m.execute(self.plan(self.b))
        dst=Path(rows[0]['dest']);rec=Path(rows[0]['recovery'])
        with patch('organize.native_move',side_effect=OSError('locked destination')):
            with self.assertRaisesRegex(OSError,'locked destination'):
                self.m.undo(log)
        self.assertEqual(self.p.read_bytes(),b'photo')
        self.assertEqual(dst.read_bytes(),b'photo')
        self.assertEqual(rec.read_bytes(),b'photo')
        self.assertEqual(len(self.m.undo(log)),1)
        self.assertFalse(dst.exists())
        self.assertEqual(self.m.undo(log),[])
        self.assertEqual(self.p.read_bytes(),b'photo')

    def test_undo_resumes_after_park_before_journal_completion(self):
        from unittest.mock import patch
        import json
        log,rows=self.m.execute(self.plan(self.b))
        dst=Path(rows[0]['dest']);original=self.m._append
        def fail_end(path,row):
            if row['event']=='UNDONE':raise OSError('journal interrupted')
            original(path,row)
        with patch.object(self.m,'_append',side_effect=fail_end):
            with self.assertRaises(OSError):self.m.undo(log)
        parked=Path(next(r['parked'] for r in map(json.loads,log.read_text().splitlines()) if r['event']=='UNDO_PARK'))
        self.assertFalse(dst.exists())
        self.assertEqual(parked.read_bytes(),b'photo')
        self.assertEqual(len(self.m.undo(log)),1)
        self.assertEqual(self.m.undo(log),[])
        self.assertEqual(self.p.read_bytes(),b'photo')

    def test_undo_resume_rejects_replaced_original_even_same_content(self):
        from unittest.mock import patch
        log,rows=self.m.execute(self.plan(self.b))
        dst=Path(rows[0]['dest'])
        with patch('organize.native_move',side_effect=OSError('locked')):
            with self.assertRaises(OSError):self.m.undo(log)
        replacement=self.a/'replacement.jpg';replacement.write_bytes(b'photo')
        replacement.replace(self.p)
        with self.assertRaises(SafetyError):self.m.undo(log)
        self.assertEqual(dst.read_bytes(),b'photo')
        self.assertEqual(self.p.read_bytes(),b'photo')

    def test_undo_native_resumes_after_completion_journal_failure(self):
        from unittest.mock import patch
        plan=self.native_plan();log,rows=self.m.execute(plan);original=self.m._append
        def fail_end(path,row):
            if row['event']=='UNDONE':raise OSError('journal interrupted')
            original(path,row)
        with patch.object(self.m,'_append',side_effect=fail_end):
            with self.assertRaises(OSError):self.m.undo(log)
        self.assertTrue(self.p.exists())
        self.assertFalse(plan[0].dest.exists())
        self.assertEqual(len(self.m.undo(log)),1)
        self.assertEqual(self.m.undo(log),[])
