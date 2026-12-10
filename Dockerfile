FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RPA_HEADLESS=true \
    RPA_CHROME_BINARY=/usr/bin/chromium \
    RPA_CHROMEDRIVER_PATH=/usr/bin/chromedriver \
    TZ=America/Sao_Paulo

# Chromium + chromedriver do mesmo pacote Debian: versões sempre compatíveis entre si,
# sem download em runtime (Selenium Manager não é necessário no container).
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium chromium-driver fonts-liberation tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
RUN pip install .

COPY alembic.ini ./
COPY migrations ./migrations
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# Usuário sem privilégios (uid 1000 casa com o dono típico dos volumes montados no host).
RUN useradd --uid 1000 --create-home robo \
    && mkdir -p evidencias logs \
    && chown -R robo:robo /app \
    && chmod +x /usr/local/bin/entrypoint.sh
USER robo

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/saude', timeout=4)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
