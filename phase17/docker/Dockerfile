# Match the pinned official CI Inspect sandbox dependency versions.
FROM python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e
RUN pip install --no-cache-dir pytest==9.1.1 pluggy==1.6.0 iniconfig==2.3.0 packaging==26.3 pygments==2.21.0 urllib3==2.8.0 \
    && useradd --create-home --uid 1000 runner \
    && mkdir -p /work && chown runner:runner /work
USER 1000:1000
WORKDIR /work
