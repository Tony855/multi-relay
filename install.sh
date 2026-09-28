#!/bin/bash
# WireGuard 中继安装器入口
set -Eeuo pipefail

readonly INSTALLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_ROOT="$INSTALLER_DIR"
export INSTALLER_DIR SCRIPT_ROOT

# shellcheck source=installer/lib.sh
source "$INSTALLER_DIR/installer/lib.sh"

main "$@"