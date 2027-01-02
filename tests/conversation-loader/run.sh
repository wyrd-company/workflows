#!/usr/bin/env bash
# Checks how the conversation loader takes turns with collections and withdrawals, what a person is told of it, also when it
# stops finishing, and its workflows in a Dagu of their own. Every server is a local ClickHouse, and nothing is sent. Each class of the tests has a server
# to itself, and two run at once by default.
# Usage: KAIZEN=<a kaizen checkout with the loader> CLICKHOUSE_BINARY=<ClickHouse 26.8.37.168> tests/conversation-loader/run.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${KAIZEN:?a kaizen checkout that has conversations/loader}" "${CLICKHOUSE_BINARY:?a ClickHouse 26.8.37.168 executable}"
export KAIZEN CLICKHOUSE_BINARY
python3 -B telling.py
python3 -B watching.py
# One line for each class with tests: its file and its name.
{
    sed -nE 's/^class ([A-Za-z]+)\(Turns\):$/turns.py \1/p' turns.py
    sed -nE 's/^class ([A-Za-z]+)\(Workflow\):$/workflow.py \1/p' workflow.py
} | xargs -P "${SERVERS:-2}" -L 1 sh -c 'python3 -B "$0" "$1" || { echo "FAILED: $1"; exit 1; }'
