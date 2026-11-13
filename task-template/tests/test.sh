#!/bin/bash
# Harbor verifier entrypoint. /tests is mounted only at verification time,
# so the expected verdict is never visible to the agent.
mkdir -p /logs/verifier

python3 /tests/verify.py \
    --expected /tests/expected.json \
    --answer /app/output/answer.json \
    --labels-dir /app/pesticide-labels \
    --details /logs/verifier/details.json

if [ $? -eq 0 ]; then
    echo 1 > /logs/verifier/reward.txt
else
    echo 0 > /logs/verifier/reward.txt
fi
