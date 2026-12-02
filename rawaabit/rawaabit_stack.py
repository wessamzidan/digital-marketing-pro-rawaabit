#!/usr/bin/env python3
"""
rawaabit_stack.py
=================
The Rawaabit stack layer: AlRawaabit's self-hosted services as Digital Marketing Pro
connectors. Everything the fork adds to the connector registry, the executor and the
action resolver is defined here, so an upstream update merges with a few one-line hooks:

  scripts/_connector_registry.py  CONNECTOR_REGISTRY[CATEGORY] = REGISTRY_CATEGORY
                                  is_connector_configured: transport "selfhosted"
  scripts/connector_executor.py   EXECUTE_PROFILES / HOST_PIECES / PROBES updated from here,
                                  check_url() after the vendor-host check
  scripts/connector_resolver.py   extend_actions(ACTION_SPECS)
  scripts/connector-status.py     selfhosted_entry() / selfhosted_guide() for display

Connectors (all reached at a base URL you set, on your own VPS):
  frappe-crm  Frappe CRM / ERPNext   READ ONLY: lead and deal counts by status. Leads are
                                     written only by your own reviewed lead flow, never from here.
  n8n         n8n webhooks           WRITE: trigger one workflow by its webhook path, with a
                                     JSON payload, behind the approval gate.
  postiz      Postiz public API      READ: connected channels. WRITE: create posts as DRAFTS
                                     only; a person schedules them in the Postiz UI.
  chatwoot    Chatwoot               READ ONLY: open / unassigned conversation counts.
  searxng     SearXNG                READ ONLY: private web search (JSON format).
  gbrain      GBrain (MCP)           The shared brain; used through its MCP tools only.

Rules carried by this layer (see RAWAABIT.md):
  * No DELETE request is defined for any connector, and no lead write exists.
  * Each key goes only to the base URL in its own variable: https, no user or password in
    the URL, no query; plain http only for localhost (a service on the same VPS).
  * Counts, not contact details: the CRM and Chatwoot reads return status counts.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

CATEGORY = "rawaabit-stack"

# ─────────────────────────────────────────────────────────────────────────────
# Base-URL checks (become HOST_PIECES entries in connector_executor)
# ─────────────────────────────────────────────────────────────────────────────

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"(?:{_LABEL}\.)*{_LABEL}")
_PATH = re.compile(r"(?:/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DIGITS = re.compile(r"[0-9]{1,10}")
WEBHOOK_PATH = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}(?:/[a-z0-9][a-z0-9_-]{0,63}){0,3}")


def selfhosted_base(value: str) -> str | None:
    """The normalised base URL, or None when it is not one a key may be sent to.

    https on any host; http only for localhost (a service on the same VPS). No user or
    password, no query or fragment, no '..' or empty path segment. A path is allowed
    (n8n's /webhook, Postiz's /api). The trailing slash is dropped."""
    try:
        parts = urllib.parse.urlsplit(str(value).strip())
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.username or parts.password or parts.query or parts.fragment or "@" in parts.netloc:
        return None
    if parts.scheme == "https":
        pass
    elif parts.scheme == "http" and host in _LOCAL_HOSTS:
        pass
    else:
        return None
    if host not in _LOCAL_HOSTS and not _HOST.fullmatch(host):
        return None
    path = parts.path.rstrip("/")
    if path and (not _PATH.fullmatch(path) or ".." in path.split("/")):
        return None
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    return f"{parts.scheme}://{netloc}{path}"


def _digits(value: str) -> str | None:
    value = str(value).strip()
    return value if _DIGITS.fullmatch(value) else None


_BASE_MESSAGE = ("must be the service's https:// address (http:// only for localhost), with no "
                 "user, password, query or '..' in it")

# Variable -> (check, message). Merged into connector_executor.HOST_PIECES.
HOST_PIECES = {
    "ERPNEXT_URL": (selfhosted_base, "ERPNEXT_URL " + _BASE_MESSAGE),
    "N8N_WEBHOOK_URL": (selfhosted_base, "N8N_WEBHOOK_URL " + _BASE_MESSAGE
                        + ", such as https://n8n.example.com/webhook"),
    "POSTIZ_API_URL": (selfhosted_base, "POSTIZ_API_URL " + _BASE_MESSAGE
                       + ", such as https://postiz.example.com/api"),
    "CHATWOOT_URL": (selfhosted_base, "CHATWOOT_URL " + _BASE_MESSAGE),
    "CHATWOOT_ACCOUNT_ID": (_digits, "CHATWOOT_ACCOUNT_ID must be the account number only, such as 1"),
    "SEARXNG_URL": (selfhosted_base, "SEARXNG_URL " + _BASE_MESSAGE),
}

# connector -> the variable holding its base URL
BASE_VAR = {
    "frappe-crm": "ERPNEXT_URL",
    "n8n": "N8N_WEBHOOK_URL",
    "postiz": "POSTIZ_API_URL",
    "chatwoot": "CHATWOOT_URL",
    "searxng": "SEARXNG_URL",
}


class StackHostRefused(ValueError):
    """A self-hosted URL failed its check; no request was made."""


def check_url(connector: str | None, url: str, env: dict) -> None:
    """Raise StackHostRefused unless a stack connector's finished URL sits under the
    validated base URL from its own variable. No-op for every other connector."""
    var = BASE_VAR.get(connector or "")
    if not var:
        return
    base = selfhosted_base(env.get(var, ""))
    if not base or not (url == base or url.startswith(base + "/") or url.startswith(base + "?")):
        raise StackHostRefused(f"refusing to send: the request is not under {var}, and a {connector} "
                               f"key goes only to the address in {var}. No request was sent")


def resolve_url(template: str, env: dict) -> str:
    """Fill {VAR} pieces of a probe URL from env, each through its check. Raises KeyError
    for an unset piece, StackHostRefused for one that fails its check."""
    def piece(match):
        var = match.group(1)
        if var not in HOST_PIECES:
            raise StackHostRefused(f"{var} is not a checked piece")
        if not env.get(var):
            raise KeyError(var)
        check, message = HOST_PIECES[var]
        good = check(env[var])
        if good is None:
            raise StackHostRefused(message + ". No request was sent")
        return good
    return re.sub(r"\{([A-Z_][A-Z0-9_]*)\}", piece, template)


# ─────────────────────────────────────────────────────────────────────────────
# Registry category (merged into _connector_registry.CONNECTOR_REGISTRY)
# ─────────────────────────────────────────────────────────────────────────────

SELFHOSTED_NOTE = ("Self-hosted REST: set the variables below on the machine that runs the plugin; "
                   "requests go through connector_executor.py, and every write needs an approval "
                   "record. Setup: RAWAABIT.md.")

REGISTRY_CATEGORY = {
    "description": "AlRawaabit's self-hosted stack (Frappe CRM / ERPNext, n8n, Postiz, Chatwoot, "
                   "SearXNG, GBrain). Setup and rules: RAWAABIT.md",
    "connectors": {
        "frappe-crm": {
            "transport": "selfhosted",
            "access": "read-only",
            "description": "Frappe CRM / ERPNext — lead and deal counts by status for funnel "
                           "reports (read-only; leads are written only by the reviewed agent flow)",
            "env_vars": ["ERPNEXT_URL", "ERPNEXT_API_TOKEN"],
            "skills_unlocked": ["funnel-audit", "performance-report", "client-report",
                                "executive-dashboard"],
        },
        "n8n": {
            "transport": "selfhosted",
            "description": "n8n — trigger an approved workflow by its webhook path "
                           "(Brevo sends, ERPNext updates, notifications run inside n8n)",
            "env_vars": ["N8N_WEBHOOK_URL", "N8N_WEBHOOK_TOKEN"],
            "skills_unlocked": ["marketing-automation", "campaign-orchestrator", "email-sequence"],
        },
        "postiz": {
            "transport": "selfhosted",
            "description": "Postiz — list connected social channels; create posts as drafts "
                           "for a person to schedule",
            "env_vars": ["POSTIZ_API_URL", "POSTIZ_API_KEY"],
            "skills_unlocked": ["content-calendar", "social-strategy", "content-repurpose"],
        },
        "chatwoot": {
            "transport": "selfhosted",
            "access": "read-only",
            "description": "Chatwoot — open and unassigned conversation counts (no contact data)",
            "env_vars": ["CHATWOOT_URL", "CHATWOOT_ACCOUNT_ID", "CHATWOOT_API_TOKEN"],
            "skills_unlocked": ["performance-report", "executive-dashboard"],
        },
        "searxng": {
            "transport": "selfhosted",
            "access": "read-only",
            "description": "SearXNG — private metasearch (JSON) for competitor, keyword and "
                           "market research",
            "env_vars": ["SEARXNG_URL"],
            "skills_unlocked": ["competitor-analysis", "keyword-research", "market-weather"],
        },
        "gbrain": {
            "transport": "http",
            "url": "https://<your-gbrain-host>/mcp",
            "description": "GBrain — AlRawaabit's shared brain (company facts, SOPs, decisions, "
                           "lead rules); search it before external research",
            "env_vars": [],
            "setup_note": ("GBrain is an MCP server. If it is already connected as a claude.ai "
                           "connector (Rawaabit Brain), its tools are available and nothing else is "
                           "needed. Otherwise add it to .mcp.json with your GBrain URL; it signs in "
                           "with GBrain's own OAuth. Brain data rules: RAWAABIT.md."),
            "skills_unlocked": ["search-knowledge", "save-knowledge", "recall", "context-engine"],
        },
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# Execute profiles, probes (merged into connector_executor)
# ─────────────────────────────────────────────────────────────────────────────

EXECUTE_PROFILES = {
    "frappe-crm": {
        "env_var": "ERPNEXT_API_TOKEN",
        "auth": "custom_header",
        "auth_header": "Authorization",
        "auth_format": "token {credential}",
        "success_codes": [200],
        "notes": "ERPNEXT_API_TOKEN is 'api_key:api_secret' of a read-only API user "
                 "(User > API Access). Base URL in ERPNEXT_URL.",
    },
    "n8n": {
        "env_var": "N8N_WEBHOOK_TOKEN",
        "auth": "bearer",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "success_codes": [200, 201, 202, 204],
        "notes": "Webhook node with Header Auth: name Authorization, value 'Bearer <token>'. "
                 "Base URL in N8N_WEBHOOK_URL (ends in /webhook).",
    },
    "postiz": {
        "env_var": "POSTIZ_API_KEY",
        "auth": "custom_header",
        "auth_header": "Authorization",
        "auth_format": "{credential}",
        "success_codes": [200, 201],
        "notes": "Public API key (Settings > Developers > Public API), sent as the raw "
                 "Authorization value. Base URL in POSTIZ_API_URL (the backend URL, e.g. .../api).",
    },
    "chatwoot": {
        "env_var": "CHATWOOT_API_TOKEN",
        "auth": "custom_header",
        "auth_header": "api_access_token",
        "auth_format": "{credential}",
        "success_codes": [200],
        "notes": "Access token of an agent profile (Profile settings > Access Token). "
                 "Base URL in CHATWOOT_URL, account number in CHATWOOT_ACCOUNT_ID.",
    },
    "searxng": {
        "env_var": "SEARXNG_URL",
        "auth": "none",
        "success_codes": [200],
        "notes": "No key: SEARXNG_URL is the instance address. Enable 'json' under "
                 "search.formats in SearXNG's settings.yml, and keep the instance private.",
    },
    "gbrain": {"oauth_only": True,
               "reason": "GBrain is an MCP server with its own OAuth; use its MCP tools."},
}

# One harmless GET per connector, proof that the address and key work.
PROBES = {
    "frappe-crm": "{ERPNEXT_URL}/api/method/frappe.auth.get_logged_user",
    "n8n": "{N8N_WEBHOOK_URL}/rawaabit-ping",
    "postiz": "{POSTIZ_API_URL}/public/v1/integrations",
    "chatwoot": "{CHATWOOT_URL}/api/v1/accounts/{CHATWOOT_ACCOUNT_ID}/conversations/meta",
    "searxng": "{SEARXNG_URL}/config",
}

# What a test (or a dry check) needs besides the credential to build each probe.
PROBE_TEST_ENV = {
    "frappe-crm": {"ERPNEXT_URL": "https://erp.stack.example"},
    "n8n": {"N8N_WEBHOOK_URL": "https://n8n.stack.example/webhook"},
    "postiz": {"POSTIZ_API_URL": "https://postiz.stack.example/api"},
    "chatwoot": {"CHATWOOT_URL": "https://chat.stack.example", "CHATWOOT_ACCOUNT_ID": "1"},
    "searxng": {"SEARXNG_URL": "https://search.stack.example"},
}


# ─────────────────────────────────────────────────────────────────────────────
# Actions (merged into connector_resolver.ACTION_SPECS)
# ─────────────────────────────────────────────────────────────────────────────

def _funnel_manifest(doctype: str):
    def build(connector_name, brand, kwargs):
        return {
            "connector": connector_name,
            "operation": "read",
            "http_request": {
                "method": "GET",
                "url": "{ERPNEXT_URL}/api/resource/" + urllib.parse.quote(doctype),
                "headers": {"Accept": "application/json"},
                "params": {"fields": json.dumps(["status", "count(name) as count"]),
                           "group_by": "status", "limit_page_length": "0"},
            },
            "privacy_note": "Counts by status only: no names, emails or phone numbers leave the CRM.",
        }
    return build


def _manifest_support_inbox(connector_name, brand, kwargs):
    return {
        "connector": connector_name,
        "operation": "read",
        "http_request": {
            "method": "GET",
            "url": "{CHATWOOT_URL}/api/v1/accounts/{CHATWOOT_ACCOUNT_ID}/conversations/meta",
            "headers": {"Accept": "application/json"},
            "params": {"status": "open"},
        },
        "privacy_note": "Counts only (mine / unassigned / assigned / all); no conversation content.",
    }


def _manifest_web_search(connector_name, brand, kwargs):
    return {
        "connector": connector_name,
        "operation": "read",
        "http_request": {
            "method": "GET",
            "url": "{SEARXNG_URL}/search",
            "headers": {"Accept": "application/json"},
            "params": {"q": "{q}", "format": "json"},
        },
        "data_needed": {"q": "the search query: a JSON file such as query.json holding {\"q\": \"...\"}, "
                              "passed as --data \"@query.json\""},
    }


def _manifest_social_channels(connector_name, brand, kwargs):
    return {
        "connector": connector_name,
        "operation": "read",
        "http_request": {
            "method": "GET",
            "url": "{POSTIZ_API_URL}/public/v1/integrations",
            "headers": {"Accept": "application/json"},
        },
        "note": "Each channel's id goes into post.integration_id when drafting posts.",
    }


def postiz_draft_request() -> dict:
    """One Postiz post, always created as a draft: a person promotes it in the Postiz UI."""
    return {
        "method": "POST",
        "url": "{POSTIZ_API_URL}/public/v1/posts",
        "headers": {"Content-Type": "application/json"},
        "body_template": {
            "type": "draft",
            "date": "{post.scheduled_iso}",
            "shortLink": False,
            "tags": [],
            "posts": [{
                "integration": {"id": "{post.integration_id}"},
                "value": [{"content": "{post.copy}", "image": []}],
                "settings": {"__type": "{post.platform}"},
            }],
        },
    }


def _manifest_n8n_trigger(connector_name, brand, kwargs):
    path = str(kwargs.get("automation_id") or "").strip().strip("/")
    manifest = {"connector": connector_name, "operation": "write", "approval_required": True}
    if not WEBHOOK_PATH.fullmatch(path):
        manifest["http_request"] = None
        manifest["manifest_error"] = ("--automation-id must be the webhook path only: lowercase letters, "
                                      "digits, - and _, up to 4 segments (for example weekly-funnel)")
        return manifest
    payload, problem = {}, None
    plan_path = kwargs.get("plan_path")
    if plan_path:
        try:
            payload = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            problem = f"--plan must be a readable JSON file: {type(exc).__name__}"
        else:
            if not isinstance(payload, dict):
                problem = "--plan must hold one JSON object (the webhook payload)"
    if problem:
        manifest["http_request"] = None
        manifest["manifest_error"] = problem
        return manifest
    manifest["http_request"] = {
        "method": "POST",
        "url": "{N8N_WEBHOOK_URL}/" + path,
        "headers": {"Content-Type": "application/json"},
        "body_template": payload,
    }
    manifest["privacy_note"] = ("Send record ids, not contact details: the approval preview shows the "
                                "payload, and the n8n flow can read the record itself.")
    return manifest


NEW_ACTIONS = {
    "crm-lead-funnel": {
        "script": "connector_executor",
        "purpose": "Count Frappe CRM leads by status (the top of the weekly funnel review).",
        "operation": "read",
        "candidate_connectors": lambda kw: ["frappe-crm"],
        "manual_fallback": "Frappe CRM > Leads > group by Status; copy the counts.",
        "fields_returned": ["status", "count"],
        "manifest_builder": _funnel_manifest("CRM Lead"),
    },
    "crm-deal-funnel": {
        "script": "connector_executor",
        "purpose": "Count Frappe CRM deals by stage/status (audit offered → retainer signed).",
        "operation": "read",
        "candidate_connectors": lambda kw: ["frappe-crm"],
        "manual_fallback": "Frappe CRM > Deals > group by Status; copy the counts.",
        "fields_returned": ["status", "count"],
        "manifest_builder": _funnel_manifest("CRM Deal"),
    },
    "support-inbox": {
        "script": "connector_executor",
        "purpose": "Count open, assigned and unassigned Chatwoot conversations.",
        "operation": "read",
        "candidate_connectors": lambda kw: ["chatwoot"],
        "manual_fallback": "Chatwoot > Conversations; read the Mine / Unassigned / All tab counts.",
        "fields_returned": ["mine_count", "unassigned_count", "assigned_count", "all_count"],
        "manifest_builder": _manifest_support_inbox,
    },
    "web-search": {
        "script": "connector_executor",
        "purpose": "Search the web through the private SearXNG instance (JSON results).",
        "operation": "read",
        "candidate_connectors": lambda kw: ["searxng"],
        "manual_fallback": "Search in the SearXNG web UI and paste the result links.",
        "fields_returned": ["results[].title", "results[].url", "results[].content"],
        "manifest_builder": _manifest_web_search,
    },
    "social-channels": {
        "script": "connector_executor",
        "purpose": "List the social channels connected in Postiz, with the ids drafts need.",
        "operation": "read",
        "candidate_connectors": lambda kw: ["postiz"],
        "manual_fallback": "Postiz > Settings > channels; copy each channel's id.",
        "fields_returned": ["id", "name", "identifier", "disabled"],
        "manifest_builder": _manifest_social_channels,
    },
    "n8n-trigger": {
        "script": "connector_executor",
        "purpose": "Trigger one n8n workflow by its webhook path with an approved JSON payload.",
        "operation": "write",
        "candidate_connectors": lambda kw: ["n8n"],
        "manual_fallback": "Open the workflow in n8n and run it by hand with the same input.",
        "fields_returned": ["http_status", "response_body"],
        "manifest_builder": _manifest_n8n_trigger,
    },
}


def extend_actions(action_specs: dict) -> dict:
    """Add the stack actions, and put Postiz (drafts only) first for schedule-posts."""
    for action_id, spec in NEW_ACTIONS.items():
        action_specs.setdefault(action_id, spec)
    schedule = action_specs.get("schedule-posts")
    if schedule and not schedule.get("_rawaabit"):
        original_candidates = schedule["candidate_connectors"]
        original_builder = schedule["manifest_builder"]

        def candidates(kw, _orig=original_candidates):
            return ["postiz"] + [c for c in (_orig(kw) or []) if c != "postiz"]

        def builder(connector_name, brand, kwargs, _orig=original_builder):
            if connector_name != "postiz":
                return _orig(connector_name, brand, kwargs)
            return {
                "connector": connector_name,
                "operation": "write",
                "approval_required": True,
                "plan_path": kwargs.get("plan_path"),
                "http_request": postiz_draft_request(),
                "batch_note": ("One post per call (iterate over plan.posts[]). Postiz posts are created "
                               "as DRAFTS; a person schedules them in the Postiz UI. post.platform is the "
                               "Postiz provider id (linkedin, linkedin-page, facebook, instagram, x)."),
            }

        schedule.update({"candidate_connectors": candidates, "manifest_builder": builder,
                         "_rawaabit": True,
                         "purpose": schedule["purpose"] + " Postiz: drafts only."})
    return action_specs


# ─────────────────────────────────────────────────────────────────────────────
# Display helpers for connector-status.py / connector_resolver setup hints
# ─────────────────────────────────────────────────────────────────────────────

def env_status(conn: dict, environ: dict) -> dict:
    return {v: ("set" if environ.get(v) else "missing") for v in conn.get("env_vars", [])}


def selfhosted_hint(name: str, conn: dict) -> dict:
    return {
        "connector": name,
        "transport": "selfhosted",
        "step_1_set_env_vars": conn.get("env_vars", []),
        "step_2_check": f"python scripts/connector-status.py --action check {name}",
        "note": SELFHOSTED_NOTE,
    }


def selfhosted_guide(name: str, conn: dict, configured: bool, environ: dict) -> dict:
    steps = [
        f"1. Set these environment variables: {', '.join(conn.get('env_vars', []))} "
        "(values and where to find each one: the Setup table in RAWAABIT.md).",
        "2. Keep keys out of plugin files and chat: put them in the shell profile, the Claude "
        "Code env settings or the host's secret store.",
        f"3. Prove the address and key with one harmless read: python scripts/connector-status.py "
        f"--action probe {name}",
    ]
    guide = {"transport": "selfhosted", "env_vars": conn.get("env_vars", []),
             "env_var_status": env_status(conn, environ), "steps": steps,
             "notes": [SELFHOSTED_NOTE]}
    if conn.get("access"):
        guide["access"] = conn["access"]
    if configured:
        guide["status_message"] = f"{name} has every variable set."
    return guide
