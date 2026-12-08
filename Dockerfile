# Agent Radar Vols : Python + Playwright (Chromium affiché dans un écran virtuel Xvfb)
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    TZ=America/Toronto \
    LANG=fr_CA.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        git xvfb xauth tzdata ca-certificates locales fonts-noto-core fonts-noto-color-emoji \
    && sed -i 's/# fr_CA.UTF-8/fr_CA.UTF-8/' /etc/locale.gen && locale-gen \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY radar ./radar
RUN pip install --no-cache-dir ".[dev]" \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY tests ./tests

# Chromium affiché (Google Flights Explorer ne charge pas sa carte sans affichage)
ENTRYPOINT ["xvfb-run", "-a", "-s", "-screen 0 1440x1000x24", "radar"]
CMD ["--help"]
