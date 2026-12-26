import ast
import unittest
from pathlib import Path

class MenuContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree=ast.parse(Path(__file__).with_name("main.py").read_text(encoding="utf-8"))
        browser=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Browser")
        cls.methods={n.name:n for n in browser.body if isinstance(n,ast.FunctionDef)}
        cls.groups=next(n.value for n in ast.walk(cls.methods["make_menus"]) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="grouped" for t in n.targets))
    def labels(self, actions):
        for item in actions.elts:
            label,fn,_=item.elts
            if isinstance(fn,ast.List):yield from self.labels(fn)
            elif label.value:yield label.value
    def test_menu_sections_and_unique_commands(self):
        self.assertEqual([k.value for k in self.groups.keys],["檔案","檢視","編輯","工具","整理","說明"])
        labels=[l for group in self.groups.values for l in self.labels(group)]
        self.assertEqual(len(labels),len(set(labels)))
        for label in ("批次重新命名","資料夾備份","重複照片檢查","影像編輯器","iPhone USB 匯入…"):
            self.assertIn(label,labels)
    def test_new_menu_roles(self):
        groups={key.value:set(self.labels(value)) for key,value in zip(self.groups.keys,self.groups.values)}
        self.assertTrue({'iPhone USB 匯入…','SD Card／硬碟資料夾…'}<=groups['檔案'])
        self.assertNotIn('Google Takeout…',groups['檔案'])
        self.assertTrue({'剪下','複製','貼上','刪除','全選'}<=groups['編輯'])
        self.assertTrue({'批次重新命名','影像編輯器','使用外部編輯器…','新增外部程式…','移除外部程式…'}<=groups['工具'])
        self.assertIn('詳細資料',groups['檢視'])
        self.assertTrue({'批次改名與歸檔…','修改 JPEG 拍攝日期…','還原整理前的檔名與位置','重複照片檢查'}<=groups['整理'])
        self.assertNotIn('影像編輯器',groups['編輯'])
        self.assertNotIn('批次重新命名',groups['整理'])
        self.assertNotIn('批次改名與歸檔…',groups['工具'])
        self.assertGreaterEqual(sum(1 for item in self.groups.values[2].elts if not item.elts[0].value),3)
    def test_standalone_rename_and_archive_actions(self):
        commands={item.elts[0].value:item.elts[1] for group in self.groups.values for item in group.elts if item.elts[0].value and isinstance(item.elts[1],ast.Attribute)}
        self.assertEqual(commands['批次重新命名'].attr,'rename_batch')
        self.assertEqual(commands['批次改名與歸檔…'].attr,'archive_selected')
        callbacks={n.func.attr for n in ast.walk(self.methods['rename_batch']) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)}
        self.assertIn('apply_rename',callbacks)
        self.assertFalse(callbacks & {'archive_selected','copy_plan','organize_plan','getExistingDirectory','naming_dialog'})

    def test_independent_toolbar_entries_and_assets(self):
        tuples=[n for n in ast.walk(self.methods['make_menus']) if isinstance(n,ast.Tuple) and len(n.elts)==2 and all(isinstance(e,ast.Constant) and isinstance(e.value,str) for e in n.elts)]
        pairs=[tuple(e.value for e in n.elts) for n in tuples]
        for label,icon in [('批次重新命名','rename'),('批次改名與歸檔…','copy')]:
            self.assertEqual(pairs.count((label,icon)),1)
            self.assertTrue(Path(__file__).with_name('assets').joinpath(icon+'.svg').is_file())

    def test_rename_context_still_exposes_both_actions(self):
        groups=next(n.value for n in ast.walk(self.methods['make_context_menu']) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='groups' for t in n.targets))
        labels=[l.value for row in groups.elts for l in row.elts]
        for name in ('批次重新命名','批次改名與歸檔…'):
            self.assertEqual(labels.count(name),1)

    def test_thumbnail_shortcut_aliases_and_inverse(self):
        commands={item.elts[0].value:item for group in self.groups.values for item in group.elts if not isinstance(item.elts[1],ast.List) and item.elts[0].value}
        up=commands['縮圖放大'].elts
        down=commands['縮圖縮小'].elts
        self.assertEqual(ast.literal_eval(up[2]),('Ctrl+=','Ctrl++','Ctrl+Shift+=','Ctrl+Shift++'))
        self.assertEqual(ast.literal_eval(down[2]),'Ctrl+-')
        class Slider:
            def __init__(self):self.n=128
            def value(self):return self.n
            def setValue(self,n):self.n=max(64,min(256,n))
        class Browser:
            slider=Slider()
        browser=Browser()
        def callback(node):return eval(compile(ast.Expression(node),'<menu callback>','eval'),{'self':browser})
        enlarge,shrink=callback(up[1]),callback(down[1])
        enlarge();self.assertEqual(browser.slider.value(),144)
        shrink();self.assertEqual(browser.slider.value(),128)
        browser.slider.setValue(256);enlarge();self.assertEqual(browser.slider.value(),256)
        browser.slider.setValue(64);shrink();self.assertEqual(browser.slider.value(),64)

    def test_browser_startup_maximized(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'))
        main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
        calls=[n.value for n in main.body if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and isinstance(n.value.func.value,ast.Name) and n.value.func.value.id=='w']
        self.assertEqual([n.func.attr for n in calls],['place_startup_window','showMaximized'])

    def test_context_uses_existing_commands(self):
        labels={l for group in self.groups.values for l in self.labels(group)}
        groups=next(n.value for n in ast.walk(self.methods["make_context_menu"]) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="groups" for t in n.targets))
        for label in (l.value for row in groups.elts for l in row.elts):self.assertIn(label,labels)

if __name__=="__main__":unittest.main()
