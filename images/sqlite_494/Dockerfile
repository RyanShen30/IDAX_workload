FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends sqlite3 \
    && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /opt/db /workspace
COPY --chown=root:root european_football_2_template.sqlite /opt/db/european_football_2_template.sqlite
RUN chmod 444 /opt/db/european_football_2_template.sqlite
WORKDIR /workspace
