# syntax=docker/dockerfile:1
# Folder sandbox image (doc 17 part 4 §2). Build context: runs/folders/<id>/context, a staged copy
# of the user's folder, never the folder itself. Dependencies first, so an edit to the code
# rebuilds only the last layers. The build is the only step with network.
ARG BASE=aeropatch-sandbox-base:latest
FROM ${BASE}

USER root
ARG APT=""
RUN if [ -n "$APT" ]; then apt-get update && apt-get install -y --no-install-recommends $APT \
        && rm -rf /var/lib/apt/lists/*; fi
COPY deps/ /opt/deps/
# A link's copy (UNTRUSTED=1) installs binary wheels only, so no dependency's setup.py runs with network.
# The requirements files were filtered host-side (folder.sanitize_requirement_lines): no index or URL options.
ARG ONLY_BINARY=""
ARG UNTRUSTED=""
RUN --mount=type=secret,id=ca,required=false \
    if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    for f in /opt/deps/*.txt; do [ -f "$f" ] && pip install $ONLY_BINARY -r "$f" || exit 1; done; true

COPY repo /opt/scenario/repo
ARG EDITABLE=""
# The project's own install runs its setup.py or build backend. For the user's own folder that is their code,
# built with network as before. For a stranger's copy of a link it runs with NO network, no dependencies
# fetched and no build isolation (the build tools come from this separate, network-enabled step).
RUN --mount=type=secret,id=ca,required=false \
    if [ -n "$EDITABLE" ] && [ -n "$UNTRUSTED" ]; then \
        if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
        pip install setuptools wheel || true; fi
RUN --network=none \
    if [ -n "$EDITABLE" ] && [ -n "$UNTRUSTED" ]; then cd /tmp && cp -r /opt/scenario/repo /tmp/build && \
        (pip install --no-deps --no-build-isolation /tmp/build || true) && rm -rf /tmp/build; fi
RUN --mount=type=secret,id=ca,required=false \
    if [ -n "$EDITABLE" ] && [ -z "$UNTRUSTED" ]; then cd /tmp && cp -r /opt/scenario/repo /tmp/build && \
        (pip install "/tmp/build[test,tests,testing,dev]" || pip install /tmp/build) && rm -rf /tmp/build; fi
COPY extra/ /opt/scenario/
COPY folder_run.sh folder_runner.py /opt/folder/
RUN chmod -R a-w /opt/scenario && chmod 555 /opt/folder/folder_run.sh /opt/folder/folder_runner.py

USER 10001:10001
WORKDIR /work
CMD ["/opt/folder/folder_run.sh"]
