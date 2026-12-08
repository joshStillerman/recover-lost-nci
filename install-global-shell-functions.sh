#!/bin/sh
set -eu
package_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
shared_prefix=${1:-/usr/local/cmod}
if [ "$#" -gt 0 ]; then shift; fi
exec python3 "$package_directory/install_global_shell_functions.py" --prefix "$shared_prefix" "$@"
