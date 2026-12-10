"""有料プラン（Stripe）のテスト。Stripeとデータベースは偽物に差し替える。"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import app as app_module

ENV = {
    "STRIPE_SECRET_KEY": "sk_test_dummy",
    "STRIPE_PRICE_ID": "price_dummy",
    "STRIPE_WEBHOOK_SECRET": "whsec_dummy",
    "CLAUDE_AGENT_OWNER_UID": "owner",
}
NOW = datetime.now(timezone.utc)


def pro_data(days=10, status="active"):
    return {"subscription": {"status": status, "current_period_end": NOW + timedelta(days=days)}}


class PlanJudgement(unittest.TestCase):
    def test_not_enabled_without_stripe_settings(self):
        with patch.dict(os.environ, {k: "" for k in ENV}):
            self.assertFalse(app_module.billing_enabled())
            # 設定が無いうちは今までどおり（上限50回・Claude連携は誰でも）
            self.assertEqual(app_module.assistant_daily_limit("u", {}), app_module._ASSISTANT_DAILY_LIMIT)
            self.assertTrue(app_module.claude_connect_allowed("u"))

    def test_pro_when_active_and_in_period(self):
        with patch.dict(os.environ, ENV):
            self.assertTrue(app_module.is_pro_user("u", pro_data()))
            self.assertTrue(app_module.is_pro_user("u", pro_data(status="trialing")))

    def test_not_pro_when_canceled_expired_or_missing(self):
        with patch.dict(os.environ, ENV):
            self.assertFalse(app_module.is_pro_user("u", pro_data(status="canceled")))
            self.assertFalse(app_module.is_pro_user("u", pro_data(days=-1)))
            self.assertFalse(app_module.is_pro_user("u", pro_data(status="past_due")))
            self.assertFalse(app_module.is_pro_user("u", {}))

    def test_operator_is_always_pro(self):
        with patch.dict(os.environ, ENV):
            self.assertTrue(app_module.is_pro_user("owner", {}))

    def test_ai_limit_by_plan(self):
        with patch.dict(os.environ, ENV):
            self.assertEqual(app_module.assistant_daily_limit("u", {}), app_module._ASSISTANT_FREE_DAILY_LIMIT)
            self.assertEqual(app_module.assistant_daily_limit("u", pro_data()), app_module._ASSISTANT_PRO_DAILY_LIMIT)
            self.assertGreater(app_module._ASSISTANT_PRO_DAILY_LIMIT, app_module._ASSISTANT_FREE_DAILY_LIMIT)

    def test_claude_connect_rules(self):
        launch = NOW - timedelta(days=1)
        env = {**ENV, "PRO_LAUNCH_AT": launch.isoformat()}
        old_user = {"claude_connections": [{"read_hash": "a", "created_at": launch - timedelta(days=30)}]}
        new_user = {"claude_connections": [{"read_hash": "b", "created_at": launch + timedelta(hours=1)}]}
        with patch.dict(os.environ, env):
            for data, expected in [({}, False), (old_user, True), (new_user, False), (pro_data(), True)]:
                with patch.object(app_module, "_read_user_data", return_value=data):
                    self.assertEqual(app_module.claude_connect_allowed("u"), expected, data)
            self.assertTrue(app_module.claude_connect_allowed("owner"))

    def test_grandfathering_needs_launch_date(self):
        old_user = {"claude_connections": [{"read_hash": "c", "created_at": NOW - timedelta(days=30)}]}
        with patch.dict(os.environ, {**ENV, "PRO_LAUNCH_AT": ""}), \
             patch.object(app_module, "_read_user_data", return_value=old_user):
            self.assertFalse(app_module.claude_connect_allowed("u"))


class FreePlanLimits(unittest.TestCase):
    """2026-12-10 決定：無料でできることを絞る（メモ100件・AIで作る1日1回など）。"""

    def test_free_limits_values(self):
        limits = app_module.free_plan_limits()
        self.assertEqual(limits["notes"], 100)
        self.assertEqual(limits["mindmaps"], 1)
        self.assertEqual(limits["quick_memos"], 5)
        self.assertEqual(limits["history_days"], 3)
        self.assertEqual(limits["ai_assistant"], 3)
        self.assertEqual(limits["ai_generate"], 1)

    def test_ai_generate_limit_by_plan(self):
        with patch.dict(os.environ, ENV):
            self.assertEqual(app_module.ai_generate_daily_limit("u", {}), app_module.FREE_AI_GENERATE_DAILY_LIMIT)
            self.assertEqual(app_module.ai_generate_daily_limit("u", pro_data()), app_module._AI_GENERATE_DAILY_LIMIT)
            self.assertEqual(app_module.ai_generate_daily_limit("owner", {}), app_module._AI_GENERATE_DAILY_LIMIT)
        with patch.dict(os.environ, {k: "" for k in ENV}):
            # 課金の設定が無いうちは今までどおり
            self.assertEqual(app_module.ai_generate_daily_limit("u", {}), app_module._AI_GENERATE_DAILY_LIMIT)

    def test_note_limit_only_for_free_users(self):
        with patch.dict(os.environ, ENV):
            with patch.object(app_module, "_read_user_data", return_value={}), \
                 patch.object(app_module, "count_active_notes", return_value=100):
                self.assertTrue(app_module.note_limit_reached("u"))
            with patch.object(app_module, "_read_user_data", return_value={}), \
                 patch.object(app_module, "count_active_notes", return_value=99):
                self.assertFalse(app_module.note_limit_reached("u"))
            with patch.object(app_module, "_read_user_data", return_value=pro_data()), \
                 patch.object(app_module, "count_active_notes", return_value=500):
                self.assertFalse(app_module.note_limit_reached("u"))
        with patch.dict(os.environ, {k: "" for k in ENV}), \
             patch.object(app_module, "count_active_notes", return_value=500):
            self.assertFalse(app_module.note_limit_reached("u"))

    def test_assistant_cannot_create_note_over_limit(self):
        with patch.object(app_module, "note_limit_reached", return_value=True), \
             patch.object(app_module, "run_mcp_tool") as run:
            with self.assertRaises(app_module.McpToolError):
                app_module.run_assistant_tool("u", "create_note", {"title": "x"}, [])
            run.assert_not_called()


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        self.auth = patch.object(app_module, "verify_firebase_id_token", return_value=("u", None))
        self.auth.start()
        self.addCleanup(self.auth.stop)

    def test_requires_login(self):
        self.auth.stop()
        self.assertEqual(self.client.get("/api/v1/billing/status").status_code, 401)
        self.auth.start()

    def test_checkout_unavailable_without_settings(self):
        with patch.dict(os.environ, {k: "" for k in ENV}):
            self.assertEqual(self.client.post("/api/v1/billing/checkout").status_code, 503)

    def test_checkout_returns_url_and_ties_to_user(self):
        stripe = MagicMock()
        stripe.checkout.Session.create.return_value = {"url": "https://checkout.example/x"}
        with patch.dict(os.environ, ENV), \
             patch.object(app_module, "_read_user_data", return_value={}), \
             patch.object(app_module, "_stripe", return_value=stripe):
            res = self.client.post("/api/v1/billing/checkout")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["url"], "https://checkout.example/x")
        kwargs = stripe.checkout.Session.create.call_args.kwargs
        self.assertEqual(kwargs["client_reference_id"], "u")
        self.assertEqual(kwargs["subscription_data"], {"metadata": {"uid": "u"}})
        self.assertEqual(kwargs["mode"], "subscription")

    def test_checkout_refused_when_already_pro(self):
        with patch.dict(os.environ, ENV), patch.object(app_module, "_read_user_data", return_value=pro_data()):
            self.assertEqual(self.client.post("/api/v1/billing/checkout").status_code, 409)

    def test_portal_needs_customer(self):
        with patch.dict(os.environ, ENV), patch.object(app_module, "_read_user_data", return_value={}):
            self.assertEqual(self.client.post("/api/v1/billing/portal").status_code, 404)

    def test_status(self):
        with patch.dict(os.environ, ENV), patch.object(app_module, "_read_user_data", return_value=pro_data()):
            data = self.client.get("/api/v1/billing/status").get_json()
        self.assertEqual(data["plan"], "pro")
        self.assertEqual(data["price_yen"], 300)
        self.assertTrue(data["enabled"])

    def test_claude_connect_blocked_for_free_user(self):
        with patch.object(app_module, "claude_connect_allowed", return_value=False), \
             patch.object(app_module, "issue_claude_mcp_command") as issue:
            res = self.client.post("/api/v1/claude-connect/mcp-command")
        self.assertEqual(res.status_code, 402)
        issue.assert_not_called()

    def test_mcp_blocked_for_free_user(self):
        with patch.object(app_module, "authenticate_mcp_request", return_value=("u", True, None)), \
             patch.object(app_module, "claude_connect_allowed", return_value=False):
            res = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(res.status_code, 402)


class RestApiPlanCheck(unittest.TestCase):
    """/mcp だけでなく、REST API（/api/v1/notes など）でも有料プランを確かめる。"""

    def setUp(self):
        self.client = app_module.app.test_client()

    def test_lapsed_user_token_gets_402(self):
        with patch.dict(os.environ, ENV), \
             patch.object(app_module, "_lookup_user_token_uid", return_value="u"), \
             patch.object(app_module, "claude_connect_allowed", return_value=False), \
             patch.object(app_module, "fetch_all_notes_for_uid") as fetch:
            res = self.client.get("/api/v1/notes", headers={"Authorization": "Bearer some-user-token"})
        self.assertEqual(res.status_code, 402)
        fetch.assert_not_called()


class Webhook(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def _post(self, stripe):
        with patch.dict(os.environ, ENV), patch.object(app_module, "_stripe", return_value=stripe), \
             patch.object(app_module, "save_subscription") as save:
            res = self.client.post("/api/v1/billing/webhook", data=b"{}", headers={"Stripe-Signature": "t"})
        return res, save

    def test_bad_signature_rejected(self):
        stripe = MagicMock()
        stripe.Webhook.construct_event.side_effect = ValueError("bad")
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 400)
        save.assert_not_called()

    def test_checkout_completed_saves_subscription(self):
        stripe = MagicMock()
        stripe.Webhook.construct_event.return_value = {
            "type": "checkout.session.completed",
            "data": {"object": {"mode": "subscription", "client_reference_id": "u", "subscription": "sub_1"}},
        }
        stripe.Subscription.retrieve.return_value = {"id": "sub_1", "status": "active"}
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 200)
        save.assert_called_once_with("u", {"id": "sub_1", "status": "active"})

    def test_subscription_deleted_uses_metadata_uid(self):
        stripe = MagicMock()
        sub = {"id": "sub_1", "status": "canceled", "metadata": {"uid": "u"}}
        stripe.Webhook.construct_event.return_value = {"type": "customer.subscription.deleted", "data": {"object": sub}}
        stripe.Subscription.retrieve.return_value = sub
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 200)
        save.assert_called_once_with("u", sub)

    def test_subscription_event_saves_latest_state_not_event_snapshot(self):
        """通知が遅れて届いても、古い状態で上書きしない（最新を取り直して保存する）。"""
        stripe = MagicMock()
        stale = {"id": "sub_1", "status": "incomplete", "metadata": {"uid": "u"}}
        latest = {"id": "sub_1", "status": "active", "metadata": {"uid": "u"}}
        stripe.Webhook.construct_event.return_value = {"type": "customer.subscription.created", "data": {"object": stale}}
        stripe.Subscription.retrieve.return_value = latest
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 200)
        stripe.Subscription.retrieve.assert_called_once_with("sub_1")
        save.assert_called_once_with("u", latest)

    def test_stripe_object_without_get_is_handled(self):
        """新しいstripeライブラリのデータは.get()が使えない。to_dict()で辞書に直して読む。"""

        class StripeLike:
            def __init__(self, data):
                self._data = data

            def to_dict(self):
                return self._data

            def get(self, *_):
                raise AttributeError("'get' is a dict method, but a Subscription is not a dict")

        sub = {"id": "sub_1", "status": "active", "metadata": {"uid": "u"}}
        stripe = MagicMock()
        stripe.Webhook.construct_event.return_value = StripeLike(
            {"type": "customer.subscription.updated", "data": {"object": sub}})
        stripe.Subscription.retrieve.return_value = StripeLike(sub)
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 200)
        save.assert_called_once_with("u", sub)

    def test_unrelated_event_is_ignored(self):
        stripe = MagicMock()
        stripe.Webhook.construct_event.return_value = {"type": "invoice.paid", "data": {"object": {}}}
        res, save = self._post(stripe)
        self.assertEqual(res.status_code, 200)
        save.assert_not_called()

    def test_period_end_read_from_items_in_new_api(self):
        sub = {"items": {"data": [{"current_period_end": 1900000000}]}}
        self.assertEqual(app_module._subscription_period_end(sub), 1900000000)


if __name__ == "__main__":
    unittest.main()
