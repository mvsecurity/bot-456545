# 💰 Bot Financeiro no Telegram com IA

Controle financeiro pessoal completo direto pelo Telegram.
Registre despesas por foto ou texto, importe extratos bancários, converse com uma IA que conhece seus gastos reais e gere relatórios automáticos.

---

## ✨ Funcionalidades

### 📥 Registro de Despesas
| Como | O que fazer |
|------|-------------|
| 📸 Foto | Envie a foto de qualquer comprovante/recibo |
| 📝 Texto | Escreva naturalmente: _"Uber R$23,50"_ ou _"Almoço R$35 no Outback"_ |
| 📄 CSV | Envie o arquivo `.csv` do extrato do seu banco |

### 🤖 Chat com IA Financeira
Converse livremente sobre seus gastos. A IA tem acesso aos seus dados reais e responde com números precisos.

Exemplos de perguntas:
- _"Quanto gastei esse mês?"_
- _"Onde estou gastando mais?"_
- _"Compare meus gastos com o mês passado"_
- _"Onde posso economizar?"_
- _"Qual foi meu maior gasto?"_
- _"Quantas vezes fui ao mercado?"_

### 📊 Relatórios e Comandos
| Comando | Descrição |
|---------|-----------|
| `/start` | Menu principal e lista de comandos |
| `/chat` | Ativa o modo de chat livre com a IA financeira |
| `/despesa` | Volta ao modo de registro de despesas |
| `/limpar` | Apaga o histórico da conversa com a IA |
| `/relatorio` | Resumo de gastos do mês por categoria |
| `/grafico` | Gráfico de pizza com distribuição dos gastos |
| `/porlocal` | Ranking de gastos por estabelecimento |
| `/alertas` | Categorias que ultrapassaram o limite mensal |
| `/exportar` | Exporta planilha `.csv` com todas as transações |
| `/conciliar` | Conciliação entre extrato bancário e despesas registradas |

### 🔒 Segurança
- Whitelist de usuários — só você (e quem você autorizar) acessa
- Dados armazenados localmente em SQLite na sua própria máquina
- Imagens enviadas à API apenas para análise pontual, sem armazenamento

---

## 🏗️ Arquitetura

```
Telegram  →  bot.py  →  OpenRouter API (IA com fallback)
                ↓
           finance.db (SQLite local)
                ↓
           reports.py (gráficos e exportação CSV)
```

**Stack:**
- **Python 3.10+**
- **python-telegram-bot 21**
- **OpenRouter** — acesso gratuito a múltiplos modelos com fallback automático
- **SQLite** — banco local, zero configuração
- **Matplotlib** — gráficos

**Modelos de IA (todos gratuitos):**

| Uso | Ordem de tentativa |
|-----|--------------------|
| Texto/categorização | Llama 3.3 70B → Mistral 7B → Gemini Flash → Qwen 72B → DeepSeek 70B |
| Visão/fotos | Gemini Flash → Llama 3.2 Vision → Qwen VL |

Se um modelo estiver com rate limit, o bot tenta automaticamente o próximo.

---

## 🚀 Instalação

### Pré-requisitos — Python 3.10+

No Rocky Linux / RHEL:
```bash
sudo dnf install epel-release -y
sudo dnf install python3.11 -y
python3.11 --version
```

---

### 1. Criar o Bot no Telegram

1. Fale com **@BotFather** no Telegram
2. Digite `/newbot` e siga as instruções
3. **Copie o token** (formato: `1234567890:ABCdef...`)

---

### 2. Obter chave do OpenRouter (grátis, sem cartão)

1. Acesse **https://openrouter.ai** e crie uma conta
2. Vá em **Keys** → **Create Key**
3. **Copie a chave** (começa com `sk-or-...`)

---

### 3. Descobrir seu ID do Telegram

Fale com **@userinfobot** no Telegram — ele responde com seu ID numérico.

---

### 4. Instalar e configurar

```bash
cd ~/bot/bot\ financeiro

# Ambiente virtual
python3.11 -m venv venv
source venv/bin/activate

# Dependências
pip install -r requirements.txt

# Configurar credenciais
cp .env.example .env
nano .env
```

Conteúdo do `.env`:
```env
TELEGRAM_BOT_TOKEN=1234567890:ABCdef...
OPENROUTER_API_KEY=sk-or-...
DB_PATH=finance.db
```

Edite `bot.py` e adicione seu ID na whitelist:
```python
ALLOWED_USERS: set[int] = {
    123456789   # ← seu ID do Telegram
}
```

---

### 5. Rodar

```bash
# Foreground (para testar)
python bot.py

# Background (produção)
nohup python3.11 bot.py > bot.log 2>&1 &

# Ver logs
tail -f bot.log

# Parar
pkill -f bot.py
```

O banco `finance.db` é criado automaticamente na primeira execução.

---

## 📁 Estrutura do Projeto

```
bot financeiro/
├── bot.py           # Bot principal — handlers, IA, lógica financeira
├── reports.py       # Gráficos (matplotlib) e exportação CSV
├── requirements.txt # Dependências Python
├── .env             # Suas credenciais (nunca versionar!)
├── .env.example     # Modelo de configuração
├── Dockerfile       # Para deploy em container
├── finance.db       # Banco SQLite (criado automaticamente)
└── README.md        # Este arquivo
```

---

## 💬 Como Usar

### Registrar despesa por texto
```
Uber R$23,50
Almoço no McDonald's R$45
Farmácia Drogasil R$ 67,90
Conta de luz R$189
Academia mensal 99,90
```
O bot detecta automaticamente que é uma despesa (pela presença de valor), extrai os dados com IA e pede confirmação.

### Registrar por foto
Envie qualquer foto de comprovante, recibo ou nota fiscal. A IA extrai data, valor, local e categoria automaticamente.

### Chat com a IA
```
/chat

→ "Quanto gastei esse mês?"
→ "Compare com março"
→ "Onde posso cortar gastos?"
→ "Qual categoria cresceu mais?"
```

A IA recebe seu histórico financeiro real a cada mensagem e responde com dados precisos. O histórico da conversa é mantido durante a sessão.

Use `/despesa` para sair do modo chat.
Use `/limpar` para começar uma nova conversa.

### Importar extrato bancário
Envie um `.csv` exportado do seu banco. Colunas aceitas:

| Campo | Nomes de coluna aceitos |
|-------|------------------------|
| Data | `data`, `date`, `Data` |
| Descrição | `descricao`, `description`, `historico`, `Descrição` |
| Valor | `valor`, `amount`, `Valor` |

```csv
data,descricao,valor
15/01/2025,SUPERMERCADO EXTRA,85.50
16/01/2025,POSTO IPIRANGA,150.00
```

Após importar, use `/conciliar` para cruzar com suas despesas registradas.

---

## ⚙️ Configurações

### Limites de alerta (em `bot.py`)
```python
ALERT_THRESHOLDS = {
    "Alimentação": 1500.0,
    "Transporte":  600.0,
    "Lazer":       500.0,
    "Saúde":       800.0,
    "default":     1000.0,
}
```

### Usuários autorizados (em `bot.py`)
```python
ALLOWED_USERS: set[int] = {
    123456789,   # você
    987654321,   # familiar
}
```

### Tamanho do histórico de chat (em `bot.py`)
```python
CHAT_HISTORY_LIMIT = 20  # número de mensagens mantidas por sessão
```

---

## 💾 Backup e Migração

Todo o histórico está em `finance.db`. Para migrar para outra máquina, copie este arquivo junto com os demais.

Backup automático diário:
```bash
crontab -e
# Adicione:
0 2 * * * cp ~/bot/bot\ financeiro/finance.db ~/backups/finance_$(date +\%Y\%m\%d).db
```

---

## 🐳 Docker

```bash
docker build -t finance-bot .

docker run -d \
  --name finance-bot \
  --restart unless-stopped \
  -v $(pwd)/data:/data \
  -e TELEGRAM_BOT_TOKEN=seu_token \
  -e OPENROUTER_API_KEY=sua_chave \
  finance-bot
```

---

## 🗂️ Banco de Dados

Criado automaticamente. Para inspecionar:

```bash
sqlite3 finance.db
.tables
SELECT category, SUM(amount) FROM transactions GROUP BY category;
.quit
```

**Tabela `transactions`** — despesas registradas
`id` · `user_id` · `date` · `description` · `amount` · `category` · `source` · `place` · `reconciled` · `bank_ref` · `created_at`

**Tabela `bank_statements`** — linhas do extrato bancário
`id` · `user_id` · `date` · `description` · `amount` · `bank_ref` · `reconciled` · `created_at`

---

## 🔧 Solução de Problemas

| Erro | Causa | Solução |
|------|-------|---------|
| `KeyError: TELEGRAM_BOT_TOKEN` | `.env` não encontrado | Verifique se `.env` está na mesma pasta do `bot.py` |
| `401 Missing Authentication` | Chave inválida ou mal formatada | Confirme que não há espaços ou aspas no `.env` |
| `429 Rate limit` | Modelo gratuito sobrecarregado | Normal — o bot troca de modelo automaticamente |
| `Não consegui processar` | Resposta da IA fora do formato | Veja o erro detalhado no `bot.log` |
| Bot não responde | Processo parado | `tail -f bot.log` para ver o que houve |
