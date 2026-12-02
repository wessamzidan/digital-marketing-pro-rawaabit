# Rawaabit stack layer

This fork of [Digital Marketing Pro](https://github.com/indranilbanerjee/digital-marketing-pro) adds AlRawaabit's self-hosted tools as connectors. Everything the fork adds lives in `rawaabit/`, with one-line hooks in four upstream scripts, so upstream updates merge cleanly.

## ملخص بالعربي

- **ما الجديد:** خمس خدمات من سيرفرنا أصبحت موصلات داخل الإضافة: Frappe CRM / ERPNext (قراءة فقط: عدد العملاء المحتملين والصفقات حسب الحالة)، n8n (تشغيل workflow بعد الموافقة)، Postiz (مسودات منشورات فقط، والجدولة يدويًا)، Chatwoot (قراءة فقط: عدد المحادثات المفتوحة)، SearXNG (بحث خاص). وGBrain كدماغ مشترك عبر MCP.
- **القواعد المطبّقة في الكود:** لا حذف، لا كتابة عملاء محتملين من الإضافة (العملاء المحتملون يدخلون فقط من مسار الباحث ثم المراجع)، كل مفتاح يذهب فقط لعنوان خدمته، وكل عملية كتابة تحتاج موافقة إنسان لمرة واحدة.
- **ملف الهوية (Brand pack):** فيه سياسات داخلية، لذلك **لا يُرفع على GitHub** (المستودع عام). احفظ النسخة الأصلية في Nextcloud أو الدماغ، وحمّلها بالأمر `python rawaabit/seed_brand.py --source <المجلد>`.
- **ما ينتظر تأكيدك:** Bearbeans و"Nod by n8n" غير معروفين لي بعد، وBillionMail لاحقًا عبر n8n.

## What the layer adds

| Connector | Service | Access | Actions |
|---|---|---|---|
| `frappe-crm` | Frappe CRM / ERPNext | read only | `crm-lead-funnel`, `crm-deal-funnel` (counts by status) |
| `n8n` | n8n webhooks | write, approval needed | `n8n-trigger` (one workflow, JSON payload) |
| `postiz` | Postiz public API | read + draft writes | `social-channels`; `schedule-posts` (Postiz first, drafts only) |
| `chatwoot` | Chatwoot | read only | `support-inbox` (open / unassigned counts) |
| `searxng` | SearXNG | read only | `web-search` |
| `gbrain` | GBrain (MCP) | MCP tools | used by the agent directly, not through the executor |

`/digital-marketing-pro:doctor` and `scripts/connector-status.py` list them under the `rawaabit-stack` category.

## Setup

Set these on the machine that runs the plugin (shell profile, Claude Code `env` settings, or the host's secret store). Never in plugin files, never in chat.

| Variable | Value |
|---|---|
| `ERPNEXT_URL` | `https://<your-erp-host>` |
| `ERPNEXT_API_TOKEN` | `api_key:api_secret` of a **read-only** API user (User → API Access → Generate Keys). Give it a role that can read CRM Lead and CRM Deal and nothing else. |
| `N8N_WEBHOOK_URL` | `https://<your-n8n-host>/webhook` |
| `N8N_WEBHOOK_TOKEN` | the token checked by each webhook's Header Auth credential (name `Authorization`, value `Bearer <token>`) |
| `POSTIZ_API_URL` | Postiz backend URL, e.g. `https://<your-postiz-host>/api` |
| `POSTIZ_API_KEY` | Postiz → Settings → Developers → Public API |
| `CHATWOOT_URL` | `https://<your-chatwoot-host>` |
| `CHATWOOT_ACCOUNT_ID` | the account number in Chatwoot URLs (e.g. `1`) |
| `CHATWOOT_API_TOKEN` | an agent's Profile settings → Access Token |
| `SEARXNG_URL` | `https://<your-searxng-host>`; enable `json` under `search.formats` in `settings.yml` |

Base URLs must be `https://` (plain `http://` only for `localhost`, a service on the same VPS), with no user, password, query or `..`. A key is sent only under the base URL in its own variable; anything else is refused before a request is made.

**n8n ping workflow.** The n8n probe calls `GET <N8N_WEBHOOK_URL>/rawaabit-ping`. Create a two-node workflow: Webhook (GET, path `rawaabit-ping`, Header Auth) → Respond to Webhook (`{"ok": true}`).

**GBrain.** If the Rawaabit Brain connector is already connected in Claude, nothing else is needed. On other hosts add it to `.mcp.json` with your GBrain URL; it signs in with GBrain's own OAuth.

> **Script location.** If your host does not set `${CLAUDE_PLUGIN_ROOT}`, the scripts are in this plugin's `scripts/` folder, next to `skills/`. Run them with Python 3.10 or newer: `python`, or `python3` where `python` is not found (macOS, many Linux systems).

Check each one (`check` reads the variables; `probe` makes one harmless GET with the key):

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector-status.py" --action check postiz
```

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector-status.py" --action probe postiz
```

## Using it

Reads run with `--execute`:

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector_executor.py" --action crm-lead-funnel --brand alrawaabit --execute
```

`web-search` takes its query from a JSON file such as `query.json` holding `{"q": "Egyptian dates exporters Saudi importers"}`:

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector_executor.py" --action web-search --brand alrawaabit --execute --data "@query.json"
```

Writes stop at the approval gate. The first run prints a preview and an approval id and sends nothing; a person reads the preview and types yes; the approval is recorded; then the same command fires once. For a Postiz draft, `post.json` holds `{"post": {"copy": "...", "scheduled_iso": "2027-01-10T09:00:00Z", "integration_id": "<id from social-channels>", "platform": "linkedin-page"}}`:

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector_executor.py" --action schedule-posts --brand alrawaabit --execute --data "@post.json"
```

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/approval-manager.py" --brand alrawaabit --action approve --id <approval_id>
```

Then re-run the first command with `--approval-id <approval_id>` within 15 minutes. Postiz posts are always created as drafts; a person schedules them in Postiz.

n8n workflows take the webhook path and a JSON payload file:

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/connector_executor.py" --action n8n-trigger --brand alrawaabit --execute --automation-id weekly-funnel --plan payload.json
```

Send record ids in payloads, not contact details: the preview shows the payload, and the workflow can read the record itself.

## Brand pack

`rawaabit/brand-template/` is the empty shape: `profile.overlay.json` plus `guidelines/` (restrictions, messaging, channel-styles, voice-and-tone). The filled AlRawaabit pack holds internal policy, so it is never committed: `rawaabit/brand-private/` is gitignored. Keep the master copy in your private file store (Nextcloud) or the brain, and load it with:

```bash
python "${CLAUDE_PLUGIN_ROOT}/rawaabit/seed_brand.py" --source <folder with the private pack>
```

A new brand takes the pack as given. On an existing brand only empty fields are filled; add `--overwrite` to replace filled ones, or `--dry-run` to preview.

## Rules the code enforces

- No DELETE or PUT request exists in the layer, and no lead write: leads enter the CRM only through the team's reviewed lead flow.
- The CRM and Chatwoot reads return counts, never names, emails or phone numbers.
- Every write needs a single-use approval record for that exact request (upstream `approval-manager.py`).
- Each key goes only to its own base URL; a bad URL or a webhook path that could leave the base is refused before anything is sent.

## Where the rest of the stack fits

- **Brevo (now):** upstream connector. `BREVO_API_KEY` gives the executor read access; sends go through the Brevo MCP or an n8n workflow, with consent.
- **BillionMail (later):** run sends through an n8n workflow (`n8n-trigger`) so the plugin needs no BillionMail code.
- **OmniRoute:** routes models for the host agent (Claude Code, Hermes), not for this plugin, whose skills run on the host's model. For client or finance content use only paid routes that keep no data.
- **Hermes:** upstream ships a native Hermes plugin (`plugin.yaml` + `__init__.py`); this layer works there unchanged.
- **Nextcloud:** set `DIGITAL_MARKETING_PRO_PUBLISH_DIR` to a Nextcloud-synced folder so deliverables land in the right client folder, in the folder where drafts wait for review.
- **Bearbeans, "Nod by n8n":** not wired yet; to be confirmed.

## Files

- `rawaabit/rawaabit_stack.py`: registry category, execute profiles, base-URL checks, probes and actions.
- `rawaabit/seed_brand.py`: loads a brand pack into `~/.claude-marketing/brands/<slug>/`.
- `rawaabit/brand-template/`: the brand pack shape.
- `tests/test_rawaabit_stack.py`: the layer's tests (network mocked).
- Hooks: `scripts/_connector_registry.py`, `scripts/connector_executor.py`, `scripts/connector_resolver.py`, `scripts/connector-status.py`.
