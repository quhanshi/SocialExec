FROM python:3.9-slim

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get -o Acquire::Retries=4 update && apt-get -o Acquire::Retries=4 install -y --no-install-recommends \
    g++ \
    make \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir cmake cffi numpy

WORKDIR /opt/hle
COPY hle_src/ /opt/hle/
RUN cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    && cmake --build build -j"$(nproc)" \
    && cp build/hanabi_learning_environment/libpyhanabi.so /opt/hle/hanabi_learning_environment/ \
    && chmod -R a+rX /opt/hle

COPY hle_worker.py /opt/hle_worker.py
RUN useradd --create-home --uid 1000 runner && chmod a+rX /opt/hle_worker.py

USER 1000:1000
WORKDIR /work
ENV PYTHONPATH=/opt/hle
ENTRYPOINT ["python3", "-u", "/opt/hle_worker.py"]
