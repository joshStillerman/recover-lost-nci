# Install as /etc/profile.d/nci-repaired-shots.sh (mode 0644).
# Defines Bash/Zsh commands; loading this file does not activate repaired data.
# Shell path changes are self-contained: no Python, installer or other files.
# --thin retains the existing shared helper/TDI interface, if installed.

_nci_repaired_shots_path() {
  local _nci_rs_operation=$1
  shift
  local _nci_rs_argument _nci_rs_entrypoint
  for _nci_rs_argument do
    if [ "$_nci_rs_argument" = --thin ]; then
      _nci_rs_entrypoint=${NCI_REPAIR_ENTRYPOINT:-/usr/local/cmod/bin/activate-repaired-shots.sh}
      if [ ! -r "$_nci_rs_entrypoint" ]; then
        printf '%s\n' 'Thin clients need TDI getenv/setenv on their existing connection; the optional shared TDI helper is not installed.' >&2
        return 2
      fi
      if [ "$_nci_rs_operation" = deactivate ]; then
        . "$_nci_rs_entrypoint" --deactivate "$@"
      else
        . "$_nci_rs_entrypoint" "$@"
      fi
      return $?
    fi
  done
  local _nci_rs_tree= _nci_rs_server= _nci_rs_local=0
  local _nci_rs_directory=/cmod/trees/archives/repaired-shots
  while [ "$#" -gt 0 ]; do
    case $1 in
      --help|-h)
        printf '%s\n' 'activate-repaired-shots [tree] [--server host[:port] | --local]' 'deactivate-repaired-shots [tree]' 'No tree selects default_tree_path. Close trees before changing paths.'
        return 0 ;;
      --server|--directory)
        if [ "$#" -lt 2 ] || [ -z "$2" ]; then
          printf 'Missing value for %s\n' "$1" >&2; return 2
        fi
        if [ "$1" = --server ]; then _nci_rs_server=$2; else _nci_rs_directory=$2; fi
        shift 2 ;;
      --local) _nci_rs_local=1; shift ;;
      -*) printf 'Unknown option: %s\n' "$1" >&2; return 2 ;;
      *)
        if [ -n "$_nci_rs_tree" ]; then printf '%s\n' 'Specify at most one tree.' >&2; return 2; fi
        _nci_rs_tree=$1; shift ;;
    esac
  done
  case $_nci_rs_tree in
    '') ;;
    [!a-z]*|*[!a-z0-9_]*) printf '%s\n' 'Use a lowercase tree name with letters, digits or underscores.' >&2; return 2 ;;
  esac
  case $_nci_rs_directory in
    /*) ;;
    *) printf '%s\n' 'The repaired-shot directory must be absolute.' >&2; return 2 ;;
  esac
  case $_nci_rs_directory in
    *';'*|*'
'*|*"$(printf '\r')"*) printf '%s\n' 'Invalid repaired-shot directory.' >&2; return 2 ;;
  esac
  local _nci_rs_variable=default_tree_path
  if [ -n "$_nci_rs_tree" ]; then _nci_rs_variable=${_nci_rs_tree}_path; fi
  local _nci_rs_state=_nci_repaired_${_nci_rs_variable}
  local _nci_rs_old _nci_rs_set _nci_rs_active _nci_rs_expected _nci_rs_previous _nci_rs_prefix _nci_rs_saved_prefix
  # Only validated variable names enter eval. Values are expanded by the shell
  # as assignment values; their contents are never parsed as shell commands.
  eval "_nci_rs_old=\${${_nci_rs_variable}-}"
  eval "_nci_rs_set=\${${_nci_rs_variable}+x}"
  eval "_nci_rs_active=\${${_nci_rs_state}_active-}"
  eval "_nci_rs_expected=\${${_nci_rs_state}_expected-}"
  if [ "$_nci_rs_operation" = deactivate ]; then
    if [ "$_nci_rs_active" != 1 ]; then printf 'No repaired-shot path is active for %s.\n' "$_nci_rs_variable" >&2; return 2; fi
    if [ "$_nci_rs_old" != "$_nci_rs_expected" ]; then printf '%s\n' 'Tree path changed; settings preserved.' >&2; return 2; fi
    eval "_nci_rs_set=\${${_nci_rs_state}_set-}"
    eval "_nci_rs_previous=\${${_nci_rs_state}_previous-}"
    if [ "$_nci_rs_set" = x ]; then
      export "$_nci_rs_variable=$_nci_rs_previous" || return $?
    else
      unset "$_nci_rs_variable" || return $?
    fi
    unset "${_nci_rs_state}_set" "${_nci_rs_state}_previous" "${_nci_rs_state}_fallback" "${_nci_rs_state}_prefix" "${_nci_rs_state}_expected" "${_nci_rs_state}_active"
    printf 'Repaired-shot path deactivated: %s restored.\n' "$_nci_rs_variable" >&2
    return 0
  fi
  local _nci_rs_fallback=${_nci_rs_old:-${default_tree_path-}}
  local _nci_rs_remaining=$_nci_rs_fallback _nci_rs_entry
  if [ -z "$_nci_rs_server" ] && [ "$_nci_rs_local" = 0 ]; then
    while [ -n "$_nci_rs_remaining" ]; do
      _nci_rs_entry=${_nci_rs_remaining%%;*}
      case $_nci_rs_entry in *::*) _nci_rs_server=${_nci_rs_entry%%::*}; break ;; esac
      case $_nci_rs_remaining in *';'*) _nci_rs_remaining=${_nci_rs_remaining#*;} ;; *) break ;; esac
    done
  fi
  case $_nci_rs_server in
    *[!a-zA-Z0-9_.:-]*|*::*|:*) printf '%s\n' 'Use a server name or hostname:port.' >&2; return 2 ;;
  esac
  _nci_rs_prefix=$_nci_rs_directory
  if [ -n "$_nci_rs_server" ]; then _nci_rs_prefix=$_nci_rs_server::$_nci_rs_directory; fi
  if [ "$_nci_rs_active" = 1 ]; then
    eval "_nci_rs_saved_prefix=\${${_nci_rs_state}_prefix-}"
    if [ "$_nci_rs_old" != "$_nci_rs_expected" ] || [ "$_nci_rs_prefix" != "$_nci_rs_saved_prefix" ]; then
      printf '%s\n' 'A repair path is active but its settings changed; deactivate that view first.' >&2; return 2
    fi
    printf '%s\n' 'Repaired-shot path is already active.' >&2
    return 0
  fi
  _nci_rs_expected=$_nci_rs_prefix${_nci_rs_fallback:+;$_nci_rs_fallback}
  export "$_nci_rs_variable=$_nci_rs_expected" || return $?
  eval "${_nci_rs_state}_set=\$_nci_rs_set"
  eval "${_nci_rs_state}_previous=\$_nci_rs_old"
  eval "${_nci_rs_state}_prefix=\$_nci_rs_prefix"
  eval "${_nci_rs_state}_expected=\$_nci_rs_expected"
  eval "${_nci_rs_state}_active=1"
  printf 'Repaired-shot path active: %s -> %s; consult the per-shot repair caveats.\n' "$_nci_rs_variable" "$_nci_rs_prefix" >&2
}

_nci_rs_supported=0
if [ -n "${BASH_VERSION-}" ]; then
  if ! shopt -oq posix; then _nci_rs_supported=1; fi
elif [ -n "${ZSH_VERSION-}" ]; then
  _nci_rs_supported=1
fi
if [ "$_nci_rs_supported" = 1 ]; then
  eval '
activate-repaired-shots() { _nci_repaired_shots_path activate "$@"; }
deactivate-repaired-shots() { _nci_repaired_shots_path deactivate "$@"; }
'
fi
unset _nci_rs_supported
