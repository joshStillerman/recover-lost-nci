#!/bin/sh
# Update proposal-generation code only. No archive, logbook, model or view access.
set -eu
umask 077
update_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
install_directory=${1:-$HOME/.local/lib/nci-repair}
app_directory=$install_directory/app
python_command=$install_directory/venv/bin/python
test -x "$python_command"
test -f "$app_directory/nci_repair.py"
cd "$update_directory"
"$python_command" - <<'PY'
import hashlib
from pathlib import Path
for line in Path('SHA256SUMS').read_text().splitlines():
    expected,name=line.split('  ',1)
    if Path(name).is_absolute() or '..' in Path(name).parts:
        raise SystemExit('Invalid update manifest')
    if hashlib.sha256(Path(name).read_bytes()).hexdigest()!=expected:
        raise SystemExit('Checksum mismatch: '+name)
print('Update checksums verified.')
PY
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$update_directory:$app_directory" \
  "$python_command" -m unittest -q test_nci_recover test_batch_recovery test_progression test_insertion_timing
backup_directory=$(mktemp -d "$install_directory/insertion-policy-backup-XXXXXXXX")
for filename in nci_recover.py batch_recover.py insertion_timing.py test_insertion_timing.py; do
  if [ -f "$app_directory/$filename" ]; then
    cp -p "$app_directory/$filename" "$backup_directory/$filename"
  fi
  replacement=$(mktemp "$app_directory/.insertion-policy-XXXXXXXX")
  cp "$update_directory/$filename" "$replacement"
  chmod 600 "$replacement"
  mv "$replacement" "$app_directory/$filename"
done
cd "$app_directory"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$app_directory" "$python_command" -c \
  'import insertion_timing; print("Installed insertion-time policy:", insertion_timing.POLICY)'
printf 'Previous files preserved in: %s\n' "$backup_directory"
