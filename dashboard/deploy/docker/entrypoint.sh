#!/usr/bin/env bash
set -euo pipefail

cd /opt/amd-dashboard
mkdir -p cache keys logs

case dashboard in
  dashboard)
    exec python app.py
    ;;
  shell)
    exec bash
    ;;
  *)
    exec 
    ;;
esac
