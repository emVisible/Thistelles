"""Keychain 读写：密码功能的存储层。

只测「写进去能读出来、删掉读不到」。ACL 与重建后的授权是系统行为，
单测模拟不了；那部分由 P1-T2 的两次安装验证。
"""

import unittest
import uuid

from thistelles import keychain


class KeychainRoundTrip(unittest.TestCase):
    def setUp(self):
        self.ref = f"test-{uuid.uuid4().hex[:8]}"

    def tearDown(self):
        keychain.delete(self.ref)

    def test_set_get_delete(self):
        self.assertIsNone(keychain.get(self.ref))
        self.assertTrue(keychain.set(self.ref, "s3cret-值"))
        self.assertEqual(keychain.get(self.ref), "s3cret-值")
        self.assertTrue(keychain.delete(self.ref))
        self.assertIsNone(keychain.get(self.ref))


if __name__ == "__main__":
    unittest.main()
