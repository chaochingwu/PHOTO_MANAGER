import unittest
from takeout import SidecarIndex
from pathlib import Path

class TakeoutIndexTests(unittest.TestCase):
    def test_matches_original_contract(self):
        rows=[
            ('Short.jpg.json',Path('exact1')),
            ('short.JPG.supplemental-metadata.json',Path('exact2')),
            ('long_filename_prefix_1234.json',Path('prefix1')),
            ('long_filename_prefix_123456.json',Path('prefix2')),
            ('long_filename_prefix_1234567.jpg.json',Path('exact3')),
            ('tiny.json',Path('short')),
            ('long_filename_prefix_1234.json',Path('duplicate-prefix')),
        ]
        def baseline(name):
            name=name.casefold()
            exact=[p for n,p in rows if n.casefold() in (name+'.json',name+'.supplemental-metadata.json')]
            if exact:return exact
            result=[]
            for n,p in rows:
                stem=n.casefold().removesuffix('.json').removesuffix('.supplemental-metadata')
                if len(stem)>=20 and name.startswith(stem):result.append(p)
            return result
        index=SidecarIndex(rows)
        for name in ('SHORT.JPG','long_filename_prefix_1234567.jpg','long_filename_prefix_1234568.jpg','long_filename_prefix_1234.jpg','tiny.jpg','missing.jpg'):
            self.assertCountEqual(index.matches(name),baseline(name))
    def test_duplicate_exact_never_guessed(self):
        index=SidecarIndex([('photo.jpg.json',Path('a')),('PHOTO.JPG.JSON',Path('b'))])
        self.assertEqual(len(index.matches('photo.jpg')),2)
