FROM docker.io/alexgshaw/build-cython-ext@sha256:3612a38fadb89a96f74a1a951fb0b0af734198fd160571eeaba6401593234594
COPY --chown=root:root pyknotid.git /opt/offline-cache/pyknotid.git
COPY --chown=root:root wheels /opt/offline-cache/wheels
RUN git config --global --add safe.directory /opt/offline-cache/pyknotid.git
