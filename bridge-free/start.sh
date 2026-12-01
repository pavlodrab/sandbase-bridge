#!/bin/sh
cd "$(dirname "$0")"
exec python3 -u server.py >> bridge.log 2>&1
