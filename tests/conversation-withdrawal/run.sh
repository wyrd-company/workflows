#!/bin/sh
# Checks the withdrawal of a value: the launcher and its private file, and then the whole workflow on a Dagu and a ClickHouse
# of its own. Needs ClickHouse 26.8.37.168 on the PATH or in $CLICKHOUSE_BINARY, and in $KAIZEN a kaizen checkout that has
# conversations/loader/withdraw.py (by default the main one). Usage: tests/conversation-withdrawal/run.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
export KAIZEN="${KAIZEN:-/workspace/kaizen/kaizen/main}" PATH="$here/../../bin:$PATH"
"$here/launcher.py"
uv run --quiet --locked --project "$KAIZEN/conversations/scanner" python -B "$here/whole.py" "$@"
