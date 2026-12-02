"""Rawaabit stack layer (rawaabit/rawaabit_stack.py): Frappe CRM, n8n, Postiz, Chatwoot,
SearXNG and GBrain as connectors.

What these tests hold the layer to (RAWAABIT.md):
  * a stack key goes only to the base URL in its own variable (https; http only on localhost);
  * the CRM and Chatwoot are read-only and return counts, never contact details;
  * no lead write and no DELETE request exists anywhere in the layer;
  * Postiz posts are created as drafts, and every write stops at the approval gate first.

Only the network (urlopen) is mocked; requests are built by the real resolver and executor.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import PLUGIN_ROOT, SCRIPTS_DIR, import_script  # noqa: E402

sys.path.insert(0, str(SCRIPTS_DIR))
import _connector_registry as registry  # noqa: E402
import connector_executor as ce  # noqa: E402
import connector_resolver as cr  # noqa: E402

sys.path.insert(0, str(PLUGIN_ROOT / "rawaabit"))
import rawaabit_stack as stack  # noqa: E402

BRAND = "alrawaabit"
STACK = ["frappe-crm", "n8n", "postiz", "chatwoot", "searxng"]
ENV = {
    "ERPNEXT_URL": "https://erp.stack.example", "ERPNEXT_API_TOKEN": "erp-key:erp-secret",
    "N8N_WEBHOOK_URL": "https://n8n.stack.example/webhook", "N8N_WEBHOOK_TOKEN": "n8n-token-1",
    "POSTIZ_API_URL": "https://postiz.stack.example/api", "POSTIZ_API_KEY": "postiz-key-1",
    "CHATWOOT_URL": "https://chat.stack.example", "CHATWOOT_ACCOUNT_ID": "1",
    "CHATWOOT_API_TOKEN": "cw-token-1",
    "SEARXNG_URL": "https://search.stack.example",
    "UNRELATED_SECRET": "must-not-leak",
}
SECRETS = ["erp-key:erp-secret", "n8n-token-1", "postiz-key-1", "cw-token-1", "must-not-leak"]


class _Resp:
    def __init__(self, body=b'{"data": []}', status=200):
        self.status, self._body = status, body

    def read(self):
        return self._body

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class StackCase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        (self.home / "brands" / BRAND).mkdir(parents=True)
        mock.patch.dict(os.environ, {"CLAUDE_MARKETING_HOME": str(self.home), **ENV}).start()
        mock.patch.object(cr, "_load_mcp_json", return_value={}).start()
        mock.patch.object(cr, "BRANDS_DIR", self.home / "brands").start()
        self.urlopen = mock.patch.object(ce.urllib.request, "urlopen", return_value=_Resp()).start()

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.home, ignore_errors=True)

    def run_exec(self, action, data=None, env=None, **kw):
        return ce.execute_action(action, BRAND, execute=True, env=dict(env or ENV), data=data,
                                 log_to_tracker=False, **kw)

    def sent(self):
        self.assertEqual(self.urlopen.call_count, 1)
        return self.urlopen.call_args[0][0]

    def assert_no_secret(self, obj):
        text = json.dumps(obj, default=str)
        for secret in SECRETS:
            self.assertNotIn(secret, text)


class TestBaseUrlCheck(unittest.TestCase):
    def test_accepts_https_and_localhost_http(self):
        self.assertEqual(stack.selfhosted_base("https://erp.example.com/"), "https://erp.example.com")
        self.assertEqual(stack.selfhosted_base("https://n8n.example.com/webhook/"), "https://n8n.example.com/webhook")
        self.assertEqual(stack.selfhosted_base("https://erp.example.com:8443"), "https://erp.example.com:8443")
        self.assertEqual(stack.selfhosted_base("http://localhost:8080"), "http://localhost:8080")
        self.assertEqual(stack.selfhosted_base("http://127.0.0.1:8888"), "http://127.0.0.1:8888")

    def test_refuses_anything_a_key_should_not_follow(self):
        for bad in ("http://erp.example.com", "https://user:pw@erp.example.com", "https://user@erp.example.com",
                    "https://erp.example.com/?x=1", "https://erp.example.com/#f", "https://erp.example.com/a/../b",
                    "ftp://erp.example.com", "erp.example.com", "", "https://", "https://exa mple.com",
                    "https://erp.example.com/{q}", "javascript:alert(1)"):
            with self.subTest(bad=bad):
                self.assertIsNone(stack.selfhosted_base(bad))

    def test_check_url_keeps_requests_under_the_base(self):
        stack.check_url("frappe-crm", "https://erp.stack.example/api/resource/CRM%20Lead", ENV)
        stack.check_url("slack", "https://anything.example", ENV)  # not a stack connector: no-op
        for url in ("https://erp.stack.example.evil.example/api", "https://evil.example/api",
                    "https://erp.stack.exampleX/api"):
            with self.subTest(url=url), self.assertRaises(stack.StackHostRefused):
                stack.check_url("frappe-crm", url, ENV)
        with self.assertRaises(stack.StackHostRefused):
            stack.check_url("frappe-crm", "https://erp.stack.example/api", {})


class TestRegistryAndProfiles(unittest.TestCase):
    def test_every_stack_connector_is_in_the_catalog_with_a_profile(self):
        names = set(registry.CONNECTOR_REGISTRY[stack.CATEGORY]["connectors"])
        self.assertEqual(names, set(STACK) | {"gbrain"})
        for name in names:
            self.assertIn(name, ce.EXECUTE_PROFILES, name)
            self.assertEqual(registry.find_connector_category(name), stack.CATEGORY)
        self.assertTrue(ce.EXECUTE_PROFILES["gbrain"].get("oauth_only"))
        for name in STACK:
            self.assertIn(name, ce.list_executable_connectors())

    def test_crm_chatwoot_and_searxng_are_read_only(self):
        for name in ("frappe-crm", "chatwoot", "searxng"):
            self.assertTrue(registry.is_read_only(name), name)
        self.assertFalse(registry.is_read_only("postiz"))
        self.assertFalse(registry.is_read_only("n8n"))

    def test_selfhosted_is_configured_only_with_every_variable(self):
        info = registry.find_connector("chatwoot")
        with mock.patch.dict(os.environ, ENV):
            self.assertTrue(registry.is_connector_configured("chatwoot", info, {})[0])
        partial = {k: v for k, v in ENV.items() if k != "CHATWOOT_ACCOUNT_ID"}
        with mock.patch.dict(os.environ, partial, clear=True):
            configured, evidence = registry.is_connector_configured("chatwoot", info, {})
        self.assertFalse(configured)
        self.assertFalse(evidence["env_vars_set"]["CHATWOOT_ACCOUNT_ID"])

    def test_base_url_variables_are_checked_pieces(self):
        for connector, var in stack.BASE_VAR.items():
            self.assertIn(var, ce.HOST_PIECES, var)
        for connector, template in stack.PROBES.items():
            self.assertTrue(template.startswith("{" + stack.BASE_VAR[connector] + "}"), template)


class TestNoLeadWriteNoDelete(unittest.TestCase):
    def test_no_delete_and_no_crm_write_anywhere_in_the_layer(self):
        text = (PLUGIN_ROOT / "rawaabit" / "rawaabit_stack.py").read_text(encoding="utf-8")
        self.assertNotIn('"DELETE"', text)
        self.assertNotIn('"PUT"', text)
        for action_id, spec in stack.NEW_ACTIONS.items():
            if "frappe-crm" in spec["candidate_connectors"]({}):
                self.assertEqual(spec["operation"], "read", action_id)

    def test_write_actions_never_pick_a_read_only_connector(self):
        with mock.patch.dict(os.environ, ENV), mock.patch.object(cr, "_load_mcp_json", return_value={}):
            res = cr.resolve_action("create-campaign", BRAND)
        status = {c.get("connector"): c.get("status") for c in res.get("candidate_status", [])}
        self.assertNotIn("frappe-crm", status)  # not a candidate for CRM writes at all


class TestReads(StackCase):
    def test_lead_funnel_reads_counts_by_status_with_token_auth(self):
        res = self.run_exec("crm-lead-funnel")
        self.assertEqual(res["chosen_connector"], "frappe-crm")
        self.assertTrue(res["execution"]["success"], res)
        req = self.sent()
        self.assertEqual(req.get_method(), "GET")
        self.assertTrue(req.full_url.startswith("https://erp.stack.example/api/resource/CRM%20Lead?"))
        self.assertIn("group_by=status", req.full_url)
        self.assertIn("count%28name%29", req.full_url)
        self.assertEqual(req.unredirected_hdrs.get("Authorization"), "token erp-key:erp-secret")
        self.assert_no_secret(ce.redact_secrets(res))

    def test_deal_funnel_targets_crm_deal(self):
        self.run_exec("crm-deal-funnel")
        self.assertIn("/api/resource/CRM%20Deal?", self.sent().full_url)

    def test_support_inbox_reads_counts_only(self):
        res = self.run_exec("support-inbox")
        req = self.sent()
        self.assertEqual(req.full_url, "https://chat.stack.example/api/v1/accounts/1/conversations/meta?status=open")
        self.assertEqual(req.unredirected_hdrs.get("Api_access_token"), "cw-token-1")
        self.assertTrue(res["execution"]["success"])

    def test_web_search_sends_no_key_and_needs_a_query(self):
        res = self.run_exec("web-search", data={"q": "egyptian dates exporters"})
        req = self.sent()
        self.assertEqual(req.full_url, "https://search.stack.example/search?q=egyptian+dates+exporters&format=json")
        self.assertNotIn("Authorization", req.unredirected_hdrs)
        self.assertTrue(res["execution"]["success"])
        self.urlopen.reset_mock()
        missing = self.run_exec("web-search")
        self.urlopen.assert_not_called()
        self.assertEqual(missing["execution"]["status"], "missing_credential")

    def test_social_channels_uses_the_raw_postiz_key(self):
        self.run_exec("social-channels")
        req = self.sent()
        self.assertEqual(req.full_url, "https://postiz.stack.example/api/public/v1/integrations")
        self.assertEqual(req.unredirected_hdrs.get("Authorization"), "postiz-key-1")

    def test_a_bad_base_url_sends_nothing(self):
        for bad in ("http://erp.stack.example", "https://x@erp.stack.example", "https://erp.stack.example/?a=b"):
            with self.subTest(bad=bad):
                env = dict(ENV, ERPNEXT_URL=bad)
                res = self.run_exec("crm-lead-funnel", env=env)
                self.urlopen.assert_not_called()
                self.assertIn("ERPNEXT_URL", res["execution"]["error"])

    def test_unconfigured_stack_falls_back_to_manual_steps(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            res = cr.resolve_action("support-inbox", BRAND)
        self.assertEqual(res["mode"], "stub_unconfigured")
        hint = res["setup_hint"]["setup_options"][0]
        self.assertEqual(hint["transport"], "selfhosted")
        self.assertIn("CHATWOOT_API_TOKEN", hint["step_1_set_env_vars"])


class TestWritesStopAtTheGate(StackCase):
    POST = {"post": {"copy": "تصدير بدون معارض: كيف يجد المصدّر المشترين؟", "scheduled_iso": "2027-01-10T09:00:00Z",
                     "integration_id": "li-page-1", "platform": "linkedin-page"}}

    def test_postiz_is_first_for_schedule_posts_and_creates_a_draft(self):
        prep = self.run_exec("schedule-posts", data=self.POST)
        self.urlopen.assert_not_called()
        self.assertEqual(prep["chosen_connector"], "postiz")
        self.assertTrue(prep["approval_required"])
        preview = prep["preview"]
        self.assertEqual(preview["url"], "https://postiz.stack.example/api/public/v1/posts")
        self.assertEqual(preview["body"]["type"], "draft")
        self.assertEqual(preview["body"]["posts"][0]["integration"]["id"], "li-page-1")
        self.assertEqual(preview["body"]["posts"][0]["value"][0]["content"], self.POST["post"]["copy"])
        self.assertEqual(preview["credential_env"], "POSTIZ_API_KEY")
        self.assert_no_secret(prep)

    def test_postiz_draft_fires_only_with_the_approved_record(self):
        am = import_script("approval-manager.py", "approval_manager_stack_test")
        prep = self.run_exec("schedule-posts", data=self.POST)
        self.assertEqual(am.approve(BRAND, prep["approval_id"]).get("status"), "approved")
        res = self.run_exec("schedule-posts", data=self.POST, approval_id=prep["approval_id"])
        req = self.sent()
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(json.loads(req.data)["type"], "draft")
        self.assertTrue(res["execution"]["success"], res)

    def test_without_postiz_the_upstream_schedulers_still_resolve(self):
        env = {k: v for k, v in ENV.items() if not k.startswith("POSTIZ_")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(cr, "_load_mcp_json", return_value={"buffer": {}}):
            res = cr.resolve_action("schedule-posts", BRAND)
        self.assertIn(res["mode"], ("manifest_ready", "stub_unconfigured"))
        self.assertNotEqual(res.get("chosen_connector"), "postiz")

    def test_n8n_trigger_posts_the_plan_payload_after_approval_only(self):
        plan = self.home / "payload.json"
        plan.write_text(json.dumps({"report": "weekly-funnel", "week": "2027-W02"}), encoding="utf-8")
        prep = self.run_exec("n8n-trigger", automation_id="weekly-funnel", plan_path=str(plan))
        self.urlopen.assert_not_called()
        self.assertTrue(prep["approval_required"])
        self.assertEqual(prep["preview"]["url"], "https://n8n.stack.example/webhook/weekly-funnel")
        self.assertEqual(prep["preview"]["body"], {"report": "weekly-funnel", "week": "2027-W02"})
        self.assert_no_secret(prep)
        am = import_script("approval-manager.py", "approval_manager_stack_test2")
        am.approve(BRAND, prep["approval_id"])
        self.run_exec("n8n-trigger", automation_id="weekly-funnel", plan_path=str(plan),
                      approval_id=prep["approval_id"])
        req = self.sent()
        self.assertEqual(req.unredirected_hdrs.get("Authorization"), "Bearer n8n-token-1")

    def test_n8n_trigger_refuses_a_path_that_could_leave_the_webhook_base(self):
        for path in ("../rest/workflows", "weekly funnel", "https://evil.example/x", "a/b/c/d/e", "", "UPPER"):
            with self.subTest(path=path):
                res = self.run_exec("n8n-trigger", automation_id=path)
                self.urlopen.assert_not_called()
                self.assertFalse(res.get("execute_attempted"))
                self.assertIn("manifest_error", res["manifest"])


class TestProbes(unittest.TestCase):
    def test_every_stack_probe_is_one_get_under_its_base(self):
        for name in STACK:
            with self.subTest(name=name):
                env = {ce.EXECUTE_PROFILES[name]["env_var"]: "key-us6", **stack.PROBE_TEST_ENV[name]}
                seen = []

                def opener(req, timeout):
                    seen.append(req)
                    return _Resp(b'{"ok": true}')
                out = ce.probe(name, env=env, urlopen=opener)
                self.assertEqual(out["status"], "ok", out)
                self.assertEqual(seen[0].get_method(), "GET")
                self.assertIsNone(seen[0].data)
                base = stack.selfhosted_base(env[stack.BASE_VAR[name]])
                self.assertTrue(seen[0].full_url.startswith(base + "/"), seen[0].full_url)

    def test_probe_without_the_base_url_is_not_configured(self):
        out = ce.probe("frappe-crm", env={"ERPNEXT_API_TOKEN": "x"})
        self.assertEqual(out["status"], "not_configured")
        self.assertIn("ERPNEXT_URL", out["message"])

    def test_probe_with_a_bad_base_sends_nothing(self):
        opener = mock.Mock()
        out = ce.probe("postiz", env={"POSTIZ_API_KEY": "x", "POSTIZ_API_URL": "http://postiz.example"},
                       urlopen=opener)
        opener.assert_not_called()
        self.assertEqual(out["status"], "failed")

    def test_probe_reports_a_refused_key(self):
        def opener(req, timeout):
            raise urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b""))
        out = ce.probe("chatwoot", env={"CHATWOOT_API_TOKEN": "x", **stack.PROBE_TEST_ENV["chatwoot"]},
                       urlopen=opener)
        self.assertEqual((out["status"], out["http_status"]), ("failed", 401))


class TestStatusDisplay(unittest.TestCase):
    def setUp(self):
        self.status = import_script("connector-status.py", "connector_status_stack_test")

    def test_check_and_setup_guide_describe_selfhosted_not_npx(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            check = self.status.check_connector("postiz")
            guide = self.status.setup_guide("postiz")
        self.assertEqual(check["transport"], "selfhosted")
        self.assertNotIn("package_status", check)
        self.assertEqual(check["env_var_status"], {"POSTIZ_API_URL": "missing", "POSTIZ_API_KEY": "missing"})
        self.assertEqual(guide["transport"], "selfhosted")
        self.assertTrue(any("RAWAABIT.md" in s for s in guide["steps"]))

    def test_dashboard_lists_the_stack_category(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            board = self.status.status_dashboard()
        cat = next(c for c in board["categories"] if c["category"] == stack.CATEGORY)
        self.assertEqual(cat["total_count"], 6)
        postiz = next(e for e in cat["available"] if e["name"] == "postiz")
        self.assertEqual(postiz["env_vars_needed"], ["POSTIZ_API_URL", "POSTIZ_API_KEY"])


class TestSeedBrand(unittest.TestCase):
    """rawaabit/seed_brand.py loads a brand pack. The filled AlRawaabit pack is private (gitignored),
    so these tests use the committed template plus a small pack written here."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        mock.patch.dict(os.environ, {"CLAUDE_MARKETING_HOME": str(self.home)}).start()
        self.quiet = contextlib.ExitStack()  # the script prints its JSON report; keep test output clean
        self.quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        spec_path = PLUGIN_ROOT / "rawaabit" / "seed_brand.py"
        import importlib.util
        spec = importlib.util.spec_from_file_location("seed_brand_test", spec_path)
        self.seed = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.seed)
        self.pack = self.home / "pack"
        (self.pack / "guidelines").mkdir(parents=True)
        (self.pack / "profile.overlay.json").write_text(json.dumps({
            "brand_name": "Seed Test Co",
            "identity": {"tagline": "نجلب لك المشترين", "values": ["Honesty"]},
            "brand_voice": {"formality": 7},
            "language": {"primary_language": "ar"},
        }, ensure_ascii=False), encoding="utf-8")
        (self.pack / "guidelines" / "restrictions.md").write_text("# Restrictions\n- No guarantees.\n",
                                                                 encoding="utf-8")
        (self.pack / "guidelines" / "stack-rules.md").write_text("# Stack\n- Drafts only.\n", encoding="utf-8")

    def tearDown(self):
        self.quiet.close()
        mock.patch.stopall()
        shutil.rmtree(self.home, ignore_errors=True)

    def profile(self, slug="seed-test"):
        return json.loads((self.home / "brands" / slug / "profile.json").read_text(encoding="utf-8"))

    def test_template_pack_is_a_valid_profile_shape(self):
        template = PLUGIN_ROOT / "rawaabit" / "brand-template"
        overlay = json.loads((template / "profile.overlay.json").read_text(encoding="utf-8"))
        import _common
        self.assertEqual(_common.profile_problems(overlay), [])
        self.assertEqual({p.stem for p in (template / "guidelines").glob("*.md")},
                         {"restrictions", "messaging", "channel-styles", "voice-and-tone"})

    def test_private_pack_is_never_tracked(self):
        ignore = (PLUGIN_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("rawaabit/brand-private/", ignore.splitlines())

    def test_dry_run_writes_nothing(self):
        code = self.seed.run(["--source", str(self.pack), "--slug", "seed-test", "--dry-run"])
        self.assertEqual(code, 2)
        self.assertFalse((self.home / "brands" / "seed-test").exists())

    def test_new_brand_takes_the_pack_and_guidelines(self):
        self.assertEqual(self.seed.run(["--source", str(self.pack), "--slug", "seed-test"]), 0)
        prof = self.profile()
        self.assertEqual(prof["identity"]["tagline"], "نجلب لك المشترين")
        self.assertEqual(prof["brand_voice"]["formality"], 7)        # pack wins on a new brand
        self.assertEqual(prof["brand_voice"]["humor"], 3)            # untouched default kept
        self.assertEqual(prof["brand_slug"], "seed-test")
        guidelines = self.home / "brands" / "seed-test" / "guidelines"
        self.assertTrue((guidelines / "restrictions.md").is_file())
        self.assertTrue((guidelines / "custom" / "stack-rules.md").is_file())

    def test_existing_brand_keeps_filled_fields_unless_overwrite(self):
        self.seed.run(["--source", str(self.pack), "--slug", "seed-test"])
        path = self.home / "brands" / "seed-test" / "profile.json"
        prof = self.profile()
        prof["identity"]["tagline"] = "Edited by a person"
        prof["identity"]["mission"] = ""
        path.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
        overlay = json.loads((self.pack / "profile.overlay.json").read_text(encoding="utf-8"))
        overlay["identity"]["mission"] = "Filled from the pack"
        (self.pack / "profile.overlay.json").write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
        self.seed.run(["--source", str(self.pack), "--slug", "seed-test"])
        self.assertEqual(self.profile()["identity"]["tagline"], "Edited by a person")
        self.assertEqual(self.profile()["identity"]["mission"], "Filled from the pack")
        self.seed.run(["--source", str(self.pack), "--slug", "seed-test", "--overwrite"])
        self.assertEqual(self.profile()["identity"]["tagline"], "نجلب لك المشترين")

    def test_a_badly_shaped_pack_is_refused(self):
        (self.pack / "profile.overlay.json").write_text(json.dumps({"identity": "not an object"}),
                                                        encoding="utf-8")
        self.assertEqual(self.seed.run(["--source", str(self.pack), "--slug", "seed-test"]), 1)
        self.assertFalse((self.home / "brands" / "seed-test").exists())


if __name__ == "__main__":
    unittest.main()
