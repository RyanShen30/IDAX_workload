FROM docker.io/alexgshaw/count-dataset-tokens@sha256:9c513c4ba342bd95be501f6f5eadd4806a2b18749c87c251615825100130232d
COPY --chown=root:root wheels /opt/offline-cache/wheels
COPY --chown=root:root hf-cache.tar /opt/offline-cache/hf-cache.tar
COPY --chown=root:root train-00000-of-00001.parquet /opt/offline-cache/train-00000-of-00001.parquet
COPY --chown=root:root README.md /opt/offline-cache/README.md
