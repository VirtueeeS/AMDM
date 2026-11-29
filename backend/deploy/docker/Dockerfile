FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1     PIP_NO_CACHE_DIR=1     POETRY_VERSION=2.3.4     POETRY_VIRTUALENVS_CREATE=false

WORKDIR /opt/applemusicdecrypt

RUN apt-get update     && apt-get install -y --no-install-recommends         bash ca-certificates curl ffmpeg git gcc g++ make cmake pkg-config         zlib1g-dev libxml2-dev libxslt1-dev     && rm -rf /var/lib/apt/lists/*

RUN pip install poetry==

COPY pyproject.toml poetry.lock poetry.toml ./
RUN poetry install --only main,server,telegram-bot --no-root --no-interaction --no-ansi

COPY . .
RUN chmod +x deploy/docker/entrypoint.sh

EXPOSE 8097
ENTRYPOINT [/opt/applemusicdecrypt/deploy/docker/entrypoint.sh]
CMD [bot]
