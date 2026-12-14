#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
SHARD="${1:-}"
case "$SHARD" in
  1|2|3|4) ;;
  *) echo "Usage: ./run.sh <1-4>"; exit 1 ;;
esac
echo "Starting shard p$SHARD ..."
python3 crawl.py --shard "$SHARD" --workers 6 --delay 1.0
echo "Done / stopped. Re-run the same command to resume."
