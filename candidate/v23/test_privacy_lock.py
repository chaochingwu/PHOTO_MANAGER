import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from privacy_lock import PrivacyLockManager, verify_password_pbkdf2

class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'lock.json'
        self.manager=PrivacyLockManager(self.path)

    def test_restart_requires_authentication_and_no_plaintext(self):
        self.manager.enable_lock('secret987',60,False)
        self.assertNotIn('secret987',self.path.read_text())
        reopened=PrivacyLockManager(self.path)
        self.assertTrue(reopened.state.locked)
        self.assertTrue(reopened.should_prompt_on_startup())
        self.assertFalse(reopened.unlock('bad'))
        self.assertTrue(reopened.unlock('secret987'))

    def test_corrupt_config_blocks_startup(self):
        for data in ('{','{}',json.dumps({'enabled':True,'password_record':None}),json.dumps({'enabled':False,'idle_timeout_sec':-1})):
            self.path.write_text(data)
            with self.assertRaises(ValueError):PrivacyLockManager(self.path)
            self.assertEqual(self.path.read_text(),data)

    def test_failed_write_does_not_change_password_or_state(self):
        self.manager.enable_lock('secret987')
        before=self.path.read_bytes()
        with patch('naming.write_naming_json',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.manager.change_password('secret987','newpass123')
            with self.assertRaises(OSError):self.manager.disable_lock('secret987')
        self.assertEqual(self.path.read_bytes(),before)
        self.assertTrue(self.manager.state.enabled)
        self.assertTrue(verify_password_pbkdf2('secret987',self.manager.state.password_record))

    def test_no_reenable_or_settings_bypass_while_locked(self):
        self.manager.enable_lock('secret987')
        with self.assertRaises(ValueError):self.manager.enable_lock('other123')
        self.manager.lock_now();self.manager.lock_now()
        self.assertFalse(self.manager.disable_lock('secret987'))
        self.assertFalse(self.manager.change_password('secret987','other123'))
        self.assertTrue(self.manager.unlock('secret987'))
        self.assertTrue(self.manager.disable_lock('secret987'))
        self.assertIsNone(self.manager.state.password_record)

    def test_invalid_verifier_is_safe(self):
        for record in (None,{'iterations':'bad'}, {'algorithm':'pbkdf2_hmac_sha256','iterations':10**20,'salt_hex':'bad','hash_hex':'bad'}):
            self.assertFalse(verify_password_pbkdf2('test',record))

if __name__=='__main__':unittest.main()
