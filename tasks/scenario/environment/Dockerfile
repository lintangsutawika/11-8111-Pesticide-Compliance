FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Populated by scripts/build_tasks.py: case record + extraction seed, and the
# labels for this case's EPA registration numbers only.
COPY case/ /app/case/
COPY pesticide-labels/ /app/pesticide-labels/

RUN mkdir -p /app/output
