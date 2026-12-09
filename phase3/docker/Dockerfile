FROM python:3.12-slim

RUN useradd -m -u 1000 -s /bin/bash agent \
    && mkdir -p /work \
    && chown 1000:1000 /work

USER 1000:1000
WORKDIR /work
