#!/bin/bash
# record.txt, extraction.json, rubric.md and guidelines.md are copies placed in tests/ by
# build_tasks.py, so the judge does not depend on files the agent could edit.
mkdir -p /logs/verifier
python3 /tests/verify.py \
    --output /app/output/scenario.json \
    --spec /tests/spec.json \
    --labels-dir /app/pesticide-labels \
    --record /tests/record.txt \
    --extraction /tests/extraction.json \
    --rubric /tests/rubric.md \
    --guidelines /tests/guidelines.md \
    --details /logs/verifier/details.json \
    --reward /logs/verifier/reward.txt
