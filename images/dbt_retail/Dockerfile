FROM python:3.12-slim AS runtime

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG ALL_PROXY

ENV DEBIAN_FRONTEND=noninteractive \
    DB_TYPE=duckdb \
    DUCKDB_PATH=/app/database/retail.duckdb \
    DBT_PROJECT_DIR_DUCKDB=/app/dbt_models_duckdb \
    DBT_PROFILES_DIR=/app/dbt_models_duckdb \
    DBT_SEND_ANONYMOUS_USAGE_STATS=False

RUN pip install --no-cache-dir \
    dbt-duckdb==1.10.0 \
    "dbt-core>=1.8.0,<1.11" \
    duckdb==1.4.3 \
    pytest==8.4.1 \
    pytest-json-ctrf==0.3.5 \
    numpy==1.26.4 \
    pandas==2.2.3

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    procps \
    && rm -rf /var/lib/apt/lists/*

FROM runtime AS builder

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG ALL_PROXY

COPY dbt_models_duckdb /app/dbt_models_duckdb
COPY database/retail.duckdb /app/database/retail.duckdb
COPY fix_data.py /tmp/fix_data.py
COPY task_stage/tests /opt/dbt-task/tests
COPY task_stage/solve.sh /opt/dbt-task/solve.sh

RUN python3 /tmp/fix_data.py && rm -f /tmp/fix_data.py

RUN cd /app/dbt_models_duckdb && \
    dbt deps --profiles-dir . && \
    dbt run --profiles-dir . --target dev

RUN mkdir -p /opt/dbt-packages && \
    cp -a /app/dbt_models_duckdb/dbt_packages/dbt_utils /opt/dbt-packages/dbt_utils && \
    printf 'packages:\n  - local: /opt/dbt-packages/dbt_utils\n' > /app/dbt_models_duckdb/packages.yml && \
    rm -f /app/dbt_models_duckdb/package-lock.yml && \
    cd /app/dbt_models_duckdb && \
    dbt deps --profiles-dir .

FROM runtime

COPY --from=builder /app/dbt_models_duckdb /app/dbt_models_duckdb
COPY --from=builder /app/database/retail.duckdb /app/database/retail.duckdb
COPY --from=builder /opt/dbt-packages /opt/dbt-packages
COPY --from=builder /opt/dbt-task /opt/dbt-task

# Remove proxy env from final image runtime
ENV HTTP_PROXY= HTTPS_PROXY= ALL_PROXY= http_proxy= https_proxy= all_proxy=

WORKDIR /app/dbt_models_duckdb
CMD ["sleep", "infinity"]
