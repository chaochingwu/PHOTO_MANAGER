"""Isolated end-to-end file engine regression, not a physical-device/GUI test."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from catalog_db import CatalogDatabase
from inplace_rename import plan_names, execute
from library_scan import scan_files, recycle_files
from organize import RecoverableOrganizer, preview_organize
from safe_file_engine import SafeFileEngine
from folder_backup import backup
from auto_dedup import plan_duplicates, recycle_duplicates

class IntegratedWorkflow(unittest.TestCase):
    def test_scan_rename_organize_backup_dedup_recycle(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();src=root/'source';dst=root/'organized';out=root/'backup';trash=root/'recycled'
            for p in (src,dst,out,trash):p.mkdir()
            # 10,000 unique, same-sized tiny synthetic files across 10 folders.
            expected={}
            for i in range(10000):
                p=src/f'資料夾_{i%10}'/f'照片_{i:05d}.jpg';p.parent.mkdir(exist_ok=True)
                data=f'{i:08d}'.encode();p.write_bytes(data);expected[p]=data
            def timed(label,fn):
                t=time.perf_counter();result=fn();print(f'INTEGRATED {label}: {time.perf_counter()-t:.3f}s',flush=True);return result
            paths=timed('scan_10000',lambda:scan_files(src,True));self.assertEqual(set(paths),set(expected))
            with CatalogDatabase(root/'catalog.sqlite') as db:
                selected=paths[:300];db.batch_update([selected[0]],favorite=True,rating=4,add_tags=['keep'])
                pairs=plan_names(selected,[f'改名_{i:04d}' for i in range(len(selected))]);self.assertEqual(len(pairs),300)
                from qa_helpers import move_without_overwrite as move
                timed('rename_300',lambda:execute(pairs,db,None if os.name=='nt' else move))
                for a,b in pairs:
                    self.assertEqual(a.parent,b.parent);self.assertFalse(a.exists());self.assertEqual(b.read_bytes(),expected.pop(a));expected[b]=b.read_bytes()
                self.assertEqual(db.get_photo(pairs[0][1])['tags'],['keep']);self.assertEqual(db.get_photo(pairs[0][1])['rating'],4)
            organizer=RecoverableOrganizer(SafeFileEngine(root/'state'))
            selected=list(expected)[:300]
            with patch('organize.compute_sha256',side_effect=AssertionError('unnecessary hash')),patch.object(organizer.engine,'safe_copy_or_overwrite',side_effect=AssertionError('unnecessary copy')):
                plan=timed('organize_preview_300',lambda:preview_organize(selected,dst,lambda p,i,date:f'自訂/{i:04d}.jpg',native=True))
                log,rows=timed('organize_move_300',lambda:organizer.execute(plan));self.assertEqual(len(rows),300)
                self.assertTrue(all(not a.source.exists() and a.dest.read_bytes()==expected[a.source] for a in plan))
                self.assertEqual(len(timed('organize_undo_300',lambda:organizer.undo(log))),300)
            self.assertTrue(all(p.read_bytes()==data for p,data in expected.items()))
            # Backup independent arbitrary folder, 1,000 files, twice.
            folder=src/'資料夾_0';self.assertEqual(len(scan_files(folder)),1000)
            (out/'extra.txt').write_bytes(b'keep')
            first=timed('backup_1000',lambda:backup(folder,out));self.assertEqual((first.copied,first.identical,first.errors),(1000,0,[]));self.assertFalse(first.stopped)
            second=timed('backup_retry_1000',lambda:backup(folder,out));self.assertEqual((second.copied,second.identical,second.errors),(0,1000,[]));self.assertFalse(second.stopped)
            self.assertEqual((out/'extra.txt').read_bytes(),b'keep');self.assertTrue(all((out/p.name).read_bytes()==expected[p] for p in scan_files(folder)))
            # Duplicate removal operates only on the synthetic copies; same-size unequal content retained.
            keeper=selected[0];dup=src/'duplicate.jpg';dup.write_bytes(expected[keeper]);different=src/'different.jpg';different.write_bytes(b'different')
            plan=plan_duplicates([keeper,dup,different],keeper.parent);self.assertEqual(len(plan),1)
            moved,errors=recycle_duplicates(plan,lambda p:Path(p).rename(trash/Path(p).name));self.assertEqual(moved,[dup]);self.assertFalse(errors);self.assertEqual(keeper.read_bytes(),expected[keeper]);self.assertEqual(different.read_bytes(),b'different')
            # Simulated recycle of all originals (native Windows recycle tested separately).
            paths=list(expected);counter=[0]
            def recycle(p):
                q=Path(p);target=trash/f'{counter[0]:05d}.jpg';counter[0]+=1;q.rename(target)
            with patch('builtins.open',side_effect=AssertionError('unexpected content read')):
                moved,errors=timed('recycle_10000_simulated',lambda:recycle_files(paths,recycle))
            self.assertEqual(len(moved),10000);self.assertFalse(errors);self.assertEqual(scan_files(src,True),[different])
            self.assertTrue(all((trash/f'{i:05d}.jpg').read_bytes()==expected[p] for i,p in enumerate(paths)))
            print('INTEGRATED PASS: synthetic engine workflow, no actual photos or physical devices',flush=True)
