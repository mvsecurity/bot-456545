FROM python:3.11-slim

WORKDIR /app

# Instala dependências
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copia o código
COPY bot.py reports.py ./

# Volume para persistência do SQLite
VOLUME ["/data"]
ENV DB_PATH=/data/finance.db

CMD ["python", "bot.py"]
