# Use the official CI base by default; the launcher can reuse the local Phase3 base.
ARG BASE_IMAGE=python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e
FROM ${BASE_IMAGE}
USER root
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN python -c 'import sys; assert sys.version_info[:2] == (3,12), sys.version' \
    && python -m pip install --no-cache-dir --index-url "$PIP_INDEX_URL" pytest==9.1.1 pluggy==1.6.0 iniconfig==2.3.0 packaging==26.3 pygments==2.21.0 urllib3==2.8.0 \
    && (getent passwd 1000 >/dev/null || useradd --create-home --uid 1000 runner) \
    && mkdir -p /work && chown 1000:1000 /work
USER 1000:1000
WORKDIR /work
