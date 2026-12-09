"""Builds the n8n workflow JSONs in n8n/ (exported WITHOUT credentials: secrets come from environment variables).

    python -m n8n.build_workflows

Why HTTP nodes instead of n8n's Telegram nodes: the bot token stays in an env var (never inside a workflow
export), and TELEGRAM_API_BASE can point to n8n/telegram_mock.py, so the flows are tested end to end without a bot.

Environment n8n needs (see .env.example):
  ANALYST_API_URL, ANALYST_API_KEY             the analyst API
  TELEGRAM_API_BASE (https://api.telegram.org), TELEGRAM_BOT_TOKEN
  TELEGRAM_WEBHOOK_SECRET                       Telegram sends it in a header; anything without it is dropped
  TELEGRAM_ALLOWED_CHATS                        comma-separated chat ids allowed to talk to the bot
  TELEGRAM_REPORT_CHAT                          where the weekly report and the alerts go
  ANALYST_AS_OF (optional)                      reference date for the anomaly job (the data ends 2026-11-30)
  N8N_BLOCK_ENV_ACCESS_IN_NODE=false            lets expressions read $env
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

OUT = Path(__file__).parent
NS = uuid.UUID("6f1c3a52-0d7e-4f3e-9a51-3b2b7c1d9e00")


def nid(wf: str, name: str) -> str:
    return str(uuid.uuid5(NS, f"{wf}/{name}"))


def node(wf, name, type_, version, params, pos, **extra):
    return {"parameters": params, "id": nid(wf, name), "name": name, "type": type_, "typeVersion": version,
            "position": pos, **extra}


def code(wf, name, js, pos):
    return node(wf, name, "n8n-nodes-base.code", 2, {"jsCode": js.strip()}, pos)


def http(wf, name, method, url, pos, body=None, headers=True, extra_options=None, **params):
    p = {"method": method, "url": url, "options": extra_options or {}}
    if headers:
        p.update(sendHeaders=True, headerParameters={"parameters": [
            {"name": "Authorization", "value": "=Bearer {{ $env.ANALYST_API_KEY }}"}]})
    if body is not None:
        p.update(sendBody=True, specifyBody="json", jsonBody=body)
    p.update(params)
    return node(wf, name, "n8n-nodes-base.httpRequest", 4.2, p, pos)


def telegram_send(wf, name, pos):
    return http(wf, name, "POST", "={{ $env.TELEGRAM_API_BASE }}/bot{{ $env.TELEGRAM_BOT_TOKEN }}/sendMessage", pos,
                body="={{ JSON.stringify({chat_id: $json.chat_id, text: $json.text, parse_mode: 'HTML', "
                     "reply_markup: $json.reply_markup || undefined}) }}", headers=False)


def run_now(wf, target, pos=(0, 480)):
    """Second entry point for scheduled workflows: lets `n8n execute`, a test or another workflow run them now."""
    n = node(wf, "Run now", "n8n-nodes-base.executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}, list(pos))
    return n, {"Run now": {"main": [[{"node": target, "type": "main", "index": 0}]]}}


def link(*names):
    """Linear chain: {"A": {"main": [[{"node": "B", ...}]]}, ...}."""
    conns = {}
    for a, b in zip(names, names[1:], strict=False):
        conns.setdefault(a, {"main": [[]]})["main"][0].append({"node": b, "type": "main", "index": 0})
    return conns


def workflow(name, nodes, connections, wf_id):
    return {"id": wf_id, "name": name, "nodes": nodes, "connections": connections, "active": False,
            "settings": {"executionOrder": "v1", "timezone": "America/Sao_Paulo",
                         "saveDataSuccessExecution": "all", "saveManualExecutions": True},
            "pinData": {}, "meta": {"templateCredsSetupCompleted": True}}


HTML_ESCAPE = "const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');"

PARSE_UPDATE = """
// Telegram update -> one action for the analyst API. Fail closed: no secret configured, wrong secret header or a
// chat that is not allowed -> the update is dropped (returns nothing, nothing else runs).
const secret = $env.TELEGRAM_WEBHOOK_SECRET || '';
const allowed = String($env.TELEGRAM_ALLOWED_CHATS || '').split(',').map(s => s.trim()).filter(Boolean);
const out = [];
for (const item of $input.all()) {
  const h = item.json.headers || {};
  if (!secret || h['x-telegram-bot-api-secret-token'] !== secret) continue;
  const u = item.json.body || {};
  let chat, action, payload, callbackId = '';
  if (u.callback_query && u.callback_query.message) {
    chat = String(u.callback_query.message.chat.id);
    callbackId = u.callback_query.id;
    const data = u.callback_query.data || '';
    if (data === 'approve' || data === 'deny') { action = 'resume'; payload = {approve: data === 'approve'}; }
    else if (data === 'good' || data === 'bad') { action = 'feedback'; payload = {good: data === 'good'}; }
    else continue;
  } else if (u.message && typeof u.message.text === 'string') {
    chat = String(u.message.chat.id);
    const text = u.message.text.trim();
    action = 'ask';
    payload = {question: text === '/start' ? 'Olá! O que você consegue fazer?' : text.slice(0, 1000)};
  } else continue;
  if (!allowed.includes(chat)) continue;
  const thread_id = 'tg_' + chat.replace(/[^0-9-]/g, '');
  out.push({json: {chat_id: chat, action, callback_id: callbackId, body: {...payload, thread_id}}});
}
return out;
"""

FORMAT_REPLY = HTML_ESCAPE + """
// Analyst API answer -> Telegram message (+ buttons). The SQL is always shown: the manager sees what ran.
const parsed = $('Parse update').all();
return $input.all().map((item, i) => {
  const r = item.json;
  const ctx = parsed[i] ? parsed[i].json : {};
  let text = esc(r.reply || 'Sem resposta.');
  let reply_markup;
  if (ctx.action === 'feedback') {
    text = r.stored ? '👍 Obrigado! Guardei essa consulta como exemplo validado.' : 'Ok, não guardei essa consulta.';
  } else if (r.status === 'needs_approval') {
    const cost = r.cost ? Math.round(r.cost).toLocaleString('pt-BR') : '?';
    text = `⚠️ Essa consulta é pesada (custo estimado ${cost}). Posso rodar?\\n\\n<pre>${esc((r.sql || '').slice(0, 1500))}</pre>`;
    reply_markup = {inline_keyboard: [[{text: '✅ Aprovar', callback_data: 'approve'}, {text: '❌ Negar', callback_data: 'deny'}]]};
  } else if (r.status === 'answered') {
    text += `\\n\\n<pre>${esc((r.sql || '').slice(0, 1500))}</pre>`;
    reply_markup = {inline_keyboard: [[{text: '👍 Correto', callback_data: 'good'}, {text: '👎 Errado', callback_data: 'bad'}]]};
  }
  return {json: {chat_id: ctx.chat_id, text: text.slice(0, 4000), reply_markup, chart_id: r.chart_id || ''}};
});
"""


def conversation():
    wf = "telegram_conversation"
    nodes = [
        node(wf, "Telegram webhook", "n8n-nodes-base.webhook", 2,
             {"httpMethod": "POST", "path": "telegram", "responseMode": "onReceived", "options": {}}, [0, 300],
             webhookId=nid(wf, "webhook")),
        code(wf, "Parse update", PARSE_UPDATE, [220, 300]),
        http(wf, "Analyst API", "POST", "={{ $env.ANALYST_API_URL }}/v1/{{ $json.action }}",
             [440, 300], body="={{ JSON.stringify($json.body) }}", extra_options={"timeout": 120000}),
        code(wf, "Format reply", FORMAT_REPLY, [660, 300]),
        telegram_send(wf, "Send message", [880, 200]),
        node(wf, "Has chart?", "n8n-nodes-base.if", 2.2,
             {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                             "conditions": [{"id": nid(wf, "c1"), "leftValue": "={{ $json.chart_id }}",
                                             "rightValue": "", "operator": {"type": "string", "operation": "notEmpty",
                                                                             "singleValue": True}}],
                             "combinator": "and"}, "options": {}}, [880, 420]),
        http(wf, "Get chart", "GET", "={{ $env.ANALYST_API_URL }}/v1/chart/{{ $json.chart_id }}.png", [1100, 420],
             extra_options={"response": {"response": {"responseFormat": "file", "outputPropertyName": "photo"}}}),
        http(wf, "Send chart", "POST", "={{ $env.TELEGRAM_API_BASE }}/bot{{ $env.TELEGRAM_BOT_TOKEN }}/sendPhoto",
             [1320, 420], headers=False, sendBody=True, contentType="multipart-form-data",
             bodyParameters={"parameters": [
                 {"name": "chat_id", "value": "={{ $('Format reply').item.json.chat_id }}"},
                 {"parameterType": "formBinaryData", "name": "photo", "inputDataFieldName": "photo"}]}),
    ]
    conns = link("Telegram webhook", "Parse update", "Analyst API", "Format reply", "Send message")
    conns["Format reply"]["main"][0].append({"node": "Has chart?", "type": "main", "index": 0})
    conns.update(link("Has chart?", "Get chart", "Send chart"))
    return workflow("Analyst · Telegram conversation (ask, approve, feedback)", nodes, conns, "anTelegramConv01")


FORMAT_WEEKLY = HTML_ESCAPE + """
const r = $input.first().json;
const fmt = (v, pct) => pct ? (Number(v) * 100).toFixed(2).replace('.', ',') + '%' : 'R$ ' + Number(v).toLocaleString('pt-BR', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const rows = (r.kpis || []).map(k => `${k.period === 'this_week' ? 'Esta semana' : 'Semana anterior'}: TPV ${fmt(k.tpv_reais)} · aprovação ${fmt(k.approval_rate, 1)} · chargeback ${fmt(k.chargeback_rate, 1)} · receita ${fmt(k.revenue_reais)}`);
return [{json: {chat_id: $env.TELEGRAM_REPORT_CHAT, text: `📊 <b>Relatório semanal</b>\\n\\n${esc(r.text)}\\n\\n<i>${esc(rows.join('\\n'))}</i>`}}];
"""


def weekly():
    wf = "weekly_report"
    nodes = [
        node(wf, "Every Monday 08:00", "n8n-nodes-base.scheduleTrigger", 1.2,
             {"rule": {"interval": [{"field": "cronExpression", "expression": "0 8 * * 1"}]}}, [0, 300]),
        http(wf, "Weekly KPIs", "POST", "={{ $env.ANALYST_API_URL }}/v1/report/weekly", [220, 300],
             body='{"lang": "pt"}', extra_options={"timeout": 120000}),
        code(wf, "Format report", FORMAT_WEEKLY, [440, 300]),
        telegram_send(wf, "Send report", [660, 300]),
    ]
    extra, conn = run_now(wf, "Weekly KPIs")
    conns = link("Every Monday 08:00", "Weekly KPIs", "Format report", "Send report") | conn
    return workflow("Analyst · Weekly report", nodes + [extra], conns, "anWeeklyReport01")


FORMAT_ALERT = HTML_ESCAPE + """
const r = $input.first().json;
const lines = (r.breakdown || []).map(b => `${b.reason_code}: ${b.chargebacks}`).join(' · ');
return [{json: {chat_id: $env.TELEGRAM_REPORT_CHAT, text: `🚨 <b>Alerta de chargeback: ${esc(r.acquirer)}</b> (z = ${r.z_score})\\n\\n${esc(r.text)}\\n\\n<i>Últimos 7 dias por motivo: ${esc(lines)}</i>`}}];
"""


def anomaly():
    wf = "anomaly_alert"
    nodes = [
        node(wf, "Every day 07:00", "n8n-nodes-base.scheduleTrigger", 1.2,
             {"rule": {"interval": [{"field": "cronExpression", "expression": "0 7 * * *"}]}}, [0, 300]),
        http(wf, "Anomaly check", "POST", "={{ $env.ANALYST_API_URL }}/v1/alerts/anomaly", [220, 300],
             body="={{ JSON.stringify(Object.assign({lang: 'pt'}, $env.ANALYST_AS_OF ? {end: $env.ANALYST_AS_OF} : {})) }}",
             extra_options={"timeout": 120000}),
        node(wf, "Alert?", "n8n-nodes-base.if", 2.2,
             {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                             "conditions": [{"id": nid(wf, "c1"), "leftValue": "={{ $json.alert }}",
                                             "rightValue": "", "operator": {"type": "boolean", "operation": "true",
                                                                             "singleValue": True}}],
                             "combinator": "and"}, "options": {}}, [440, 300]),
        code(wf, "Format alert", FORMAT_ALERT, [660, 240]),
        telegram_send(wf, "Send alert", [880, 240]),
    ]
    extra, conn = run_now(wf, "Anomaly check")
    conns = link("Every day 07:00", "Anomaly check", "Alert?", "Format alert", "Send alert") | conn
    return workflow("Analyst · Daily chargeback anomaly alert", nodes + [extra], conns, "anAnomalyAlert01")


N8N_AGENT_PROMPT = """You are a data analyst at Pagare, a Brazilian payments company. Today is 2026-11-30.
Answer the user's question with data from the Postgres database using the SQL tool (PostgreSQL 16, schema public).
Inspect information_schema.columns first if you need the schema. Answer briefly with the numbers."""


def n8n_agent(with_dictionary: bool = False):
    """The comparison: n8n's native AI Agent + Postgres tool. Credentials are referenced by NAME only;
    evals/run_n8n_agent.py creates them locally from .env and never writes them to the repo."""
    wf = "n8n_agent" + ("_dict" if with_dictionary else "")
    prompt = N8N_AGENT_PROMPT
    if with_dictionary:
        from analyst.schema_rag import full_context
        prompt += "\n\nDATA DICTIONARY AND BUSINESS RULES (mandatory):\n" + full_context()
    nodes = [
        node(wf, "Question", "n8n-nodes-base.webhook", 2,
             {"httpMethod": "POST", "path": wf.replace("_", "-"), "responseMode": "responseNode", "options": {}},
             [0, 300], webhookId=nid(wf, "webhook")),
        node(wf, "AI Agent", "@n8n/n8n-nodes-langchain.agent", 1.7,
             {"promptType": "define", "text": "={{ $json.body.question }}",
              "options": {"systemMessage": prompt, "maxIterations": 8, "returnIntermediateSteps": True}},
             [240, 300]),
        node(wf, "OpenAI gpt-4.1-mini", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.2,
             {"model": {"__rl": True, "value": "gpt-4.1-mini", "mode": "list"}, "options": {"temperature": 0}},
             [160, 520], credentials={"openAiApi": {"id": "openaiLocal01", "name": "OpenAI (local)"}}),
        node(wf, "Postgres SQL tool", "n8n-nodes-base.postgresTool", 2.5,
             {"descriptionType": "manual",
              "toolDescription": "Run a SQL query on Pagare's Postgres database and get the rows back.",
              "operation": "executeQuery", "query": "={{ $fromAI('sql_query', 'The SQL query to run', 'string') }}",
              "options": {}},
             [360, 520], credentials={"postgres": {"id": "pgReadOnly01", "name": "Pagare read-only"}}),
        node(wf, "Respond", "n8n-nodes-base.respondToWebhook", 1.1,
             {"respondWith": "json", "responseBody": "={{ JSON.stringify($json) }}", "options": {}}, [480, 300]),
    ]
    conns = link("Question", "AI Agent", "Respond")
    conns["OpenAI gpt-4.1-mini"] = {"ai_languageModel": [[{"node": "AI Agent", "type": "ai_languageModel",
                                                            "index": 0}]]}
    conns["Postgres SQL tool"] = {"ai_tool": [[{"node": "AI Agent", "type": "ai_tool", "index": 0}]]}
    name = "Analyst · n8n native AI Agent" + (" + data dictionary" if with_dictionary else "") + " (comparison)"
    return workflow(name, nodes, conns, "anN8nAgent0" + ("2" if with_dictionary else "1"))


def main() -> None:
    files = {"telegram_conversation.json": conversation(), "weekly_report.json": weekly(),
             "anomaly_alert.json": anomaly(), "n8n_agent.json": n8n_agent(False),
             "n8n_agent_dictionary.json": n8n_agent(True)}
    for name, wf in files.items():
        text = json.dumps(wf, indent=2, ensure_ascii=False)
        assert "sk-" not in text and "lsv2_" not in text, name     # never a secret in an export
        (OUT / name).write_text(text + "\n", encoding="utf-8")
        print("wrote", name, len(wf["nodes"]), "nodes")


if __name__ == "__main__":
    main()
