FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STATE_PATH=/data/lumantir-state.json

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY lumantir_bots/ lumantir_bots/
COPY discord_bot.py slack_bot.py telegram_bot.py ./

RUN useradd --create-home --uid 10001 lumantir && mkdir -p /data && chown lumantir /data
USER lumantir
VOLUME ["/data"]

# BOT=discord | slack | telegram
CMD ["python", "-m", "lumantir_bots"]
