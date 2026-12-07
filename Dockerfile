FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AURA_HEADLESS=1 \
    PORT=8790

WORKDIR /app

# Dependências Python
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Código da aplicação
COPY app.py config.py storage.py ./
COPY providers ./providers
COPY services ./services
COPY static ./static

# Diretório persistente de dados (montar volume em produção)
RUN mkdir -p /app/data/meetings /app/data/audio /app/data/exports /app/data/clips

EXPOSE 8790

CMD ["python", "app.py"]
