#!/bin/sh
set -eu
umask 077
package_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
update=0
if [ "${1-}" = --update ]; then update=1; shift; fi
install_directory=${1:-$HOME/.local/lib/nci-repair}
python_command=${NCI_REPAIR_PYTHON:-python3}
"$python_command" -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10 or newer is required"'
cd "$package_directory"
"$python_command" - <<'PY'
import hashlib
from pathlib import Path
for line in Path('SHA256SUMS').read_text().splitlines():
    expected,name=line.split('  ',1)
    if Path(name).is_absolute() or '..' in Path(name).parts:raise SystemExit('Invalid package manifest')
    if hashlib.sha256(Path(name).read_bytes()).hexdigest()!=expected:raise SystemExit('Checksum mismatch: '+name)
print('Package checksums verified.')
PY
if [ "$update" = 1 ]; then
  test -x "$install_directory/venv/bin/python"
  test -f "$install_directory/app/nci_repair.py"
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$package_directory" "$install_directory/venv/bin/python" -m unittest -q test_nci_recover test_batch_recovery test_tree_filename_lookup test_progression test_nci_repair test_logbook_model test_spectroscopy_rules test_repair_access test_shell_functions test_insertion_timing
  backup_directory=$(mktemp -d "$install_directory/update-backup-XXXXXXXX")
  cp -Rp "$install_directory/app" "$backup_directory/app"
  for filename in nci-repair nci-repair-access activate-repaired-shots.sh INSTALL-LINUX.md ACCESS-TRIAL.txt; do
    if [ -f "$install_directory/$filename" ]; then cp -p "$install_directory/$filename" "$backup_directory/$filename"; fi
  done
  printf 'Previous installation files backed up in: %s\n' "$backup_directory"
elif [ -e "$install_directory" ]; then
  echo 'Installation directory already exists; choose a new path.' >&2
  exit 1
fi
mkdir -p "$install_directory/app"
for filename in nci_repair.py batch_recover.py nci_recover.py fill_inline_consensus.py recovery_rules.py progression.py insertion_timing.py native_validate.py tree_filename_lookup.py repair_session.py repair_artifact.py prepared_triplet.py repair_access.py repair_mdsip_server.py logbook_client.py logbook_evidence.py logbook_support.py logbook_model.py inspect_prompt.py compare_dry_runs.py configure_credentials.py test_nci_recover.py test_batch_recovery.py test_tree_filename_lookup.py test_progression.py test_nci_repair.py test_logbook_model.py test_spectroscopy_rules.py test_repair_access.py test_insertion_timing.py; do
  replacement=$(mktemp "$install_directory/app/.install-XXXXXXXX")
  cp "$package_directory/$filename" "$replacement"
  chmod 600 "$replacement"
  mv "$replacement" "$install_directory/app/$filename"
done
cp "$package_directory/rerun-spectroscopy-repairs.sh" "$install_directory/app/rerun-spectroscopy-repairs.sh"
chmod 600 "$install_directory/app/rerun-spectroscopy-repairs.sh"
if [ "$update" = 0 ]; then
  cp "$package_directory/serve-local-llm.sh" "$install_directory/serve-local-llm.sh"
  chmod 700 "$install_directory/serve-local-llm.sh"
fi
cp "$package_directory/INSTALL-LINUX.md" "$package_directory/ACCESS-TRIAL.txt" "$install_directory/"
cp "$package_directory/activate-repaired-shots.sh" "$install_directory/activate-repaired-shots.sh"
chmod 755 "$install_directory/activate-repaired-shots.sh"
if [ "$update" = 0 ]; then
  cp "$package_directory/config.example.json" "$package_directory/node-rules.example.json" "$package_directory/node-rules.spectroscopy.json" "$package_directory/node-rules.spectroscopy.evidence.json" "$install_directory/"
  "$python_command" -m venv "$install_directory/venv"
fi
if [ "$update" = 0 ] && [ "${NCI_REPAIR_SKIP_DEPS:-0}" != 1 ]; then
  "$install_directory/venv/bin/python" -m pip install -r "$package_directory/requirements.txt"
fi
# Resolve paths into the launcher via Python so spaces/quotes remain safe.
"$install_directory/venv/bin/python" - "$install_directory" <<'PY'
from pathlib import Path
import shlex,sys
root=Path(sys.argv[1]).resolve()
for name,module in [('nci-repair','nci_repair.py'),('nci-repair-access','repair_access.py')]:
    launcher=root/name
    launcher.write_text('#!/bin/sh\nexec '+shlex.quote(str(root/'venv/bin/python'))+' '+shlex.quote(str(root/'app'/module))+' "$@"\n')
    launcher.chmod(0o700)
PY
printf 'Installed: %s/nci-repair\n' "$install_directory"
printf 'Read: %s/INSTALL-LINUX.md\n' "$install_directory"
