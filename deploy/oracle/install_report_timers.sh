#!/usr/bin/env bash
set -euo pipefail

unit_dir="$(dirname "$0")"
install -m 0644 "$unit_dir/alphapilot-report@.service" \
  "$unit_dir/alphapilot-report-domestic.timer" "$unit_dir/alphapilot-report-global.timer" \
  /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now alphapilot-report-domestic.timer alphapilot-report-global.timer
systemctl is-active alphapilot-report-domestic.timer alphapilot-report-global.timer
