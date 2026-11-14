#!/bin/bash
mkdir -p /logs/verifier
REF_ARGS=()
[[ -f /tests/reference.json ]] && REF_ARGS=(--reference /tests/reference.json)
python3 /tests/verify.py \
    --output /app/output/extraction.json \
    --record /app/case/record.txt \
    "${REF_ARGS[@]}" \
    --details /logs/verifier/details.json \
    --reward /logs/verifier/reward.txt
