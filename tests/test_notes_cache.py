"""全メモの読み取りを短い間だけ使い回す仕組み（Firestoreの読み取り回数を抑える）のテスト。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import app as app_module


def _doc(doc_id, data):
    return SimpleNamespace(id=doc_id, to_dict=lambda d=data: dict(d))


class _Snapshot:
    def __init__(self, data):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _NotesCollection:
    """notesコレクションの偽物。stream・document().get・where().stream の回数を数える。"""

    def __init__(self, notes):
        self.notes = notes
        self.stream_calls = 0
        self.get_calls = 0
        self.where_calls = 0

    def stream(self):
        self.stream_calls += 1
        return [_doc(k, v) for k, v in self.notes.items()]

    def document(self, note_id):
        collection = self

        class _Ref:
            def get(self_inner):
                collection.get_calls += 1
                return _Snapshot(collection.notes.get(note_id))

        return _Ref()

    def where(self, filter):
        self.where_calls += 1
        parent = filter.value
        children = [_doc(k, v) for k, v in self.notes.items() if v.get("parent_id") == parent]
        return SimpleNamespace(stream=lambda: children)


def _client_with(notes_collection, todos=None):
    todos_collection = MagicMock()
    todos_collection.where.return_value.stream.return_value = [_doc(k, v) for k, v in (todos or {}).items()]
    user_ref = MagicMock()
    user_ref.collection.side_effect = lambda name: notes_collection if name == "notes" else todos_collection
    client = MagicMock()
    client.collection.return_value.document.return_value = user_ref
    return client


NOTES = {
    "root": {"title": "制作", "parent_id": None, "order": 1000},
    "app": {"title": "まとめときや", "parent_id": "root", "order": 1000},
    "todo-note": {"title": "直すこと", "parent_id": "app", "order": 1000, "content": "本文"},
    "child": {"title": "子メモ", "parent_id": "todo-note", "order": 1000, "content": "子の本文"},
    "other": {"title": "関係ないメモ", "parent_id": "root", "order": 2000},
}


class NotesCacheTests(unittest.TestCase):
    def setUp(self):
        app_module._user_notes_cache.clear()

    def tearDown(self):
        app_module._user_notes_cache.clear()

    def test_second_list_within_ttl_does_not_read_again(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            first = app_module.fetch_all_notes_for_uid("u1")
            second = app_module.fetch_all_notes_for_uid("u1")
        self.assertEqual(notes.stream_calls, 1)
        self.assertEqual(first, second)

    def test_reads_again_after_ttl(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)), \
             patch.object(app_module.time, "monotonic", side_effect=[0.0, 1000.0]):
            app_module._user_note_documents("u1")
            app_module._user_note_documents("u1")
        self.assertEqual(notes.stream_calls, 2)

    def test_forget_after_write_reads_again(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            app_module._user_note_documents("u1")
            app_module._forget_user_notes_cache("u1")
            app_module._user_note_documents("u1")
        self.assertEqual(notes.stream_calls, 2)

    def test_caller_changes_do_not_leak_into_cache(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            documents = app_module._user_note_documents("u1")
            documents[0][1]["title"] = "書き換え"
            again = dict(app_module._user_note_documents("u1"))
        self.assertEqual(again["root"]["title"], "制作")

    def test_todos_read_only_needed_notes_when_cache_is_cold(self):
        notes = _NotesCollection(dict(NOTES))
        todos = {"t1": {"note_id": "todo-note", "done": False, "created_at": "2026-12-14T10:00:00"}}
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes, todos)):
            result = app_module.fetch_incomplete_todos_for_uid("u1")
        self.assertEqual(notes.stream_calls, 0)
        self.assertEqual(notes.get_calls, 3)  # メモ本体・親・その上
        self.assertEqual(result[0]["content"], "直すこと")
        self.assertEqual(result[0]["path"], ["制作", "まとめときや"])
        self.assertEqual(result[0]["project"], "制作")
        self.assertEqual(result[0]["children"], [{"title": "子メモ", "content": "子の本文"}])

    def test_todos_use_cache_when_warm(self):
        notes = _NotesCollection(dict(NOTES))
        todos = {"t1": {"note_id": "todo-note", "done": False, "created_at": "2026-12-14T10:00:00"}}
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes, todos)):
            app_module.fetch_all_notes_for_uid("u1")
            result = app_module.fetch_incomplete_todos_for_uid("u1")
        self.assertEqual(notes.stream_calls, 1)
        self.assertEqual(notes.get_calls, 0)
        self.assertEqual(result[0]["path"], ["制作", "まとめときや"])

    def test_list_notes_with_note_id_reads_only_subtree(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            result = app_module.subtree_notes_for_mcp("u1", {"note_id": "app"}, include_locked=False)
            result = app_module.filter_notes_for_mcp(result, {"note_id": "app"})
        self.assertEqual(notes.stream_calls, 0)
        self.assertEqual({n["id"] for n in result}, {"app", "todo-note", "child"})
        by_id = {n["id"]: n for n in result}
        self.assertEqual(by_id["child"]["path"], ["制作", "まとめときや", "直すこと"])

    def test_subtree_skips_deleted_branch(self):
        data = dict(NOTES)
        data["todo-note"] = dict(NOTES["todo-note"], deleted=True)
        notes = _NotesCollection(data)
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            result = app_module.subtree_notes_for_mcp("u1", {"note_id": "app"}, include_locked=False)
            result = app_module.filter_notes_for_mcp(result, {"note_id": "app"})
        self.assertEqual({n["id"] for n in result}, {"app"})

    def test_list_notes_with_note_id_uses_cache_when_warm(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            app_module._user_note_documents("u1")
            self.assertIsNone(app_module.subtree_notes_for_mcp("u1", {"note_id": "app"}, include_locked=False))

    def test_next_order_reads_only_siblings_when_cache_is_cold(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            order = app_module._next_order_for_new_note("u1", "root")
        self.assertEqual(notes.stream_calls, 0)
        self.assertEqual(notes.where_calls, 1)
        self.assertEqual(order, 3000)  # 兄弟の最大2000 + 1000

    def test_next_order_uses_cache_when_warm(self):
        notes = _NotesCollection(dict(NOTES))
        with patch.object(app_module, "get_firestore_client", return_value=_client_with(notes)):
            app_module._user_note_documents("u1")
            order = app_module._next_order_for_new_note("u1", "root")
        self.assertEqual(notes.where_calls, 0)
        self.assertEqual(order, 3000)


class FirestoreQuotaTests(unittest.TestCase):
    def test_token_check_quota_returns_503_with_message(self):
        from google.api_core.exceptions import ResourceExhausted

        with app_module.app.test_request_context():
            body, status, headers = app_module._token_check_failed_response(ResourceExhausted("Quota exceeded."))
        self.assertEqual(status, 503)
        self.assertIn("17時", body.get_json()["error"])

    def test_other_errors_keep_502(self):
        with app_module.app.test_request_context():
            body, status, _ = app_module._token_check_failed_response(RuntimeError("x"))
        self.assertEqual(status, 502)


if __name__ == "__main__":
    unittest.main()
