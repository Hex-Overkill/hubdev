FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends nano nodejs && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir flask
ENV HOME=/tmp TERM=xterm-256color PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
