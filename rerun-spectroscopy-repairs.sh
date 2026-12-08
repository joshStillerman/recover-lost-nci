#!/usr/bin/env bash
# Run on MFEDATA01 after installing the version with --fresh/--check-target.
# Removes only the five per-shot repaired files, never original archive files.
set -euo pipefail
shopt -s nullglob

repair_directory=/cmod/trees/archives/repaired-shots
repair_command=$HOME/.local/lib/nci-repair/nci-repair
a100_config=/tmp/nci-repair-a100.json
node_rules=/tmp/nci-repair-linux/node-rules.spectroscopy.json

test -d "$repair_directory"
test -x "$repair_command"
test -r "$a100_config"
test -r "$node_rules"
help_text=$("$repair_command" --help)
case $help_text in *--fresh*) ;; *) echo 'Install the updated nci-repair with --fresh before deleting any files.' >&2; exit 1 ;; esac
case $help_text in *--check-target*) ;; *) echo 'Install the updated nci-repair with --check-target before deleting any files.' >&2; exit 1 ;; esac
check_a100() {
  curl -fsS http://127.0.0.1:11435/api/tags --connect-timeout 5 --max-time 15 >/dev/null
}
check_a100

options=(--config "$a100_config" --model qwen3:32b --node-rules "$node_rules"
         --repair-directory "$repair_directory")

# Save the initial shot list before deleting anything. Logs persist under HOME,
# rather than disappearing with /tmp. Each new run has its own private folder.
umask 077
log_root=${NCI_REPAIR_RERUN_LOG_ROOT:-$HOME/.local/state/nci-repair/reruns}
mkdir -p -- "$log_root"
run_directory=$(mktemp -d "$log_root/run-XXXXXXXX")
shots_file=$run_directory/shots.txt
success_file=$run_directory/successes.txt
failure_file=$run_directory/failures.txt
results_file=$run_directory/results.tsv
: >"$shots_file"
: >"$success_file"
: >"$failure_file"
printf 'shot\tstatus\tphase\texit_code\tlog_file\n' >"$results_file"
success_count=0
failure_count=0
total_count=0

for tree_file in "$repair_directory"/spectroscopy_*.tree; do
  shot=${tree_file##*/}
  shot=${shot#spectroscopy_}
  shot=${shot%.tree}
  [[ "$shot" =~ ^[0-9]+$ ]] || continue
  printf '%s\n' "$shot" >>"$shots_file"
  total_count=$((total_count + 1))
done

record_result() {
  local shot=$1 result=$2 phase=$3 exit_code=$4 log_file=$5
  printf '%s\t%s\t%s\t%s\t%s\n' "$shot" "$result" "$phase" "$exit_code" "$log_file" >>"$results_file"
  printf '\nResult: %s; phase: %s; exit code: %s\n' "$result" "$phase" "$exit_code" >>"$log_file"
  if [[ "$result" == SUCCESS ]]; then
    success_count=$((success_count + 1))
    printf '%s\n' "$shot" >>"$success_file"
  else
    failure_count=$((failure_count + 1))
    printf '%s\n' "$shot" >>"$failure_file"
  fi
  printf '%s: spectroscopy %s (%s, exit %s); log: %s\n' "$result" "$shot" "$phase" "$exit_code" "$log_file"
}

printf 'Run logs and results: %s\n' "$run_directory"
while IFS= read -r shot; do
  shot_log=$run_directory/spectroscopy_$shot.log
  printf 'Rebuilding spectroscopy %s\n' "$shot" >"$shot_log"
  printf '\nRebuilding spectroscopy %s; log: %s\n' "$shot" "$shot_log"

  # If the tunnel drops mid-run, do not remove this shot's repaired files.
  if check_a100 >>"$shot_log" 2>&1; then :; else
    exit_code=$?
    record_result "$shot" FAILED a100_endpoint "$exit_code" "$shot_log"
    continue
  fi

  # Refuse an intact original, missing original tree/datafile, or bad lookup
  # BEFORE removing even one file from the repaired directory.
  printf '\nChecking original-shot eligibility\n' >>"$shot_log"
  if "$repair_command" spectroscopy "$shot" --check-target "${options[@]}" >>"$shot_log" 2>&1; then :; else
    exit_code=$?
    record_result "$shot" FAILED eligibility "$exit_code" "$shot_log"
    continue
  fi

  stem=$repair_directory/spectroscopy_$shot
  printf '\nRemoving the five repaired files\n' >>"$shot_log"
  if rm -f -- "$stem.tree" "$stem.datafile" "$stem.characteristics" \
      "$stem.repair.json" "$stem.repair-logbook.txt" >>"$shot_log" 2>&1; then :; else
    exit_code=$?
    record_result "$shot" FAILED deletion "$exit_code" "$shot_log"
    continue
  fi

  printf '\nRunning fresh reconstruction and publication\n' >>"$shot_log"
  if "$repair_command" spectroscopy "$shot" --fresh "${options[@]}" >>"$shot_log" 2>&1; then
    record_result "$shot" SUCCESS repair 0 "$shot_log"
  else
    exit_code=$?
    record_result "$shot" FAILED repair "$exit_code" "$shot_log"
  fi
done <"$shots_file"

print_summary() {
  local listed_shot
  printf '\nFinished: %s shots; %s succeeded; %s failed.\n' "$total_count" "$success_count" "$failure_count"
  printf 'Successful shots:'
  if [[ -s "$success_file" ]]; then
    while IFS= read -r listed_shot; do printf ' %s' "$listed_shot"; done <"$success_file"
  else printf ' (none)'; fi
  printf '\nFailed shots:'
  if [[ -s "$failure_file" ]]; then
    while IFS= read -r listed_shot; do printf ' %s' "$listed_shot"; done <"$failure_file"
  else printf ' (none)'; fi
  printf '\nResults table: %s\nPer-shot logs: %s/spectroscopy_<shot>.log\n' "$results_file" "$run_directory"
}
print_summary | tee "$run_directory/summary.txt"
if (( failure_count > 0 )); then exit 1; fi
