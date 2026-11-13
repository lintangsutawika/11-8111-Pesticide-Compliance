FROM python:3.12-slim

# Tools so the agent can read label documents (PDF -> text, etc.).
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pypdf

WORKDIR /app

# Label documents (populated by main.py from the repo-level pesticide-labels/).
COPY pesticide-labels/ /app/pesticide-labels/

RUN mkdir -p /app/output
