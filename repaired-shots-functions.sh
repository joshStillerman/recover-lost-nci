# Load this from system Bash/Zsh startup files. No data is activated here.
_nci_functions_supported=0
if [ -n "${BASH_VERSION-}" ]; then
  if ! shopt -oq posix; then _nci_functions_supported=1; fi
elif [ -n "${ZSH_VERSION-}" ]; then
  _nci_functions_supported=1
fi
if [ "$_nci_functions_supported" = 1 ]; then
  if [ -z "${NCI_REPAIR_ENTRYPOINT-}" ]; then
    NCI_REPAIR_ENTRYPOINT=/usr/local/cmod/bin/activate-repaired-shots.sh
  fi
  if [ -z "${NCI_REPAIR_SHARED_LIB-}" ]; then
    NCI_REPAIR_SHARED_LIB=/usr/local/cmod/lib/nci-repair-access
  fi
  export NCI_REPAIR_ENTRYPOINT NCI_REPAIR_SHARED_LIB
  # eval keeps shells without hyphenated function names from parsing these
  # definitions. The text is static, and runs only in supported shells.
  eval '
activate-repaired-shots() {
  . "$NCI_REPAIR_ENTRYPOINT" "$@"
}
deactivate-repaired-shots() {
  . "$NCI_REPAIR_ENTRYPOINT" --deactivate "$@"
}
'
fi
unset _nci_functions_supported
