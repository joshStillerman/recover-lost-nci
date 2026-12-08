#!/bin/sh
# Update only client-side prompt code and its inspection/tests. No model,
# archive, database or existing repair-result operations are performed.
set -eu
umask 077
update_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
install_directory=${1:-$HOME/.local/lib/nci-repair}
app_directory=$install_directory/app
python_command=$install_directory/venv/bin/python
test -x "$python_command"
test -f "$app_directory/nci_repair.py"
test -f "$app_directory/logbook_model.py"
cd "$update_directory"
"$python_command" - <<'PY'
import hashlib
from pathlib import Path
for line in Path('SHA256SUMS').read_text().splitlines():
    expected,name=line.split('  ',1)
    if hashlib.sha256(Path(name).read_bytes()).hexdigest()!=expected:
        raise SystemExit('Checksum mismatch: '+name)
    print(name+': OK')
PY
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$update_directory:$app_directory" \
  "$python_command" -m unittest -q test_logbook_model
backup_directory=$(mktemp -d "$install_directory/prompt-backup-XXXXXXXX")
for filename in logbook_model.py test_logbook_model.py inspect_prompt.py; do
  if [ -f "$app_directory/$filename" ]; then
    cp -p "$app_directory/$filename" "$backup_directory/$filename"
  fi
  replacement=$(mktemp "$app_directory/.prompt-update-XXXXXXXX")
  cp "$update_directory/$filename" "$replacement"
  chmod 600 "$replacement"
  mv "$replacement" "$app_directory/$filename"
done
cd "$app_directory"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$app_directory" "$python_command" -c \
  'import logbook_model; print("Installed prompt policy:",logbook_model.PROMPT_POLICY)'
printf 'Previous files preserved in: %s\n' "$backup_directory"
