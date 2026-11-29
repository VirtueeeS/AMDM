FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1     PIP_NO_CACHE_DIR=1

WORKDIR /opt/amd-dashboard

RUN apt-get update     && apt-get install -y --no-install-recommends         bash ca-certificates openssh-client sqlite3     && rm -rf /var/lib/apt/lists/*

COPY . .
RUN chmod +x deploy/docker/entrypoint.sh

EXPOSE 8088
ENTRYPOINT [/opt/amd-dashboard/deploy/docker/entrypoint.sh]
CMD [dashboard]
