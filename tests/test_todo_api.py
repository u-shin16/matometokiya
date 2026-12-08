from __future__ import annotations

import hashlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import app as app_module


class _FakeSnapshot:
    def __init__(self, data):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, client, store, key):
        self._client = client
        self._store = store
        self._key = key

    def get(self):
        return _FakeSnapshot(self._store.get(self._key))

    def set(self, data, merge=False):
        if merge and self._key in self._store:
            self._apply(self._store[self._key], data)
        else:
            fresh: dict = {}
            self._apply(fresh, data)
            self._store[self._key] = fresh

    def update(self, data):
        self._apply(self._store[self._key], data)

    @staticmethod
    def _apply(target, data):
        """DELETE_FIELD はキーの削除として扱う（本物のFirestoreと同じ挙動にする）。"""
        from firebase_admin import firestore

        for key, value in data.items():
            if value is firestore.DELETE_FIELD:
                target.pop(key, None)
            else:
                target[key] = value

    def delete(self):
        self._store.pop(self._key, None)

    def collection(self, name):
        # サブコレクションも、名前だけで区別するフラットな入れ物にする
        # （既存のusers/api_tokens/pairing_codesと同じ簡略化）。
        return self._client.collection(name)


class _FakeCollection:
    def __init__(self, client, store):
        self._client = client
        self._store = store

    def document(self, key):
        return _FakeDocRef(self._client, self._store, key)

    def stream(self):
        return [SimpleNamespace(id=key, to_dict=lambda d=data: dict(d)) for key, data in self._store.items()]


class FakeFirestoreClient:
    """Firestoreクライアントの最小限のフェイク（in-memory）。ペアリングコード周りのテスト専用。"""

    def __init__(self):
        self._collections: dict[str, dict] = {}

    def collection(self, name):
        return _FakeCollection(self, self._collections.setdefault(name, {}))


class TodoPayloadTests(unittest.TestCase):
    def test_builds_only_incomplete_todos_and_derives_root_project(self):
        todos = [
            (
                "todo-pending",
                {
                    "note_id": "child",
                    "title": "追加時のタイトル",
                    "done": False,
                    "created_at": "2026-07-29T10:00:00",
                },
            ),
            (
                "todo-done",
                {
                    "note_id": "done-note",
                    "title": "完了済み",
                    "done": True,
                    "created_at": "2026-07-29T11:00:00",
                },
            ),
        ]
        notes = [
            ("root", {"title": "返事きたで", "parent_id": None}),
            ("child", {"title": "ログイン画面を改善する", "parent_id": "root"}),
            ("done-note", {"title": "完了済み", "parent_id": "root"}),
        ]

        result = app_module.build_incomplete_todo_payload(todos, notes)

        self.assertEqual(
            result,
            [
                {
                    "id": "todo-pending",
                    "content": "ログイン画面を改善する",
                    "note_content": "",
                    "children": [],
                    "path": ["返事きたで"],
                    "priority": None,
                    "project": "返事きたで",
                    "created_at": "2026-07-29T10:00:00",
                }
            ],
        )

    def test_includes_note_content_and_child_notes(self):
        todos = [
            (
                "todo-1",
                {
                    "note_id": "parent",
                    "title": "追加時のタイトル",
                    "done": False,
                    "created_at": "2026-07-29T10:00:00",
                },
            )
        ]
        notes = [
            ("root", {"title": "制作", "parent_id": None}),
            (
                "parent",
                {
                    "title": "最初の画面",
                    "content": "起動直後に表示する画面についてのメモ",
                    "parent_id": "root",
                },
            ),
            (
                "child-2",
                {"title": "ボタンを大きくする", "content": "", "parent_id": "parent", "order": 2},
            ),
            (
                "child-1",
                {"title": "配色を見直す", "content": "アクセントカラーを変更", "parent_id": "parent", "order": 1},
            ),
        ]

        result = app_module.build_incomplete_todo_payload(todos, notes)

        self.assertEqual(
            result[0]["note_content"], "起動直後に表示する画面についてのメモ"
        )
        self.assertEqual(
            result[0]["children"],
            [
                {"title": "配色を見直す", "content": "アクセントカラーを変更"},
                {"title": "ボタンを大きくする", "content": ""},
            ],
        )

    def test_hides_locked_note_content_unless_allowed(self):
        """鍵付きメモの本文はTodo一覧からも漏らさない（list_notesと同じ扱い）。"""
        todos = [("todo-1", {"note_id": "secret", "done": False})]
        notes = [
            ("secret", {"title": "鍵", "content": "ひみつ", "locked": True, "parent_id": None}),
            ("child", {"title": "子", "content": "子のひみつ", "locked": True, "parent_id": "secret"}),
        ]

        hidden = app_module.build_incomplete_todo_payload(todos, notes)
        self.assertEqual(hidden[0]["note_content"], "")
        self.assertEqual(hidden[0]["children"], [{"title": "子", "content": ""}])

        shown = app_module.build_incomplete_todo_payload(todos, notes, include_locked=True)
        self.assertEqual(shown[0]["note_content"], "ひみつ")
        self.assertEqual(shown[0]["children"], [{"title": "子", "content": "子のひみつ"}])

    def test_includes_ancestor_path_from_root_to_parent(self):
        todos = [
            (
                "todo-1",
                {"note_id": "screen", "title": "追加時のタイトル", "done": False},
            )
        ]
        notes = [
            ("root", {"title": "制作", "parent_id": None}),
            ("app", {"title": "homepage", "parent_id": "root"}),
            ("screen", {"title": "最初の画面", "parent_id": "app"}),
        ]

        result = app_module.build_incomplete_todo_payload(todos, notes)

        self.assertEqual(result[0]["path"], ["制作", "homepage"])

    def test_project_filter_is_an_exact_match(self):
        todos = [
            (
                "todo-1",
                {
                    "note_id": "child",
                    "title": "ログイン画面を改善する",
                    "done": False,
                },
            )
        ]
        notes = [
            ("root", {"title": "返事きたで", "parent_id": None}),
            ("child", {"title": "ログイン画面を改善する", "parent_id": "root"}),
        ]

        self.assertEqual(
            len(app_module.build_incomplete_todo_payload(todos, notes, "返事きたで")),
            1,
        )
        self.assertEqual(
            app_module.build_incomplete_todo_payload(todos, notes, "別プロジェクト"),
            [],
        )

    def test_deleted_note_falls_back_to_todo_title(self):
        result = app_module.build_incomplete_todo_payload(
            [
                (
                    "todo-orphan",
                    {
                        "note_id": "missing",
                        "title": "削除前のタイトル",
                        "done": False,
                    },
                )
            ],
            [],
        )

        self.assertEqual(result[0]["content"], "削除前のタイトル")
        self.assertIsNone(result[0]["project"])


class AllNotesPayloadTests(unittest.TestCase):
    def test_orders_by_depth_then_order_then_id(self):
        notes = [
            ("root", {"title": "制作", "parent_id": None, "order": 0}),
            ("child-b", {"title": "後の項目", "parent_id": "root", "order": 2}),
            ("child-a", {"title": "先の項目", "content": "詳細", "parent_id": "root", "order": 1}),
        ]

        result = app_module.build_all_notes_payload(notes)

        self.assertEqual([note["id"] for note in result], ["root", "child-a", "child-b"])
        self.assertEqual(result[0]["path"], [])
        self.assertEqual(result[1]["path"], ["制作"])
        self.assertEqual(result[1]["content"], "詳細")

    def test_skips_notes_without_title_or_content(self):
        notes = [
            ("empty", {"title": "", "content": "", "parent_id": None}),
            ("kept", {"title": "残る", "parent_id": None}),
        ]

        result = app_module.build_all_notes_payload(notes)

        self.assertEqual([note["id"] for note in result], ["kept"])

    def test_includes_checked_state(self):
        notes = [("note", {"title": "済み", "parent_id": None, "checked": True})]

        result = app_module.build_all_notes_payload(notes)

        self.assertTrue(result[0]["checked"])

    def test_locked_note_content_is_always_hidden(self):
        notes = [
            ("note", {"title": "鍵付き", "content": "秘密の内容", "parent_id": None, "locked": True})
        ]

        result = app_module.build_all_notes_payload(notes)

        self.assertTrue(result[0]["locked"])
        self.assertEqual(result[0]["content"], "")

    def test_unlocked_note_content_is_always_included(self):
        notes = [("note", {"title": "通常", "content": "内容", "parent_id": None})]

        result = app_module.build_all_notes_payload(notes)

        self.assertFalse(result[0]["locked"])
        self.assertEqual(result[0]["content"], "内容")


class TodoApiTests(unittest.TestCase):
    TOKEN = "test-token-that-is-long-and-random-enough"
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.env = {
            "MATOME_TODO_API_UID": self.UID,
            "MATOME_TODO_API_TOKEN_SHA256": hashlib.sha256(
                self.TOKEN.encode("utf-8")
            ).hexdigest(),
        }

    def test_rejects_missing_token(self):
        with patch.dict(os.environ, self.env, clear=False):
            response = self.client.get("/api/v1/todos")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("Bearer", response.headers["WWW-Authenticate"])

    def test_rejects_wrong_token(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_lookup_user_token_uid", return_value=None),
        ):
            response = self.client.get(
                "/api/v1/todos",
                headers={"Authorization": "Bearer wrong-token"},
            )

        self.assertEqual(response.status_code, 401)
        # 「トークンが違う」だけでは利用者が次に何をすればいいか分からないので、
        # 復旧手順をそのままエラー文に入れる。
        error = response.get_json()["error"]
        self.assertIn("連携が切れています", error)
        self.assertIn("claude mcp remove matometokiya -s user", error)

    def test_uses_server_side_uid_and_passes_project_filter(self):
        todos = [
            {
                "id": "todo-1",
                "content": "ログイン画面を改善する",
                "priority": None,
                "project": "返事きたで",
                "created_at": "2026-07-29T10:00:00",
            }
        ]
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(
                app_module,
                "fetch_incomplete_todos_for_uid",
                return_value=todos,
            ) as fetch,
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
        ):
            response = self.client.get(
                (
                    "/api/v1/todos"
                    "?project=%E8%BF%94%E4%BA%8B%E3%81%8D%E3%81%9F%E3%81%A7"
                    "&uid=another-user"
                ),
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["todos"], todos)
        self.assertTrue(response.get_json()["read_only"])
        fetch.assert_called_once_with(self.UID, "返事きたで", False)

    def test_post_is_not_allowed(self):
        response = self.client.post("/api/v1/todos")
        self.assertEqual(response.status_code, 405)


class NotesApiTests(unittest.TestCase):
    TOKEN = "test-token-that-is-long-and-random-enough"
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.env = {
            "MATOME_TODO_API_UID": self.UID,
            "MATOME_TODO_API_TOKEN_SHA256": hashlib.sha256(
                self.TOKEN.encode("utf-8")
            ).hexdigest(),
        }

    def test_rejects_missing_token(self):
        with patch.dict(os.environ, self.env, clear=False):
            response = self.client.get("/api/v1/notes")

        self.assertEqual(response.status_code, 401)

    def test_returns_all_notes_with_read_token(self):
        notes = [{"id": "note-1", "title": "メモ", "content": "", "path": [], "checked": False}]
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(
                app_module, "fetch_all_notes_for_uid", return_value=notes
            ) as fetch,
        ):
            response = self.client.get(
                "/api/v1/notes",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["notes"], notes)
        self.assertTrue(response.get_json()["read_only"])
        fetch.assert_called_once_with(self.UID, False)

    def test_passes_user_locked_notes_setting_to_fetch(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=True),
            patch.object(
                app_module, "fetch_all_notes_for_uid", return_value=[]
            ) as fetch,
        ):
            response = self.client.get(
                "/api/v1/notes",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once_with(self.UID, True)

    def test_put_is_not_allowed(self):
        response = self.client.put("/api/v1/notes")
        self.assertEqual(response.status_code, 405)


class ClaudeConnectLockedNotesSettingApiTests(unittest.TestCase):
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_get_requires_login(self):
        response = self.client.get("/api/v1/claude-connect/locked-notes-setting")
        self.assertEqual(response.status_code, 401)

    def test_post_requires_login(self):
        response = self.client.post("/api/v1/claude-connect/locked-notes-setting")
        self.assertEqual(response.status_code, 401)

    def test_get_returns_current_setting(self):
        with (
            patch.object(
                app_module, "verify_firebase_id_token", return_value=(self.UID, None)
            ),
            patch.object(
                app_module, "get_claude_include_locked_notes", return_value=True
            ) as get_setting,
        ):
            response = self.client.get(
                "/api/v1/claude-connect/locked-notes-setting",
                headers={"Authorization": "Bearer some-id-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"include_locked": True})
        get_setting.assert_called_once_with(self.UID)

    def test_post_updates_setting(self):
        with (
            patch.object(
                app_module, "verify_firebase_id_token", return_value=(self.UID, None)
            ),
            patch.object(app_module, "set_claude_include_locked_notes") as set_setting,
        ):
            response = self.client.post(
                "/api/v1/claude-connect/locked-notes-setting",
                json={"include_locked": True},
                headers={"Authorization": "Bearer some-id-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"include_locked": True})
        set_setting.assert_called_once_with(self.UID, True)


class _FakeNoteSnapshot:
    def __init__(self, data):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class NotesWriteApiTests(unittest.TestCase):
    TOKEN = "test-write-token-that-is-long-enough"
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.env = {
            "MATOME_TODO_API_UID": self.UID,
            "MATOME_TODO_API_WRITE_TOKEN_SHA256": hashlib.sha256(
                self.TOKEN.encode("utf-8")
            ).hexdigest(),
        }

    # --- 作成 ---

    def test_create_rejects_missing_token(self):
        response = self.client.post("/api/v1/notes", json={"title": "x"})
        self.assertEqual(response.status_code, 401)

    def test_create_note(self):
        note = {"id": "note-1", "title": "見出し", "content": "本文", "parent_id": None}
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "create_note_for_uid", return_value=note) as create,
        ):
            response = self.client.post(
                "/api/v1/notes",
                json={"title": "見出し", "content": "本文"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["id"], "note-1")
        create.assert_called_once_with(self.UID, "見出し", "本文", None)

    def test_create_returns_404_for_missing_parent(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "create_note_for_uid", return_value=None),
        ):
            response = self.client.post(
                "/api/v1/notes",
                json={"title": "x", "parent_id": "missing"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 404)

    # --- 更新 ---

    def test_update_rejects_missing_token(self):
        response = self.client.patch("/api/v1/notes/note-1", json={"title": "x"})
        self.assertEqual(response.status_code, 401)

    def test_update_rejects_empty_payload(self):
        with patch.dict(os.environ, self.env, clear=False):
            response = self.client.patch(
                "/api/v1/notes/note-1",
                json={},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )
        self.assertEqual(response.status_code, 400)

    def test_update_note(self):
        updated = {"id": "note-1", "title": "新タイトル", "content": "新本文"}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(
                app_module, "update_note_for_uid", return_value=updated
            ) as update,
        ):
            response = self.client.patch(
                "/api/v1/notes/note-1",
                json={"title": "新タイトル", "content": "新本文"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["title"], "新タイトル")
        update.assert_called_once_with(self.UID, "note-1", "新タイトル", "新本文", None)

    def test_update_checked_only(self):
        updated = {"id": "note-1", "title": "既存", "content": "既存本文", "checked": True}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(
                app_module, "update_note_for_uid", return_value=updated
            ) as update,
        ):
            response = self.client.patch(
                "/api/v1/notes/note-1",
                json={"checked": True},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["checked"])
        update.assert_called_once_with(self.UID, "note-1", None, None, True)

    def test_update_returns_404_when_not_found(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot(None))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "update_note_for_uid", return_value=None),
        ):
            response = self.client.patch(
                "/api/v1/notes/missing",
                json={"title": "x"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 404)

    def test_update_rejects_locked_note_when_setting_off(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(app_module, "update_note_for_uid") as update,
        ):
            response = self.client.patch(
                "/api/v1/notes/note-1",
                json={"title": "x"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 403)
        update.assert_not_called()

    def test_update_allows_locked_note_when_setting_on(self):
        updated = {"id": "note-1", "title": "x", "content": ""}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=True),
            patch.object(app_module, "update_note_for_uid", return_value=updated) as update,
        ):
            response = self.client.patch(
                "/api/v1/notes/note-1",
                json={"title": "x"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        update.assert_called_once()

    # --- 移動 ---

    def test_move_rejects_missing_token(self):
        response = self.client.post("/api/v1/notes/note-1/move", json={"parent_id": None})
        self.assertEqual(response.status_code, 401)

    def test_move_note(self):
        moved = {"id": "note-1", "title": "見出し", "parent_id": "parent-1"}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=moved) as move,
        ):
            response = self.client.post(
                "/api/v1/notes/note-1/move",
                json={"parent_id": "parent-1"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["parent_id"], "parent-1")
        move.assert_called_once_with(self.UID, "note-1", "parent-1")

    def test_move_to_root_with_null_parent(self):
        moved = {"id": "note-1", "title": "見出し", "parent_id": None}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=moved) as move,
        ):
            response = self.client.post(
                "/api/v1/notes/note-1/move",
                json={"parent_id": None},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.get_json()["parent_id"])
        move.assert_called_once_with(self.UID, "note-1", None)

    def test_move_rejects_payload_without_parent_id_key(self):
        """parent_idの省略とnullを区別する。省略を「ルートへ移す」と解釈すると、
        指定し忘れたメモが黙ってルート直下へ飛ぶ。"""
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "move_note_for_uid") as move,
        ):
            response = self.client.post(
                "/api/v1/notes/note-1/move",
                json={},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 400)
        move.assert_not_called()

    def test_move_returns_404_when_note_not_found(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot(None))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=None),
        ):
            response = self.client.post(
                "/api/v1/notes/missing/move",
                json={"parent_id": None},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 404)

    def test_move_returns_400_when_move_is_not_allowed(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(
                app_module,
                "move_note_for_uid",
                side_effect=app_module.NoteMoveError("自分自身や、その下にあるメモの中へは移せません。"),
            ),
        ):
            response = self.client.post(
                "/api/v1/notes/note-1/move",
                json={"parent_id": "child-1"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("移せません", response.get_json()["error"])

    def test_move_rejects_locked_note_when_setting_off(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(app_module, "move_note_for_uid") as move,
        ):
            response = self.client.post(
                "/api/v1/notes/note-1/move",
                json={"parent_id": "parent-1"},
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 403)
        move.assert_not_called()

    # --- 削除 ---

    def test_delete_rejects_missing_token(self):
        response = self.client.delete("/api/v1/notes/note-1")
        self.assertEqual(response.status_code, 401)

    def test_delete_note(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "subtree_has_locked_note", return_value=False),
            patch.object(app_module, "delete_note_for_uid", return_value=True) as delete,
        ):
            response = self.client.delete(
                "/api/v1/notes/note-1",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"id": "note-1", "deleted": True})
        delete.assert_called_once_with(self.UID, "note-1")

    def test_delete_rejects_when_locked_note_is_below(self):
        """親は鍵なしでも、下の階層に鍵付きメモがあれば（許可が無い限り）ゴミ箱へ入れない。"""
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "subtree_has_locked_note", return_value=True),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(app_module, "delete_note_for_uid", return_value=True) as delete,
        ):
            response = self.client.delete(
                "/api/v1/notes/note-1",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 403)
        delete.assert_not_called()

    def test_delete_returns_404_when_not_found(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot(None))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "delete_note_for_uid", return_value=False),
        ):
            response = self.client.delete(
                "/api/v1/notes/missing",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 404)

    def test_delete_rejects_locked_note_when_setting_off(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True}))
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(app_module, "delete_note_for_uid") as delete,
        ):
            response = self.client.delete(
                "/api/v1/notes/note-1",
                headers={"Authorization": f"Bearer {self.TOKEN}"},
            )

        self.assertEqual(response.status_code, 403)
        delete.assert_not_called()


class MoveNoteLogicTests(unittest.TestCase):
    """move_note_for_uid の中身を、フェイクのFirestore参照で検証する。
    ツリーが壊れる移動を止められているかが要点。"""

    UID = "firebase-user-123"

    def setUp(self):
        self.notes = {
            "root-a": {"id": "root-a", "parent_id": None, "title": "A", "order": 0},
            "root-b": {"id": "root-b", "parent_id": None, "title": "B", "order": 1},
            "child-a": {"id": "child-a", "parent_id": "root-a", "title": "Aの子", "order": 0},
            "grand-a": {"id": "grand-a", "parent_id": "child-a", "title": "Aの孫", "order": 0},
        }
        self.updates: dict[str, dict] = {}

        def fake_note_ref(uid, note_id):
            data = self.notes.get(note_id)

            def update(values):
                self.updates[note_id] = values
                self.notes[note_id].update(values)

            return SimpleNamespace(get=lambda: _FakeNoteSnapshot(data), update=update)

        def fake_subtree(uid, note_id):
            ids = []
            stack = [note_id]
            while stack:
                current = stack.pop()
                ids.append(current)
                stack.extend(
                    key for key, value in self.notes.items() if value.get("parent_id") == current
                )
            return ids

        for name, value in (
            ("_note_ref", fake_note_ref),
            ("_collect_note_subtree_ids", fake_subtree),
            ("_next_order_for_new_note", lambda uid, parent_id: 99),
        ):
            patcher = patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_moves_note_under_another_parent(self):
        note = app_module.move_note_for_uid(self.UID, "child-a", "root-b")

        self.assertEqual(note["parent_id"], "root-b")
        self.assertEqual(self.updates["child-a"]["parent_id"], "root-b")
        self.assertEqual(self.updates["child-a"]["order"], 99)

    def test_moves_note_to_root(self):
        note = app_module.move_note_for_uid(self.UID, "child-a", None)

        self.assertIsNone(note["parent_id"])
        self.assertIsNone(self.updates["child-a"]["parent_id"])

    def test_rejects_moving_into_itself(self):
        with self.assertRaises(app_module.NoteMoveError):
            app_module.move_note_for_uid(self.UID, "root-a", "root-a")
        self.assertEqual(self.updates, {})

    def test_rejects_moving_into_its_own_descendant(self):
        """孫の下へ親を移すとツリーが輪になり、その一群がどこからも辿れなくなる。"""
        with self.assertRaises(app_module.NoteMoveError):
            app_module.move_note_for_uid(self.UID, "root-a", "grand-a")
        self.assertEqual(self.updates, {})

    def test_rejects_missing_destination(self):
        with self.assertRaises(app_module.NoteMoveError):
            app_module.move_note_for_uid(self.UID, "child-a", "missing")
        self.assertEqual(self.updates, {})

    def test_rejects_deleted_destination(self):
        self.notes["root-b"]["deleted"] = True
        with self.assertRaises(app_module.NoteMoveError):
            app_module.move_note_for_uid(self.UID, "child-a", "root-b")
        self.assertEqual(self.updates, {})

    def test_returns_none_for_missing_note(self):
        self.assertIsNone(app_module.move_note_for_uid(self.UID, "missing", None))

    def test_returns_none_for_deleted_note(self):
        self.notes["child-a"]["deleted"] = True
        self.assertIsNone(app_module.move_note_for_uid(self.UID, "child-a", "root-b"))

    def test_does_not_write_when_parent_is_unchanged(self):
        note = app_module.move_note_for_uid(self.UID, "child-a", "root-a")

        self.assertEqual(note["parent_id"], "root-a")
        self.assertEqual(self.updates, {})


class McpMoveNoteToolTests(unittest.TestCase):
    """MCP経由の move_note。Claude Codeから実際に通る経路なので、
    ツールの公開範囲と、鍵付き・循環の弾き方をここで押さえる。"""

    UID = "firebase-user-123"

    def test_move_note_is_a_write_tool(self):
        write_names = {tool["name"] for tool in app_module.mcp_tools_for(True)}
        read_names = {tool["name"] for tool in app_module.mcp_tools_for(False)}

        self.assertIn("move_note", write_names)
        self.assertNotIn("move_note", read_names)

    def test_read_only_token_cannot_move(self):
        with self.assertRaises(app_module.McpToolError):
            app_module.run_mcp_tool(self.UID, False, "move_note", {"note_id": "note-1"})

    def test_moves_note_under_given_parent(self):
        moved = {"id": "note-1", "title": "見出し", "parent_id": "parent-1"}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=moved) as move,
        ):
            result = app_module.run_mcp_tool(
                self.UID, True, "move_note", {"note_id": "note-1", "parent_id": "parent-1"}
            )

        self.assertEqual(json.loads(result)["parent_id"], "parent-1")
        move.assert_called_once_with(self.UID, "note-1", "parent-1")

    def test_omitting_parent_id_moves_to_root(self):
        moved = {"id": "note-1", "title": "見出し", "parent_id": None}
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=moved) as move,
        ):
            app_module.run_mcp_tool(self.UID, True, "move_note", {"note_id": "note-1"})

        move.assert_called_once_with(self.UID, "note-1", None)

    def test_cycle_error_is_reported_to_claude(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False}))
        with (
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(
                app_module,
                "move_note_for_uid",
                side_effect=app_module.NoteMoveError("自分自身や、その下にあるメモの中へは移せません。"),
            ),
        ):
            with self.assertRaises(app_module.McpToolError) as raised:
                app_module.run_mcp_tool(
                    self.UID, True, "move_note", {"note_id": "note-1", "parent_id": "child-1"}
                )

        self.assertIn("移せません", str(raised.exception))

    def test_locked_note_cannot_be_moved_when_setting_off(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True}))
        with (
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "get_claude_include_locked_notes", return_value=False),
            patch.object(app_module, "move_note_for_uid") as move,
        ):
            with self.assertRaises(app_module.McpToolError):
                app_module.run_mcp_tool(
                    self.UID, True, "move_note", {"note_id": "note-1", "parent_id": "parent-1"}
                )

        move.assert_not_called()

    def test_missing_note_is_reported_to_claude(self):
        fake_ref = SimpleNamespace(get=lambda: _FakeNoteSnapshot(None))
        with (
            patch.object(app_module, "_note_ref", return_value=fake_ref),
            patch.object(app_module, "move_note_for_uid", return_value=None),
        ):
            with self.assertRaises(app_module.McpToolError):
                app_module.run_mcp_tool(self.UID, True, "move_note", {"note_id": "missing"})


class TodoCompleteApiTests(unittest.TestCase):
    READ_TOKEN = "test-read-token-that-is-long-enough"
    WRITE_TOKEN = "test-write-token-that-is-long-enough"
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.env = {
            "MATOME_TODO_API_UID": self.UID,
            "MATOME_TODO_API_TOKEN_SHA256": hashlib.sha256(
                self.READ_TOKEN.encode("utf-8")
            ).hexdigest(),
            "MATOME_TODO_API_WRITE_TOKEN_SHA256": hashlib.sha256(
                self.WRITE_TOKEN.encode("utf-8")
            ).hexdigest(),
        }

    def test_rejects_missing_token(self):
        with patch.dict(os.environ, self.env, clear=False):
            response = self.client.post("/api/v1/todos/todo-1/complete")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_rejects_read_token_for_write_endpoint(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "_lookup_user_token_uid", return_value=None),
        ):
            response = self.client.post(
                "/api/v1/todos/todo-1/complete",
                headers={"Authorization": f"Bearer {self.READ_TOKEN}"},
            )

        self.assertEqual(response.status_code, 401)

    def test_marks_todo_done_with_write_token(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(
                app_module, "mark_todo_done_for_uid", return_value=True
            ) as mark_done,
        ):
            response = self.client.post(
                "/api/v1/todos/todo-1/complete",
                headers={"Authorization": f"Bearer {self.WRITE_TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"id": "todo-1", "done": True})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        mark_done.assert_called_once_with(self.UID, "todo-1")

    def test_returns_404_when_todo_not_found(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "mark_todo_done_for_uid", return_value=False),
        ):
            response = self.client.post(
                "/api/v1/todos/missing-todo/complete",
                headers={"Authorization": f"Bearer {self.WRITE_TOKEN}"},
            )

        self.assertEqual(response.status_code, 404)

    def test_get_is_not_allowed(self):
        response = self.client.get("/api/v1/todos/todo-1/complete")
        self.assertEqual(response.status_code, 405)

    def test_accepts_per_user_token_without_admin_env_configured(self):
        """管理者用の環境変数が一切なくても、一般ユーザー用トークンで認証できる。"""
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(
                app_module, "_lookup_user_token_uid", return_value="general-user-1"
            ),
            patch.object(app_module, "mark_todo_done_for_uid", return_value=True),
        ):
            response = self.client.post(
                "/api/v1/todos/todo-1/complete",
                headers={"Authorization": "Bearer some-general-user-token"},
            )

        self.assertEqual(response.status_code, 200)


class ClaudeConnectLogicTests(unittest.TestCase):
    """start_claude_connect / exchange_pairing_code の実際のロジックを、フェイクのFirestoreで検証する。"""

    def setUp(self):
        self.fake_db = FakeFirestoreClient()
        self._patcher = patch.object(
            app_module, "get_firestore_client", return_value=self.fake_db
        )
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def test_start_only_creates_pairing_code_not_yet_connected(self):
        # コードを発行しただけの時点では、まだ誰も引き換えていないので
        # 「連携済み」にはならない（トークンも未登録）。これを保証しないと、
        # 発行しただけで画面が「連携済み」と表示され、実際には古いトークンの
        # ままなのに利用者が勘違いする不具合が再発する。
        result = app_module.start_claude_connect("uid-1")

        self.assertEqual(len(result["code"]), app_module._CLAUDE_PAIRING_CODE_LENGTH)
        self.assertTrue(result["code"].isdigit())
        self.assertEqual(result["expires_in"], 600)

        pairing = self.fake_db._collections["pairing_codes"][result["code"]]
        self.assertEqual(pairing["uid"], "uid-1")
        self.assertIn("read_token", pairing)
        self.assertIn("write_token", pairing)

        self.assertNotIn("users", self.fake_db._collections)
        self.assertNotIn("api_tokens", self.fake_db._collections)

    def test_exchange_marks_connected_and_creates_token_hashes(self):
        result = app_module.start_claude_connect("uid-1")
        exchanged = app_module.exchange_pairing_code(result["code"])
        self.assertIsNotNone(exchanged)

        user_doc = self.fake_db._collections["users"]["uid-1"]
        self.assertIn("claude_connected_at", user_doc)
        connections = user_doc["claude_connections"]
        self.assertEqual(len(connections), 1)
        self.assertIn("read_hash", connections[0])
        self.assertIn("write_hash", connections[0])
        self.assertEqual(len(self.fake_db._collections["api_tokens"]), 2)

    def test_exchange_returns_tokens_and_is_single_use(self):
        result = app_module.start_claude_connect("uid-1")
        code = result["code"]

        first = app_module.exchange_pairing_code(code)
        self.assertIsNotNone(first)
        self.assertIn("read_token", first)
        self.assertIn("write_token", first)

        second = app_module.exchange_pairing_code(code)
        self.assertIsNone(second)

    def test_exchange_rejects_expired_code(self):
        code = "99999999"
        self.fake_db._collections.setdefault("pairing_codes", {})[code] = {
            "uid": "uid-1",
            "read_token": "r",
            "write_token": "w",
            "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
        }

        self.assertIsNone(app_module.exchange_pairing_code(code))

    def test_exchange_rejects_unknown_code(self):
        self.assertIsNone(app_module.exchange_pairing_code("00000000"))

    def test_authenticate_todo_request_resolves_uid_from_issued_token(self):
        result = app_module.start_claude_connect("uid-1")
        tokens = app_module.exchange_pairing_code(result["code"])

        read_hash = hashlib.sha256(tokens["read_token"].encode("utf-8")).hexdigest()
        self.assertEqual(
            app_module._lookup_user_token_uid(read_hash, "read"), "uid-1"
        )
        self.assertIsNone(
            app_module._lookup_user_token_uid(read_hash, "write")
        )

    def test_reissuing_keeps_existing_connection_alive(self):
        """登録コマンドを再発行しても、先に登録した端末の連携は生き続ける。

        ここが壊れると、別端末で使いたいだけの人や、コマンドを見失って
        再発行した人の連携が黙って切れる（2026-08-20に実際に起きた）。"""
        first = app_module.issue_claude_mcp_command("uid-1")
        first_hash = hashlib.sha256(first["token"].encode("utf-8")).hexdigest()

        second = app_module.issue_claude_mcp_command("uid-1")
        second_hash = hashlib.sha256(second["token"].encode("utf-8")).hexdigest()

        self.assertNotEqual(first["token"], second["token"])
        self.assertEqual(app_module._lookup_user_token_uid(first_hash, "write"), "uid-1")
        self.assertEqual(app_module._lookup_user_token_uid(second_hash, "write"), "uid-1")
        self.assertEqual(len(app_module.live_claude_connections("uid-1")), 2)

    def test_issue_returns_remove_command_for_already_exists(self):
        result = app_module.issue_claude_mcp_command("uid-1")
        self.assertEqual(result["remove_command"], app_module.MCP_REMOVE_COMMAND)
        self.assertIn("claude mcp remove", result["remove_command"])

    def test_rejects_new_connection_over_the_limit(self):
        for _ in range(app_module._MAX_CLAUDE_CONNECTIONS):
            app_module.issue_claude_mcp_command("uid-1")

        with self.assertRaises(app_module.ClaudeConnectionLimitError):
            app_module.issue_claude_mcp_command("uid-1")

        # 上限で断っても、すでにある連携は1つも壊さない。
        self.assertEqual(
            len(app_module.live_claude_connections("uid-1")),
            app_module._MAX_CLAUDE_CONNECTIONS,
        )

    def test_overview_reports_disconnected_when_tokens_are_gone(self):
        """鍵だけ消えた状態を「連携済み」と表示しないこと。
        画面が実態とずれると、利用者は切れたことに気づけない。"""
        app_module.issue_claude_mcp_command("uid-1")
        self.fake_db._collections["api_tokens"].clear()

        overview = app_module.get_claude_connect_overview("uid-1")

        self.assertFalse(overview["connected"])
        self.assertTrue(overview["disconnected"])
        self.assertEqual(overview["connection_count"], 0)
        self.assertEqual(overview["remove_command"], app_module.MCP_REMOVE_COMMAND)

    def test_overview_is_not_disconnected_for_a_user_who_never_connected(self):
        overview = app_module.get_claude_connect_overview("uid-never")
        self.assertFalse(overview["connected"])
        self.assertFalse(overview["disconnected"])

    def test_old_single_pair_data_still_works(self):
        """一覧形式になる前（1人1組だった頃）に連携した人が、
        再連携なしでそのまま使えること。"""
        read_hash = hashlib.sha256(b"old-read").hexdigest()
        write_hash = hashlib.sha256(b"old-write").hexdigest()
        self.fake_db._collections.setdefault("users", {})["uid-old"] = {
            "claude_connected_at": datetime(2026, 8, 2, tzinfo=timezone.utc),
            "claude_read_token_hash": read_hash,
            "claude_write_token_hash": write_hash,
        }
        tokens = self.fake_db._collections.setdefault("api_tokens", {})
        tokens[read_hash] = {"uid": "uid-old", "type": "read"}
        tokens[write_hash] = {"uid": "uid-old", "type": "write"}

        overview = app_module.get_claude_connect_overview("uid-old")
        self.assertTrue(overview["connected"])
        self.assertEqual(overview["connection_count"], 1)

        # 新しい端末を足しても、古い鍵は生きたまま。
        app_module.issue_claude_mcp_command("uid-old")
        self.assertEqual(app_module._lookup_user_token_uid(read_hash, "read"), "uid-old")
        self.assertEqual(len(app_module.live_claude_connections("uid-old")), 2)

    def test_revoke_deletes_token_hashes(self):
        result = app_module.start_claude_connect("uid-1")
        app_module.exchange_pairing_code(result["code"])
        self.assertEqual(len(self.fake_db._collections["api_tokens"]), 2)

        app_module._revoke_user_tokens("uid-1")

        self.assertEqual(len(self.fake_db._collections["api_tokens"]), 0)


class MarkTodoDoneLogicTests(unittest.TestCase):
    """mark_todo_done_for_uidが、Todo自体だけでなく元メモにもチェックを
    付けることを、フェイクのFirestoreで検証する。"""

    def setUp(self):
        self.fake_db = FakeFirestoreClient()
        self._patcher = patch.object(
            app_module, "get_firestore_client", return_value=self.fake_db
        )
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

        self.fake_db.collection("users").document("uid-1").collection(
            "todos"
        ).document("todo-1").set({"note_id": "note-1", "done": False})
        self.fake_db.collection("users").document("uid-1").collection(
            "notes"
        ).document("note-1").set({"title": "対象メモ", "checked": False})

    def test_marks_note_checked_when_todo_has_note_id(self):
        found = app_module.mark_todo_done_for_uid("uid-1", "todo-1")
        self.assertTrue(found)

        todo = self.fake_db._collections["todos"]["todo-1"]
        self.assertTrue(todo["done"])

        note = self.fake_db._collections["notes"]["note-1"]
        self.assertTrue(note["checked"])
        self.assertIsNotNone(note.get("checked_at"))

    def test_returns_false_for_unknown_todo(self):
        found = app_module.mark_todo_done_for_uid("uid-1", "no-such-todo")
        self.assertFalse(found)

    def test_does_not_error_when_note_id_missing_or_note_deleted(self):
        self.fake_db.collection("users").document("uid-1").collection(
            "todos"
        ).document("todo-2").set({"done": False})  # note_idなし

        found = app_module.mark_todo_done_for_uid("uid-1", "todo-2")
        self.assertTrue(found)
        self.assertTrue(self.fake_db._collections["todos"]["todo-2"]["done"])


class LockedNoteGuardLogicTests(unittest.TestCase):
    """鍵付きメモが、親の削除やTodo完了の「ついで」で変更されないこと。"""

    def setUp(self):
        self.fake_db = FakeFirestoreClient()
        patcher = patch.object(app_module, "get_firestore_client", return_value=self.fake_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        notes = self.fake_db.collection("users").document("uid-1").collection("notes")
        notes.document("parent").set({"title": "親", "parent_id": None})
        notes.document("child").set({"title": "子", "parent_id": "parent"})
        notes.document("grand").set({"title": "孫", "parent_id": "child", "locked": True})
        notes.document("other").set({"title": "別", "parent_id": None})

    def test_subtree_has_locked_note(self):
        self.assertTrue(app_module.subtree_has_locked_note("uid-1", "parent"))
        self.assertFalse(app_module.subtree_has_locked_note("uid-1", "other"))
        # 自分自身が鍵付きでも、子孫にいなければFalse（自分の鍵は別の確認で止める）
        self.assertFalse(app_module.subtree_has_locked_note("uid-1", "grand"))

    def test_complete_todo_does_not_check_locked_note(self):
        todos = self.fake_db.collection("users").document("uid-1").collection("todos")
        todos.document("t1").set({"note_id": "grand", "done": False})
        self.assertTrue(app_module.mark_todo_done_for_uid("uid-1", "t1"))
        self.assertTrue(self.fake_db._collections["todos"]["t1"]["done"])
        self.assertNotIn("checked", self.fake_db._collections["notes"]["grand"])

    def test_complete_todo_does_not_touch_trashed_note(self):
        self.fake_db._collections["notes"]["other"]["deleted"] = True
        todos = self.fake_db.collection("users").document("uid-1").collection("todos")
        todos.document("t2").set({"note_id": "other", "done": False})
        self.assertTrue(app_module.mark_todo_done_for_uid("uid-1", "t2"))
        self.assertNotIn("checked", self.fake_db._collections["notes"]["other"])


class ClaudeConnectApiTests(unittest.TestCase):
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_start_requires_login(self):
        response = self.client.post("/api/v1/claude-connect/start")
        self.assertEqual(response.status_code, 401)

    def test_start_returns_code_for_logged_in_user(self):
        with (
            patch.object(
                app_module, "verify_firebase_id_token", return_value=(self.UID, None)
            ),
            patch.object(
                app_module,
                "start_claude_connect",
                return_value={"code": "12345678", "expires_in": 600},
            ) as start,
        ):
            response = self.client.post(
                "/api/v1/claude-connect/start",
                headers={"Authorization": "Bearer some-id-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"code": "12345678", "expires_in": 600})
        start.assert_called_once_with(self.UID)

    def test_status_requires_login(self):
        response = self.client.get("/api/v1/claude-connect/status")
        self.assertEqual(response.status_code, 401)

    def test_revoke_requires_login(self):
        response = self.client.post("/api/v1/claude-connect/revoke")
        self.assertEqual(response.status_code, 401)

    def test_mcp_command_returns_409_when_over_the_limit(self):
        with (
            patch.object(app_module, "verify_firebase_id_token", return_value=(self.UID, None)),
            patch.object(
                app_module,
                "issue_claude_mcp_command",
                side_effect=app_module.ClaudeConnectionLimitError("連携できるのは5件までです。"),
            ),
        ):
            response = self.client.post(
                "/api/v1/claude-connect/mcp-command",
                headers={"Authorization": "Bearer some-id-token"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("5件までです", response.get_json()["error"])

    def test_exchange_rejects_malformed_code(self):
        response = self.client.post(
            "/api/v1/claude-connect/exchange", json={"code": "abc"}
        )
        self.assertEqual(response.status_code, 400)

    def test_exchange_rejects_unknown_or_expired_code(self):
        with patch.object(app_module, "exchange_pairing_code", return_value=None):
            response = self.client.post(
                "/api/v1/claude-connect/exchange", json={"code": "12345678"}
            )
        self.assertEqual(response.status_code, 404)

    def test_exchange_returns_tokens_for_valid_code(self):
        tokens = {"read_token": "r-token", "write_token": "w-token"}
        with patch.object(app_module, "exchange_pairing_code", return_value=tokens):
            response = self.client.post(
                "/api/v1/claude-connect/exchange", json={"code": "12345678"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), tokens)


class McpStaysConnectedAfterReissueTests(unittest.TestCase):
    """発行済みの端末がMCPを使い続けられることを、HTTPの入口ごと確かめる。

    2026-08-20に、登録コマンドを出し直しただけで登録済みの端末が401になった。
    ロジックだけでなく `/mcp` の応答まで通しで見ておく。"""

    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.fake_db = FakeFirestoreClient()
        patcher = patch.object(app_module, "get_firestore_client", return_value=self.fake_db)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ping(self, token):
        with patch.object(app_module, "record_mcp_connected"):
            return self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                headers={"Authorization": f"Bearer {token}"},
            )

    def test_all_revoke_gives_recovery_instructions(self):
        connection = app_module.issue_claude_mcp_command(self.UID)
        app_module._revoke_user_tokens(self.UID)

        response = self._ping(connection["token"])

        self.assertEqual(response.status_code, 401)
        self.assertIn("連携が切れています", response.get_json()["error"])

    def test_first_device_still_works_after_second_device_is_added(self):
        first = app_module.issue_claude_mcp_command(self.UID)
        self.assertEqual(self._ping(first["token"]).status_code, 200)

        second = app_module.issue_claude_mcp_command(self.UID)

        self.assertEqual(self._ping(first["token"]).status_code, 200)
        self.assertEqual(self._ping(second["token"]).status_code, 200)


class McpServerTests(unittest.TestCase):
    """MCP（Claude Codeから直接つなぐ入口）のJSON-RPC応答。"""

    READ_TOKEN = "test-read-token-that-is-long-enough"
    WRITE_TOKEN = "test-write-token-that-is-long-enough"
    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.env = {
            "MATOME_TODO_API_UID": self.UID,
            "MATOME_TODO_API_TOKEN_SHA256": hashlib.sha256(
                self.READ_TOKEN.encode("utf-8")
            ).hexdigest(),
            "MATOME_TODO_API_WRITE_TOKEN_SHA256": hashlib.sha256(
                self.WRITE_TOKEN.encode("utf-8")
            ).hexdigest(),
        }

    def _post(self, body, token):
        # initializeはFirestoreへ接続時刻を書きに行くので、テストでは止めておく。
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "record_mcp_connected"),
        ):
            return self.client.post(
                "/mcp", json=body, headers={"Authorization": f"Bearer {token}"}
            )

    def test_initialize_records_connection_time(self):
        with (
            patch.dict(os.environ, self.env, clear=False),
            patch.object(app_module, "record_mcp_connected") as record,
        ):
            self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                headers={"Authorization": f"Bearer {self.READ_TOKEN}"},
            )
        record.assert_called_once_with(self.UID)

    def test_rejects_missing_token(self):
        response = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(response.status_code, 401)

    def test_rejects_wrong_token(self):
        with patch.dict(os.environ, self.env, clear=False), patch.object(
            app_module, "_lookup_user_token_uid", return_value=None
        ):
            response = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                headers={"Authorization": "Bearer nope-nope-nope-nope-nope"},
            )
        self.assertEqual(response.status_code, 401)
        self.assertIn("連携が切れています", response.get_json()["error"])

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get("/mcp").status_code, 405)

    def test_initialize_echoes_supported_protocol_version(self):
        response = self._post(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26"}},
            self.READ_TOKEN,
        )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(payload["result"]["serverInfo"]["name"], "matometokiya")

    def test_initialize_includes_instructions(self):
        response = self._post(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, self.READ_TOKEN
        )
        instructions = response.get_json()["result"]["instructions"]
        self.assertIn("まとめときや", instructions)
        # 連携直後にいきなりTodoを取りに行かせないための指示が入っていること
        self.assertIn("いきなりツールを呼ばないでください", instructions)
        self.assertIn("ゴミ箱", instructions)

    def test_initialize_falls_back_for_unknown_version(self):
        response = self._post(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "1999-01-01"}},
            self.READ_TOKEN,
        )
        self.assertEqual(
            response.get_json()["result"]["protocolVersion"],
            app_module.MCP_PROTOCOL_VERSION,
        )

    def test_notification_gets_no_body(self):
        response = self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.READ_TOKEN
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_data(), b"")

    def test_unknown_method_returns_json_rpc_error(self):
        response = self._post({"jsonrpc": "2.0", "id": 7, "method": "wat"}, self.READ_TOKEN)
        payload = response.get_json()
        self.assertEqual(payload["id"], 7)
        self.assertEqual(payload["error"]["code"], -32601)

    def test_read_token_lists_read_tools_only(self):
        response = self._post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.READ_TOKEN)
        names = [tool["name"] for tool in response.get_json()["result"]["tools"]]
        self.assertEqual(names, ["list_notes", "list_todos"])

    def test_write_token_lists_write_tools_too(self):
        response = self._post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.WRITE_TOKEN)
        names = [tool["name"] for tool in response.get_json()["result"]["tools"]]
        self.assertIn("create_note", names)
        self.assertIn("delete_note", names)
        self.assertIn("list_notes", names)

    def test_call_list_notes(self):
        notes = [{"id": "note-1", "title": "見出し", "content": "本文"}]
        with patch.object(app_module, "get_claude_include_locked_notes", return_value=False), \
             patch.object(app_module, "fetch_all_notes_for_uid", return_value=notes) as fetch:
            response = self._post(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "list_notes", "arguments": {}}},
                self.READ_TOKEN,
            )

        result = response.get_json()["result"]
        self.assertFalse(result["isError"])
        self.assertIn("見出し", result["content"][0]["text"])
        fetch.assert_called_once_with(self.UID, False)

    def test_call_create_note_with_read_token_is_rejected(self):
        response = self._post(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "create_note", "arguments": {"title": "x"}}},
            self.READ_TOKEN,
        )
        result = response.get_json()["result"]
        self.assertTrue(result["isError"])
        self.assertIn("書き込み", result["content"][0]["text"])

    def test_call_create_note(self):
        note = {"id": "note-9", "title": "おにぎり", "content": "説明", "parent_id": None}
        with patch.object(app_module, "create_note_for_uid", return_value=note) as create:
            response = self._post(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "create_note", "arguments": {"title": "おにぎり", "content": "説明"}}},
                self.WRITE_TOKEN,
            )

        result = response.get_json()["result"]
        self.assertFalse(result["isError"])
        self.assertIn("note-9", result["content"][0]["text"])
        create.assert_called_once_with(self.UID, "おにぎり", "説明", None)

    def test_call_delete_note_moves_to_trash(self):
        with patch.object(
            app_module, "_note_ref",
            return_value=SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": False})),
        ), patch.object(app_module, "subtree_has_locked_note", return_value=False), \
                patch.object(app_module, "delete_note_for_uid", return_value=True) as delete:
            response = self._post(
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "delete_note", "arguments": {"note_id": "note-1"}}},
                self.WRITE_TOKEN,
            )

        result = response.get_json()["result"]
        self.assertFalse(result["isError"])
        self.assertIn("moved_to_trash", result["content"][0]["text"])
        delete.assert_called_once_with(self.UID, "note-1")

    def test_call_delete_note_blocks_locked_note(self):
        with patch.object(
            app_module, "_note_ref",
            return_value=SimpleNamespace(get=lambda: _FakeNoteSnapshot({"locked": True})),
        ), patch.object(app_module, "get_claude_include_locked_notes", return_value=False), \
             patch.object(app_module, "delete_note_for_uid") as delete:
            response = self._post(
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "delete_note", "arguments": {"note_id": "note-1"}}},
                self.WRITE_TOKEN,
            )

        result = response.get_json()["result"]
        self.assertTrue(result["isError"])
        self.assertIn("鍵付き", result["content"][0]["text"])
        delete.assert_not_called()

    def test_call_update_note_requires_a_field(self):
        response = self._post(
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
             "params": {"name": "update_note", "arguments": {"note_id": "note-1"}}},
            self.WRITE_TOKEN,
        )
        result = response.get_json()["result"]
        self.assertTrue(result["isError"])


class ClaudeConnectMcpCommandTests(unittest.TestCase):
    """MCP登録コマンドの発行（ログイン中の本人のみ）。"""

    UID = "firebase-user-123"

    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_requires_login(self):
        response = self.client.post("/api/v1/claude-connect/mcp-command")
        self.assertEqual(response.status_code, 401)

    def test_returns_command_for_logged_in_user(self):
        issued = {
            "command": "claude mcp add --scope user ...",
            "token": "w-token",
            "connected_at": "2026-08-19T00:00:00+00:00",
        }
        with (
            patch.object(
                app_module, "verify_firebase_id_token", return_value=(self.UID, None)
            ),
            patch.object(app_module, "issue_claude_mcp_command", return_value=issued) as issue,
        ):
            response = self.client.post(
                "/api/v1/claude-connect/mcp-command",
                headers={"Authorization": "Bearer some-id-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), issued)
        issue.assert_called_once_with(self.UID)

    def test_command_includes_user_scope_and_endpoint(self):
        command = app_module.build_mcp_add_command("secret-token")
        self.assertIn("--scope user", command)
        self.assertIn("--transport http", command)
        self.assertIn(f"{app_module.SITE_URL}/mcp", command)
        self.assertIn('--header "Authorization: Bearer secret-token"', command)



class McpNoteFilterTests(unittest.TestCase):
    """list_notes の絞り込みと、画像の省略（2026-10-18）。全メモの本文が約500万文字あり、
    そのほとんどが本文に貼られた画像（base64）だったため。"""

    IMG = "data:image/png;base64," + "A" * 400

    def _notes(self):
        return [
            {"id": "r", "parent_id": None, "title": "同期テスト", "content": "<div>本文</div>", "path": []},
            {"id": "a", "parent_id": "r", "title": "子A", "content": f'<img src="{self.IMG}">メモ', "path": ["同期テスト"]},
            {"id": "b", "parent_id": "a", "title": "孫B", "content": "麻雀の話", "path": ["同期テスト", "子A"]},
            {"id": "x", "parent_id": None, "title": "別のメモ", "content": "関係ない", "path": []},
        ]

    def test_no_arguments_returns_all_with_images_stripped(self):
        out = app_module.filter_notes_for_mcp(self._notes(), {})
        self.assertEqual([n["id"] for n in out], ["r", "a", "b", "x"])
        self.assertNotIn("base64", out[1]["content"])
        self.assertIn(app_module._INLINE_IMAGE_MARK, out[1]["content"])

    def test_query_matches_title_content_and_path(self):
        self.assertEqual([n["id"] for n in app_module.filter_notes_for_mcp(self._notes(), {"query": "麻雀"})], ["b"])
        self.assertEqual([n["id"] for n in app_module.filter_notes_for_mcp(self._notes(), {"query": "子a"})], ["a", "b"])

    def test_query_does_not_match_inside_image_data(self):
        self.assertEqual(app_module.filter_notes_for_mcp(self._notes(), {"query": "AAAA"}), [])

    def test_note_id_returns_subtree(self):
        out = app_module.filter_notes_for_mcp(self._notes(), {"note_id": "r"})
        self.assertEqual([n["id"] for n in out], ["r", "a", "b"])

    def test_titles_only_and_limit(self):
        out = app_module.filter_notes_for_mcp(self._notes(), {"titles_only": True, "limit": 2})
        self.assertEqual(len(out), 2)
        self.assertNotIn("content", out[0])
        self.assertEqual(out[0]["title"], "同期テスト")

    def test_limit_given_as_string(self):
        self.assertEqual(len(app_module.filter_notes_for_mcp(self._notes(), {"limit": "2"})), 2)

    def test_limit_through_mcp_call(self):
        with patch.object(app_module, "get_claude_include_locked_notes", return_value=False), \
             patch.object(app_module, "fetch_all_notes_for_uid", return_value=self._notes()):
            text = app_module.run_mcp_tool("uid", False, "list_notes", {"limit": 1, "titles_only": True})
        self.assertEqual(json.loads(text)["count"], 1)

    def test_original_notes_are_not_changed(self):
        notes = self._notes()
        app_module.filter_notes_for_mcp(notes, {"titles_only": True})
        self.assertIn("content", notes[0])
        self.assertIn("base64", notes[1]["content"])


class McpUpdateNoteImageGuardTests(unittest.TestCase):
    """画像の貼ってあるメモの本文を、画像が減る形で書き換えさせない。"""

    IMG = "data:image/png;base64," + "B" * 200

    def _run(self, existing_content, new_content):
        snap = _FakeSnapshot({"content": existing_content, "title": "t"})
        ref = MagicMock()
        ref.get.return_value = snap
        with patch.object(app_module, "_note_ref", return_value=ref), \
             patch.object(app_module, "_mcp_require_unlocked_note", return_value=None), \
             patch.object(app_module, "update_note_for_uid", return_value={"title": "t", "checked": False}) as upd:
            try:
                app_module.run_mcp_tool("uid", True, "update_note", {"note_id": "n1", "content": new_content})
                return upd.called, None
            except app_module.McpToolError as e:
                return upd.called, str(e)

    def test_rejects_content_that_drops_images(self):
        called, err = self._run(f'<img src="{self.IMG}">本文', "本文だけ")
        self.assertFalse(called)
        self.assertIn("画像", err)

    def test_rejects_content_with_the_omitted_mark(self):
        called, err = self._run(f'<img src="{self.IMG}">本文', f'<img src="{app_module._INLINE_IMAGE_MARK}">本文を直した')
        self.assertFalse(called)

    def test_allows_notes_without_images(self):
        called, err = self._run("ふつうの本文", "書き換えた本文")
        self.assertTrue(called)
        self.assertIsNone(err)

    def test_allows_keeping_the_same_images(self):
        called, err = self._run(f'<img src="{self.IMG}">本文', f'<img src="{self.IMG}">本文を直した')
        self.assertTrue(called)


if __name__ == "__main__":
    unittest.main()
