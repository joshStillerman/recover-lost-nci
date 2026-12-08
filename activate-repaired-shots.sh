#!/bin/sh
# Shared entrypoint. SOURCE for shell path changes; --thin emits paired TDI.
_nci_activate_repaired_shots() {
  if [ "${1-}" = --help ] || [ "${1-}" = -h ]; then
    printf '%s\n' 'activate-repaired-shots [tree] [--server host[:port]]'
    printf '%s\n' 'deactivate-repaired-shots [tree]'
    printf '%s\n' 'Add --thin to emit TDI for the application connection. The source-script interface remains supported.'
    printf '%s\n' 'No tree selects default_tree_path. Activation only changes paths; it never copies shot files.'
    return 0
  fi
  _nci_operation=activate
  _nci_thin=0
  # --deactivate is an operation prefix; all other arguments go to the backend.
  if [ "${1-}" = --deactivate ]; then _nci_operation=deactivate; shift; fi
  for _nci_argument do
    if [ "$_nci_argument" = --thin ]; then _nci_thin=1; fi
  done
  _nci_sourced=1
  if [ -n "${BASH_VERSION-}" ]; then
    if [ "${BASH_SOURCE-}" = "$0" ]; then _nci_sourced=0; fi
  elif [ -n "${ZSH_VERSION-}" ]; then
    case "${ZSH_EVAL_CONTEXT-}" in *:file:*) ;; *) _nci_sourced=0 ;; esac
  else
    case "${0##*/}" in activate-repaired-shots.sh) _nci_sourced=0 ;; esac
  fi
  if [ "$_nci_sourced" != 1 ] && [ "$_nci_thin" != 1 ]; then
    printf '%s\n' 'Use the activate-repaired-shots / deactivate-repaired-shots shell functions.' >&2
    printf '%s\n' 'Use: source /usr/local/cmod/bin/activate-repaired-shots.sh [tree]' >&2
    printf '%s\n' 'Deactivate: source /usr/local/cmod/bin/activate-repaired-shots.sh --deactivate [tree]' >&2
    return 2
  fi
  if [ -n "${NCI_REPAIR_ACCESS-}" ]; then
    _nci_backend=$NCI_REPAIR_ACCESS
    _nci_python=0
  elif [ -r "${NCI_REPAIR_SHARED_LIB:-/usr/local/cmod/lib/nci-repair-access}/repair_access.py" ]; then
    _nci_backend=${NCI_REPAIR_SHARED_LIB:-/usr/local/cmod/lib/nci-repair-access}/repair_access.py
    _nci_python=1
  elif [ -x "$HOME/.local/lib/nci-repair/nci-repair-access" ]; then
    _nci_backend=$HOME/.local/lib/nci-repair/nci-repair-access
    _nci_python=0
  else
    printf '%s\n' 'Install the shared access helpers or set NCI_REPAIR_ACCESS to the existing nci-repair-access launcher.' >&2
    return 2
  fi
  _nci_run_access() {
    if [ "$_nci_python" = 1 ]; then
      python3 "$_nci_backend" environment "$_nci_operation" "$@"
    else
      "$_nci_backend" environment "$_nci_operation" "$@"
    fi
  }
  if [ "$_nci_thin" = 1 ]; then
    _nci_run_access "$@"
    return $?
  fi
  _nci_shell_code=$(_nci_run_access "$@") || return $?
  eval "$_nci_shell_code"
  _nci_result=$?
  unset _nci_shell_code
  return "$_nci_result"
}
_nci_activate_repaired_shots "$@"
