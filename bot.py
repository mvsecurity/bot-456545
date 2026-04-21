from __future__ import annotations

import os
from dotenv import load_dotenv
load_dotenv()  # carrega o arquivo .env automaticamente

import io
import csv
import json
import base64
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from openai import OpenAI
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

import functools
import reports

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN  = os.environ["TELEGRAM_BOT_TOKEN"]
OPENROUTER_KEY  = os.environ["OPENROUTER_API_KEY"]
DB_PATH         = os.environ.get("DB_PATH", "finance.db")

# ── Modelos OpenRouter ────────────────────────────────────────────────────────
# Lista de fallback — tenta o próximo se o anterior estiver com rate limit
TEXT_MODELS = [
    "openai/gpt-oss-120b:free"
    "nvidia/nemotron-3-super-120b-a12b:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "mistralai/mistral-7b-instruct:free",
    "google/gemini-2.0-flash-exp:free",
    "qwen/qwen3-coder:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "deepseek/deepseek-r1-distill-llama-70b:free",
]
VISION_MODELS = [
    "google/gemma-4-31b-it:free",
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.2-11b-vision-instruct:free",
    "qwen/qwen2-vl-7b-instruct:free",
]

ai = OpenAI(
    api_key=OPENROUTER_KEY,
    base_url="https://openrouter.ai/api/v1",
)


def _chat_with_fallback(messages: list, models: list, max_tokens: int = 500) -> str:
    """Tenta cada modelo da lista até um responder sem rate limit."""
    last_error = None
    for model in models:
        try:
            logger.info("Tentando modelo: %s", model)
            response = ai.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                messages=messages,
            )
            return response.choices[0].message.content
        except Exception as e:
            if "429" in str(e) or "rate" in str(e).lower():
                logger.warning("Modelo %s com rate limit, tentando próximo...", model)
                last_error = e
                continue
            raise
    raise Exception(f"Todos os modelos estão indisponíveis. Último erro: {last_error}")


def get_financial_context(user_id: int) -> str:
    """Monta um resumo financeiro do usuário para dar contexto à IA."""
    conn = db()
    today = datetime.today()
    month = today.strftime("%Y-%m")

    # Gastos do mês por categoria
    categorias = conn.execute(
        "SELECT category, SUM(amount), COUNT(*) FROM transactions "
        "WHERE user_id=? AND date LIKE ? GROUP BY category ORDER BY 2 DESC",
        (user_id, f"{month}%")
    ).fetchall()

    total_mes = sum(r[1] for r in categorias)

    # Últimas 10 transações
    ultimas = conn.execute(
        "SELECT date, description, amount, category, place FROM transactions "
        "WHERE user_id=? ORDER BY date DESC, id DESC LIMIT 10",
        (user_id,)
    ).fetchall()

    # Maiores gastos do mês
    maiores = conn.execute(
        "SELECT description, amount, category, place FROM transactions "
        "WHERE user_id=? AND date LIKE ? ORDER BY amount DESC LIMIT 5",
        (user_id, f"{month}%")
    ).fetchall()

    # Gastos dos últimos 3 meses para comparação
    historico = []
    for i in range(3):
        m = (today.replace(day=1) - __import__("datetime").timedelta(days=i*30))
        label = m.strftime("%Y-%m")
        total = conn.execute(
            "SELECT SUM(amount) FROM transactions WHERE user_id=? AND date LIKE ?",
            (user_id, f"{label}%")
        ).fetchone()[0] or 0
        historico.append((label, total))

    conn.close()

    # Monta o contexto em texto
    ctx_lines = [
        f"Data atual: {today.strftime('%d/%m/%Y')}",
        f"\n=== GASTOS DE {month} ===",
        f"Total gasto no mês: R$ {total_mes:.2f}",
    ]

    if categorias:
        ctx_lines.append("\nPor categoria:")
        for cat, amt, cnt in categorias:
            ctx_lines.append(f"  - {cat}: R$ {amt:.2f} ({cnt} transações)")

    if maiores:
        ctx_lines.append("\nMaiores gastos do mês:")
        for desc, amt, cat, place in maiores:
            local = f" em {place}" if place else ""
            ctx_lines.append(f"  - {desc}{local}: R$ {amt:.2f} [{cat}]")

    if ultimas:
        ctx_lines.append("\nÚltimas transações:")
        for date, desc, amt, cat, place in ultimas:
            local = f" ({place})" if place else ""
            ctx_lines.append(f"  - {date} | {desc}{local} | R$ {amt:.2f} | {cat}")

    if historico:
        ctx_lines.append("\nHistórico mensal:")
        for label, total in historico:
            ctx_lines.append(f"  - {label}: R$ {total:.2f}")

    # Alertas ativos
    alertas = check_alerts(user_id)
    if alertas:
        ctx_lines.append("\nAlertas ativos:")
        for a in alertas:
            ctx_lines.append(f"  - {a}")

    return "\n".join(ctx_lines)


CHAT_HISTORY_LIMIT = 20  # mensagens máximas no histórico por usuário

SYSTEM_PROMPT = """Você é um assistente financeiro pessoal inteligente e direto.
Você tem acesso ao histórico financeiro real do usuário (fornecido abaixo).
Responda sempre em português brasileiro, de forma clara e objetiva.

Suas capacidades:
- Analisar gastos e identificar padrões
- Sugerir onde o usuário pode economizar
- Responder perguntas sobre os gastos (quanto gastou, onde, quando)
- Dar conselhos financeiros personalizados baseados nos dados reais
- Comparar meses, categorias, locais
- Projetar gastos futuros com base no histórico

Seja direto, use números reais dos dados fornecidos, e dê insights úteis.
Quando não tiver dados suficientes para responder, diga claramente.
Não invente valores — use apenas os dados fornecidos."""

# ── Autenticação ──────────────────────────────────────────────────────────────
# Coloque aqui o(s) seu(s) ID(s) numérico(s) do Telegram.
# Para descobrir o seu ID: fale com @userinfobot no Telegram.
# Exemplo com múltiplos usuários: {111111111, 222222222}
ALLOWED_USERS: set[int] = {
    # SEU_ID_AQUI  ← substitua e descomente esta linha
}

def restricted(func):
    """Decorator que bloqueia qualquer usuário fora da ALLOWED_USERS."""
    @functools.wraps(func)
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        # Se a whitelist estiver vazia, avisa no log mas deixa passar
        # (útil durante o primeiro uso, antes de configurar o ID)
        if not ALLOWED_USERS:
            logger.warning(
                "⚠️  ALLOWED_USERS está vazia! Preencha com seu ID do Telegram em bot.py. "
                "Qualquer pessoa pode usar o bot agora."
            )
            return await func(update, ctx, *args, **kwargs)

        user_id = update.effective_user.id
        if user_id not in ALLOWED_USERS:
            logger.warning("Acesso negado para user_id=%s", user_id)
            await update.effective_message.reply_text("⛔ Acesso não autorizado.")
            return
        return await func(update, ctx, *args, **kwargs)
    return wrapper

# ── Expense categories ────────────────────────────────────────────────────────
CATEGORIES = [
    "Alimentação", "Transporte", "Saúde", "Educação",
    "Lazer", "Moradia", "Vestuário", "Serviços", "Outros"
]

ALERT_THRESHOLDS = {
    "Alimentação": 1500.0,
    "Transporte": 600.0,
    "Lazer": 500.0,
    "Saúde": 800.0,
    "default": 1000.0,
}

# ── Database ──────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS transactions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            date        TEXT    NOT NULL,
            description TEXT    NOT NULL,
            amount      REAL    NOT NULL,
            category    TEXT    NOT NULL,
            source      TEXT    NOT NULL DEFAULT 'manual',
            place       TEXT,
            reconciled  INTEGER NOT NULL DEFAULT 0,
            bank_ref    TEXT,
            created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS bank_statements (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            date        TEXT    NOT NULL,
            description TEXT    NOT NULL,
            amount      REAL    NOT NULL,
            bank_ref    TEXT,
            reconciled  INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
        );
    """)
    conn.commit()
    conn.close()


def db():
    return sqlite3.connect(DB_PATH)


# ── OpenRouter helpers ────────────────────────────────────────────────────────
def _extract_json(raw: str) -> dict:
    """Tenta extrair JSON de uma resposta que pode ter texto ao redor."""
    raw = raw.strip()

    # Remove blocos de código markdown: ```json ... ``` ou ``` ... ```
    if "```" in raw:
        parts = raw.split("```")
        for part in parts:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            if part.startswith("{"):
                raw = part
                break

    # Tenta parse direto
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Extrai o primeiro bloco { ... } que encontrar
    start = raw.find("{")
    end   = raw.rfind("}") + 1
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end])
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Não foi possível extrair JSON da resposta:\n{raw}")


def analyze_receipt_image(image_bytes: bytes, mime: str) -> dict:
    """Send receipt image to OpenRouter vision model and extract structured data."""
    b64 = base64.standard_b64encode(image_bytes).decode("utf-8")
    prompt = (
        "Analise este comprovante/recibo e retorne SOMENTE um JSON válido, "
        "sem nenhum texto antes ou depois, sem markdown, sem explicações.\n"
        "Formato exato:\n"
        '{"date":"YYYY-MM-DD","description":"nome do estabelecimento",'
        '"amount":0.00,"place":"nome do local",'
        '"category":"Alimentação|Transporte|Saúde|Educação|Lazer|Moradia|Vestuário|Serviços|Outros"}'
        "\nSe não souber um campo use null."
    )
    messages = [{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            {"type": "text", "text": prompt},
        ],
    }]
    raw = _chat_with_fallback(messages, VISION_MODELS, max_tokens=500)
    logger.info("analyze_receipt_image — resposta bruta: %s", raw)
    return _extract_json(raw)


def categorize_text(description: str) -> dict:
    """Ask OpenRouter to categorize a free-text expense."""
    today = datetime.today().strftime("%Y-%m-%d")
    prompt = (
        f"Hoje é {today}. Analise a despesa abaixo e retorne SOMENTE um JSON válido, "
        "sem nenhum texto antes ou depois, sem markdown, sem explicações.\n"
        f'Despesa: "{description}"\n'
        "Formato exato:\n"
        '{"date":"YYYY-MM-DD","description":"descrição limpa","amount":0.00,'
        '"place":"local ou null",'
        '"category":"Alimentação|Transporte|Saúde|Educação|Lazer|Moradia|Vestuário|Serviços|Outros"}'
    )
    messages = [{"role": "user", "content": prompt}]
    raw = _chat_with_fallback(messages, TEXT_MODELS, max_tokens=300)
    logger.info("categorize_text — resposta bruta: %s", raw)
    data = _extract_json(raw)

    if not data.get("date") or data["date"] in ("hoje", "today", "YYYY-MM-DD", None):
        data["date"] = today
    return data


# ── Reconciliation ────────────────────────────────────────────────────────────
def reconcile(user_id: int) -> dict:
    conn = db()
    c = conn.cursor()

    bank_rows = c.execute(
        "SELECT id, date, description, amount FROM bank_statements "
        "WHERE user_id=? AND reconciled=0", (user_id,)
    ).fetchall()

    manual_rows = c.execute(
        "SELECT id, date, description, amount FROM transactions "
        "WHERE user_id=? AND reconciled=0 AND source!='bank'", (user_id,)
    ).fetchall()

    matched, unmatched_bank, unmatched_manual = [], [], []

    for bid, bdate, bdesc, bamt in bank_rows:
        found = False
        for mid, mdate, mdesc, mamt in manual_rows:
            if abs(bamt - mamt) < 0.01:          # same amount
                matched.append((bid, mid, bdate, bdesc, bamt))
                # mark both reconciled
                c.execute("UPDATE bank_statements SET reconciled=1 WHERE id=?", (bid,))
                c.execute("UPDATE transactions SET reconciled=1, bank_ref=? WHERE id=?",
                          (str(bid), mid))
                found = True
                break
        if not found:
            unmatched_bank.append((bid, bdate, bdesc, bamt))

    for mid, mdate, mdesc, mamt in manual_rows:
        c.execute("SELECT reconciled FROM transactions WHERE id=?", (mid,))
        row = c.fetchone()
        if row and not row[0]:
            unmatched_manual.append((mid, mdate, mdesc, mamt))

    conn.commit()
    conn.close()
    return {
        "matched": matched,
        "unmatched_bank": unmatched_bank,
        "unmatched_manual": unmatched_manual,
    }


# ── Alert helper ──────────────────────────────────────────────────────────────
def check_alerts(user_id: int) -> list[str]:
    conn = db()
    c = conn.cursor()
    month = datetime.today().strftime("%Y-%m")
    rows = c.execute(
        "SELECT category, SUM(amount) FROM transactions "
        "WHERE user_id=? AND date LIKE ? GROUP BY category",
        (user_id, f"{month}%")
    ).fetchall()
    conn.close()

    alerts = []
    for cat, total in rows:
        limit = ALERT_THRESHOLDS.get(cat, ALERT_THRESHOLDS["default"])
        if total >= limit:
            pct = int(total / limit * 100)
            alerts.append(
                f"⚠️ *{cat}*: R$ {total:.2f} ({pct}% do limite R$ {limit:.2f})"
            )
    return alerts


# ── Telegram handlers ─────────────────────────────────────────────────────────
@restricted
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 *Assistente Financeiro*\n\n"
        "Eu ajudo você a controlar seus gastos!\n\n"
        "*Registrar despesas:*\n"
        "📸 Envie a *foto* de um comprovante\n"
        "📝 Escreva uma despesa: _Uber R$23_\n"
        "📄 Envie um *arquivo CSV* do extrato bancário\n\n"
        "*Chat com IA:*\n"
        "/chat — Conversar com a IA sobre seus gastos\n"
        "/despesa — Voltar ao modo de registro\n"
        "/limpar — Apagar histórico do chat\n\n"
        "*Relatórios:*\n"
        "/conciliar — Conciliar extrato com despesas\n"
        "/relatorio — Relatório do mês\n"
        "/grafico   — Gráfico de gastos\n"
        "/alertas   — Ver alertas de gastos\n"
        "/exportar  — Exportar planilha CSV\n"
        "/porlocal  — Gastos por local"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


@restricted
async def handle_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    msg = await update.message.reply_text("🔍 Analisando comprovante...")

    photo = update.message.photo[-1]
    file  = await ctx.bot.get_file(photo.file_id)
    buf   = io.BytesIO()
    await file.download_to_memory(buf)
    image_bytes = buf.getvalue()

    try:
        data = analyze_receipt_image(image_bytes, "image/jpeg")
    except Exception as e:
        logger.error("Receipt analysis error: %s", e)
        await msg.edit_text("❌ Não consegui ler o comprovante. Tente outra foto.")
        return

    # Store pending data in context for confirmation
    ctx.user_data["pending"] = {**data, "user_id": user_id, "source": "photo"}

    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirmar", callback_data="confirm"),
        InlineKeyboardButton("❌ Cancelar",  callback_data="cancel"),
    ]])

    lines = [
        "📋 *Dados extraídos:*\n",
        f"📅 Data: {data.get('date', '?')}",
        f"🏪 Local: {data.get('place') or '—'}",
        f"📝 Descrição: {data.get('description', '?')}",
        f"💰 Valor: R$ {data.get('amount', 0):.2f}",
        f"🏷️ Categoria: {data.get('category', '?')}",
    ]
    await msg.edit_text("\n".join(lines), reply_markup=kb, parse_mode="Markdown")


@restricted
async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text    = update.message.text.strip()

    if text.startswith("/"):
        return

    # Modo chat ativo?
    if ctx.user_data.get("modo_chat"):
        await _handle_chat(update, ctx, text)
        return

    # Tenta detectar se é uma despesa ou uma pergunta
    # Heurística: contém valor monetário → provavelmente despesa
    import re
    tem_valor = bool(re.search(r"R?\$?\s*\d+([.,]\d+)?", text, re.IGNORECASE))

    if tem_valor:
        await _handle_despesa(update, ctx, text)
    else:
        # Sem valor → trata como chat
        await _handle_chat(update, ctx, text)


async def _handle_despesa(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str):
    """Processa texto como registro de despesa."""
    user_id = update.effective_user.id
    msg = await update.message.reply_text("⚙️ Processando despesa...")

    try:
        data = categorize_text(text)
    except Exception as e:
        logger.error("Categorization error: %s", e, exc_info=True)
        await msg.edit_text(
            f"❌ Não consegui processar.\nErro: `{e}`\n\n"
            f"Tente: _Almoço R$35 no Outback_",
            parse_mode="Markdown"
        )
        return

    ctx.user_data["pending"] = {**data, "user_id": user_id, "source": "manual"}

    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirmar", callback_data="confirm"),
        InlineKeyboardButton("❌ Cancelar",  callback_data="cancel"),
    ]])
    lines = [
        "📋 *Despesa identificada:*\n",
        f"📅 Data: {data.get('date', '?')}",
        f"🏪 Local: {data.get('place') or '—'}",
        f"📝 Descrição: {data.get('description', '?')}",
        f"💰 Valor: R$ {data.get('amount', 0):.2f}",
        f"🏷️ Categoria: {data.get('category', '?')}",
    ]
    await msg.edit_text("\n".join(lines), reply_markup=kb, parse_mode="Markdown")


async def _handle_chat(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str):
    """Processa texto como conversa livre com a IA financeira."""
    user_id = update.effective_user.id
    msg = await update.message.reply_text("🤔 Pensando...")

    # Inicializa histórico se não existir
    if "chat_history" not in ctx.user_data:
        ctx.user_data["chat_history"] = []

    # Monta contexto financeiro atual
    fin_context = get_financial_context(user_id)

    # System prompt com dados financeiros embutidos
    system = f"{SYSTEM_PROMPT}\n\n=== DADOS FINANCEIROS DO USUÁRIO ===\n{fin_context}"

    # Histórico de conversa (últimas N mensagens)
    history = ctx.user_data["chat_history"][-CHAT_HISTORY_LIMIT:]

    messages = (
        [{"role": "system", "content": system}]
        + history
        + [{"role": "user", "content": text}]
    )

    try:
        resposta = _chat_with_fallback(messages, TEXT_MODELS, max_tokens=800)
    except Exception as e:
        logger.error("Chat error: %s", e, exc_info=True)
        await msg.edit_text(f"❌ Erro ao consultar IA: `{e}`", parse_mode="Markdown")
        return

    # Salva no histórico
    ctx.user_data["chat_history"] = history + [
        {"role": "user",      "content": text},
        {"role": "assistant", "content": resposta},
    ]

    await msg.edit_text(resposta)


@restricted
async def handle_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Handle CSV bank statement upload."""
    user_id  = update.effective_user.id
    document = update.message.document

    if not document.file_name.lower().endswith(".csv"):
        await update.message.reply_text("⚠️ Por favor envie um arquivo .csv")
        return

    msg  = await update.message.reply_text("📊 Importando extrato...")
    file = await ctx.bot.get_file(document.file_id)
    buf  = io.BytesIO()
    await file.download_to_memory(buf)
    buf.seek(0)

    text    = buf.read().decode("utf-8-sig", errors="replace")
    reader  = csv.DictReader(io.StringIO(text))
    count   = 0
    errors  = 0
    conn    = db()
    c       = conn.cursor()

    for row in reader:
        try:
            # Flexible field mapping
            date  = (row.get("data") or row.get("date") or row.get("Data") or "").strip()
            desc  = (row.get("descricao") or row.get("description") or
                     row.get("Descrição") or row.get("historico") or "").strip()
            raw   = (row.get("valor") or row.get("amount") or
                     row.get("Valor") or "0").strip()
            amount = float(raw.replace("R$","").replace(".","").replace(",",".").strip())
            ref    = row.get("id") or row.get("ref") or None

            if not date or not desc:
                continue

            # Normalize date  DD/MM/YYYY → YYYY-MM-DD
            if "/" in date:
                parts = date.split("/")
                if len(parts[2]) == 4:
                    date = f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"

            c.execute(
                "INSERT INTO bank_statements (user_id, date, description, amount, bank_ref) "
                "VALUES (?,?,?,?,?)",
                (user_id, date, desc, abs(amount), ref)
            )
            count += 1
        except Exception as e:
            logger.warning("CSV row error: %s | row: %s", e, row)
            errors += 1

    conn.commit()
    conn.close()

    reply = f"✅ Extrato importado!\n📥 {count} transações\n"
    if errors:
        reply += f"⚠️ {errors} linhas ignoradas\n"
    reply += "\nUse /conciliar para fazer a conciliação."
    await msg.edit_text(reply)


@restricted
async def button_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query   = update.callback_query
    user_id = query.from_user.id
    await query.answer()

    if query.data == "cancel":
        ctx.user_data.pop("pending", None)
        await query.edit_message_text("❌ Cancelado.")
        return

    if query.data == "confirm":
        data = ctx.user_data.pop("pending", None)
        if not data:
            await query.edit_message_text("⚠️ Nenhum dado pendente.")
            return

        conn = db()
        conn.execute(
            "INSERT INTO transactions (user_id, date, description, amount, category, source, place) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                user_id,
                data.get("date") or datetime.today().strftime("%Y-%m-%d"),
                data.get("description", ""),
                float(data.get("amount") or 0),
                data.get("category", "Outros"),
                data.get("source", "manual"),
                data.get("place"),
            ),
        )
        conn.commit()
        conn.close()

        # Check alerts
        alerts = check_alerts(user_id)
        reply  = "✅ *Despesa registrada!*"
        if alerts:
            reply += "\n\n" + "\n".join(alerts)

        await query.edit_message_text(reply, parse_mode="Markdown")


# ── Command handlers ──────────────────────────────────────────────────────────
@restricted
async def cmd_conciliar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    result  = reconcile(user_id)

    m   = result["matched"]
    ub  = result["unmatched_bank"]
    um  = result["unmatched_manual"]

    lines = [f"🔄 *Conciliação Bancária*\n",
             f"✅ Conciliados: {len(m)}",
             f"🏦 Somente no banco: {len(ub)}",
             f"📝 Somente nas suas entradas: {len(um)}\n"]

    if ub:
        lines.append("*Não encontrados nos seus registros:*")
        for _, d, desc, amt in ub[:5]:
            lines.append(f"  • {d} | {desc[:30]} | R$ {amt:.2f}")
        if len(ub) > 5:
            lines.append(f"  ... e mais {len(ub)-5}")

    if um:
        lines.append("\n*Não encontrados no extrato:*")
        for _, d, desc, amt in um[:5]:
            lines.append(f"  • {d} | {desc[:30]} | R$ {amt:.2f}")
        if len(um) > 5:
            lines.append(f"  ... e mais {len(um)-5}")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


@restricted
async def cmd_relatorio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    month   = datetime.today().strftime("%Y-%m")
    conn    = db()
    rows    = conn.execute(
        "SELECT category, SUM(amount), COUNT(*) FROM transactions "
        "WHERE user_id=? AND date LIKE ? GROUP BY category ORDER BY 2 DESC",
        (user_id, f"{month}%")
    ).fetchall()
    total = conn.execute(
        "SELECT SUM(amount) FROM transactions WHERE user_id=? AND date LIKE ?",
        (user_id, f"{month}%")
    ).fetchone()[0] or 0
    conn.close()

    if not rows:
        await update.message.reply_text("📭 Nenhuma despesa neste mês.")
        return

    lines = [f"📊 *Relatório — {month}*\n"]
    for cat, amt, cnt in rows:
        bar = "█" * int(amt / total * 20) if total else ""
        lines.append(f"*{cat}*: R$ {amt:.2f} ({cnt}x)\n{bar}")
    lines.append(f"\n💰 *Total: R$ {total:.2f}*")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


@restricted
async def cmd_alertas(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    alerts = check_alerts(update.effective_user.id)
    if alerts:
        await update.message.reply_text(
            "🚨 *Alertas de gastos:*\n\n" + "\n".join(alerts),
            parse_mode="Markdown"
        )
    else:
        await update.message.reply_text("✅ Nenhum alerta! Gastos dentro dos limites.")


@restricted
async def cmd_porlocal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    conn    = db()
    rows    = conn.execute(
        "SELECT place, SUM(amount), COUNT(*) FROM transactions "
        "WHERE user_id=? AND place IS NOT NULL AND place!='' "
        "GROUP BY place ORDER BY 2 DESC LIMIT 15",
        (user_id,)
    ).fetchall()
    conn.close()

    if not rows:
        await update.message.reply_text("📭 Nenhum local registrado ainda.")
        return

    lines = ["🗺️ *Gastos por Local*\n"]
    for place, amt, cnt in rows:
        lines.append(f"📍 *{place}*\n   R$ {amt:.2f} em {cnt} visita(s)")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


@restricted
async def cmd_grafico(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    buf     = reports.pie_chart(user_id, DB_PATH)
    if buf is None:
        await update.message.reply_text("📭 Nenhuma despesa para gerar gráfico.")
        return
    await update.message.reply_photo(photo=buf, caption="📊 Distribuição de gastos do mês")


@restricted
async def cmd_exportar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    buf, name = reports.export_csv(user_id, DB_PATH)
    await update.message.reply_document(document=buf, filename=name,
                                        caption="📎 Planilha de despesas exportada")


@restricted
async def cmd_chat(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Ativa o modo chat livre com a IA."""
    ctx.user_data["modo_chat"] = True
    ctx.user_data["chat_history"] = []  # começa conversa nova
    await update.message.reply_text(
        "🤖 *Modo Chat Financeiro ativado!*\n\n"
        "Agora pode me perguntar qualquer coisa sobre seus gastos.\n\n"
        "Exemplos:\n"
        "• _Quanto gastei esse mês?_\n"
        "• _Onde estou gastando mais?_\n"
        "• _Compare meus gastos com o mês passado_\n"
        "• _Onde posso economizar?_\n"
        "• _Qual foi meu maior gasto?_\n\n"
        "Use /despesa para voltar a registrar despesas.\n"
        "Use /limpar para apagar o histórico desta conversa.",
        parse_mode="Markdown"
    )


@restricted
async def cmd_despesa(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Volta ao modo de registro de despesas."""
    ctx.user_data["modo_chat"] = False
    await update.message.reply_text(
        "💰 *Modo Despesa ativado!*\n\n"
        "Envie uma despesa em texto ou foto de comprovante.\n"
        "Exemplo: _Uber R$23,50_",
        parse_mode="Markdown"
    )


@restricted
async def cmd_limpar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Limpa o histórico de conversa do chat."""
    ctx.user_data["chat_history"] = []
    await update.message.reply_text("🧹 Histórico de conversa apagado!")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start",     start))
    app.add_handler(CommandHandler("chat",      cmd_chat))
    app.add_handler(CommandHandler("despesa",   cmd_despesa))
    app.add_handler(CommandHandler("limpar",    cmd_limpar))
    app.add_handler(CommandHandler("conciliar", cmd_conciliar))
    app.add_handler(CommandHandler("relatorio", cmd_relatorio))
    app.add_handler(CommandHandler("alertas",   cmd_alertas))
    app.add_handler(CommandHandler("grafico",   cmd_grafico))
    app.add_handler(CommandHandler("exportar",  cmd_exportar))
    app.add_handler(CommandHandler("porlocal",  cmd_porlocal))

    app.add_handler(MessageHandler(filters.PHOTO,    handle_photo))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_callback))

    logger.info("Bot started. Polling...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
