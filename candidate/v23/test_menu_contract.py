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
        self.assertTrue({'iPhone USB 匯入…','Google Takeout…','SD Card／硬碟資料夾…'}<=groups['檔案'])
        self.assertTrue({'剪下','複製','貼上','刪除','全選'}<=groups['編輯'])
        self.assertTrue({'影像編輯器','批次重新命名','修改 JPEG 拍攝日期…','使用外部編輯器…','新增外部程式…','移除外部程式…'}<=groups['工具'])
        self.assertIn('詳細資料',groups['檢視'])
        self.assertTrue({'移動並整理（可復原）','還原整理前的檔名與位置','重複照片檢查'}<=groups['整理'])
        self.assertNotIn('影像編輯器',groups['編輯'])
        self.assertGreaterEqual(sum(1 for item in self.groups.values[2].elts if not item.elts[0].value),3)
    def test_context_uses_existing_commands(self):
        labels={l for group in self.groups.values for l in self.labels(group)}
        groups=next(n.value for n in ast.walk(self.methods["make_context_menu"]) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="groups" for t in n.targets))
        for label in (l.value for row in groups.elts for l in row.elts):self.assertIn(label,labels)

if __name__=="__main__":unittest.main()
