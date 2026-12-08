"""アカウント削除時にusersドキュメント本体をサーバー側で消すAPIのテスト。"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import app as app_module

NOW = datetime.now(timezone.utc)


class AccountDeleteDataTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        self.db = MagicMock()
        self.real_verify = app_module.verify_firebase_id_token
        patches = [
            patch.object(app_module, "verify_firebase_id_token", return_value=("u1", None)),
            patch.object(app_module, "get_firestore_client", return_value=self.db),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _user(self, data):
        p = patch.object(app_module, "_read_user_data", return_value=data)
        p.start()
        self.addCleanup(p.stop)

    def test_requires_login(self):
        # 本物の確認処理（Authorizationヘッダーが無ければ401）
        with patch.object(app_module, "verify_firebase_id_token", self.real_verify):
            res = self.client.post("/api/v1/account/delete-data")
        self.assertEqual(res.status_code, 401)
        self.db.collection.assert_not_called()

    def test_deletes_user_doc_and_revokes_tokens(self):
        self._user({"claude_connections": [{"read_hash": "r1", "write_hash": "w1"}]})
        res = self.client.post("/api/v1/account/delete-data")
        self.assertEqual(res.status_code, 200)
        deleted = [c.args[0] for c in self.db.collection.return_value.document.call_args_list]
        self.assertIn("r1", deleted)
        self.assertIn("w1", deleted)
        self.assertIn("u1", deleted)
        self.assertTrue(self.db.collection.return_value.document.return_value.delete.called)

    def test_refuses_while_subscription_is_active(self):
        self._user({"subscription": {"status": "active", "current_period_end": NOW + timedelta(days=5)}})
        res = self.client.post("/api/v1/account/delete-data")
        self.assertEqual(res.status_code, 409)
        self.db.collection.return_value.document.return_value.delete.assert_not_called()

    def test_allows_when_subscription_set_to_cancel(self):
        self._user({"subscription": {"status": "active", "cancel_at_period_end": True}})
        res = self.client.post("/api/v1/account/delete-data")
        self.assertEqual(res.status_code, 200)


class FirestoreRulesTests(unittest.TestCase):
    """usersドキュメント本体（プラン・利用回数）を画面側から書けないことを、ルールの文面で確かめる。"""

    def test_user_root_doc_is_read_only_for_clients(self):
        import os

        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "firestore.rules")
        text = open(path, encoding="utf-8").read()
        self.assertNotIn("match /users/{uid}/{document=**}", text)
        block = text.split("match /users/{uid} {", 1)[1].split("}", 1)[0]
        self.assertIn("allow write: if false;", block)


if __name__ == "__main__":
    unittest.main()
