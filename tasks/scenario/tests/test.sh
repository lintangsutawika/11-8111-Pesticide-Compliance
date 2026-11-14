#!/bin/bash
mkdir -p /logs/verifier
python3 /tests/verify.py \
    --output /app/output/scenario.json \
    --spec /tests/spec.json \
    --labels-dir /app/pesticide-labels \
    --details /logs/verifier/details.json \
    --reward /logs/verifier/reward.txt
