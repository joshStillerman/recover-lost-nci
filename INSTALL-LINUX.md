# Install and run nci-repair on Linux

The command prepares full repaired triplets, with normal filenames, in
`/cmod/trees/archives/repaired-shots/`. All users, trees and shots share it.
The original shot directory receives no files, locks or sidecars. Explicit
activation only prepends a path; it copies nothing and needs no SQL or LLM.
See [ACCESS-TRIAL.txt](ACCESS-TRIAL.txt) for the current update and trial commands.
For automatic Bash/Zsh commands without typing source, use the access-only
bundle and the global startup-hook steps in [SHELL-FUNCTIONS.txt](SHELL-FUNCTIONS.txt).

## Install

Use Python 3.10 or newer (3.11+ recommended), a C compiler, and your installed
Linux MDSplus libraries **and matching development headers**. The ABI probe
checks Linux MDSplus descriptor layouts; no Windows compiler or Windows ABI
check is involved. The Windows SQL Server is accessed over TDS/ODBC.

On Debian/Ubuntu, install the OS dependencies:

```sh
sudo apt-get update
sudo apt-get install python3-venv python3-dev build-essential unixodbc-dev tdsodbc
```

On another Linux distribution, install the equivalent Python venv/development,
C compiler, unixODBC development and FreeTDS ODBC packages through the site's
normal package management. Ubuntu documents its SQL Server driver in the
[tdsodbc package](https://packages.ubuntu.com/noble/tdsodbc).

Copy the supplied tarball to the server, extract it, and run the user installer:

```sh
tar -xzf nci-repair-linux.tar.gz
cd nci-repair-linux
sh install.sh
export PATH="$HOME/.local/lib/nci-repair:$PATH"
```

The installer creates a venv and installs `pyodbc`. It does not change an archive
or database, install a model, or modify shell startup files. Existing installations can run `sh install.sh --update`; this verifies hashes
and controlled tests, backs up application files, and preserves configuration,
credentials, rules and the venv. Install the shared access-only entrypoint using
`sh install-shared-access.sh /usr/local/cmod`. It places the executable script
in bin and its code-only helpers in lib/nci-repair-access. To choose another
Python or install location:

```sh
NCI_REPAIR_PYTHON=python3.11 sh install.sh /path/to/private/nci-repair
```

Configure the archive fallback and MDSplus library paths:

```sh
mkdir -p "$HOME/.config/nci-repair"
chmod 700 "$HOME/.config/nci-repair"
cp config.example.json "$HOME/.config/nci-repair/config.json"
chmod 600 "$HOME/.config/nci-repair/config.json"
```

Edit `source` and `lib` in that file. Existing `spectroscopy_path` or
`default_tree_path` is honored; it takes precedence over the fallback `source`.
TreeFileName handles search lists and shot-dependent path masks. You can pass
`--tree-path` or `--lib` explicitly. Initialize the site's usual MDSplus shell
environment. If needed, set its installation directory and loader path, e.g.:

```sh
export MDSPLUS_DIR=/usr/local/mdsplus
export LD_LIBRARY_PATH="$MDSPLUS_DIR/lib:${LD_LIBRARY_PATH-}"
```

The supplied SQL configuration is `red.psfc.mit.edu:1433`, database `logbook`,
login `jas`. The existing read-only plaintext `~/.logbookpw` is preferred automatically;
it is never modified, printed or bundled. A trailing newline is ignored. Legacy
JSON credential files and the interactive prompt are fallbacks; the optional
legacy JSON configuration command is:

```sh
"$HOME/.local/lib/nci-repair/venv/bin/python" \
  "$HOME/.local/lib/nci-repair/app/configure_credentials.py"
```

Alternatively remove `credentials_file` from the configuration to be prompted
each run, or supply `NCI_LOGBOOK_PASSWORD` through your existing secret mechanism.
Never put the password on the command line. `driver` can be a registered
FreeTDS driver name or shared-library path if automatic detection fails.

## Start with dry-run

Use the full shot number: spectroscopy shot 005 in this run is **1000616005**.

```sh
nci-repair spectroscopy 1000616005 --dry-run
```

This reads tree/datafiles, adjacent intact donors and logbook evidence, then
writes a reconstructed triplet and `logbook-entry.txt` under an owner-only
`/tmp/nci-repair-work-.../candidate/shots/1000616005/r0001/` directory. That path
is printed. It performs native read-only MDSplus retrieval/decompression checks.

Dry-run performs **no SQL writes or voids**, changes no archive file, activates no path,
launches no user program, and downloads/installs nothing. Its new files are
under `/tmp`; there is no durable history write. SQL connections use SELECT
queries with read-only access requested. An existing offline snapshot can be
used with `--snapshot FILE` to avoid the database connection too.

Inspect `logbook-entry.txt`, `inline-review.csv`, `progression-review.json`,
`logbook-context.json`, `manifest.json`, and `native-validation.json`. There
must be no native failures. Readability does not prove scientific correctness.
If a characteristics file already exists on the server, the command refuses;
do not remove or hide an intact file merely to make this command run.

## Publish the repaired triplet and replace the repair report

After dry-run review, run normal `nci-repair` with your existing config/model
flags. It creates a validated full triplet under
`/cmod/trees/archives/repaired-shots/`, with a per-shot manifest and caveats.
Tree/datafile copies are byte-identical to the source; the reconstructed NCI
has its normal filename only in this separate directory. Source files are
read-only and no sidecars are written beside them. Conflicting prepared files
are never overwritten. Normal publication ensures DATA_REPAIR in TOPICS, sets
VOIDED on prior repair entries for the shot and inserts the new DATA_REPAIR
entry in one transaction. Existing text is retained. Generated repair headings
identify prior entries under other topics; unrelated notes and identifiable
other trees are preserved. A failed insert rolls back the voids. SQL and
filesystem retries preserve the submission GUID; a completed retry reuses its
receipt without another insert or void.

An old committed `.characteristics.repair` candidate can be imported read-only:
the validated bytes are reused without another LLM run. The saved DBKEY/GUID
identifies the previous entry regardless of topic; it is voided and a new entry
posts current access instructions. This import requires SQL access. Old source
sidecars are left untouched. Failed native
validation, intact original shots or missing source tree/datafile are refused.

Activate using the shared, executable, shot-independent entrypoint:

```sh
source /usr/local/cmod/bin/activate-repaired-shots.sh spectroscopy
source /usr/local/cmod/bin/activate-repaired-shots.sh --deactivate spectroscopy
```

No tree selects default_tree_path. Distributed host:: paths are detected, or
use --server mfedata01.psfc.mit.edu:8000 explicitly. Thin mode emits TDI for the
application's existing connection, using getenv/setenv and verifying connection
isolation. See ACCESS-TRIAL.txt for exact commands and the isolated endpoint
fallback. A shell cannot transparently change another application's connection.

Activation copies no files and creates no per-user shot directory. Deactivation
restores exact unset/empty/set state, stops safely on changed paths, and deletes
nothing. Direct execution without --thin prints a source instruction and stops.
Persistent prepared files survive /tmp cleanup; scanner work, model weights
and SQLite stay under /tmp. Source audit JSON/text remain in the history root.

## Optional local LLM; keep its models off NFS

The scanner, numerical interpolation and explicit DAQ-error interpretation need
no LLM. A local LLM can extract explicit settings from prose, but it needs
site-confirmed mappings of node paths, instrument/quantity names, storage units
and physical ranges. It must not guess that a commanded frequency is a measured
readback, or that "next shot" describes the current shot.

For this server's available RAM, Qwen3 32B is a reasonable model to evaluate.
Its Ollama quantized download is about 20 GB; allow additional `/tmp` disk space
for model downloads and copies of the shot data. CPU throughput still needs
testing. A GPU is optional. Public local models require no sign-in or API key.
See [Qwen3 32B](https://ollama.com/library/qwen3:32b) and
[Ollama Linux installation](https://docs.ollama.com/linux).

Install Ollama separately through your site's normal process, then run the
supplied per-user launcher (there must be no other server on port 11434):

```sh
df -h /tmp
sh "$HOME/.local/lib/nci-repair/serve-local-llm.sh"
```

It sets `OLLAMA_MODELS=/tmp/nci-repair-models-UID`, `OLLAMA_NO_CLOUD=1`, and a
loopback-only listener. The model directory is owned by you, mode 700.
In another shell, explicitly download the model once:

```sh
ollama pull qwen3:32b
```

Models are written by the **server**, so setting OLLAMA_MODELS only on the pull
client is insufficient. If using an existing systemd Ollama service instead,
set these variables on that service and give its service user an owned local
`/tmp` model directory. Do not start a second server on the same port. If `/tmp`
is cleared, download the model again explicitly; nci-repair never pulls models.

Copy `node-rules.example.json`, replace its placeholder with real verified node
mappings, then run an extraction dry-run:

```sh
nci-repair spectroscopy 1000616005 --dry-run \
  --model qwen3:32b --node-rules /path/to/verified-node-rules.json
```

A spectroscopy profile is now supplied as `node-rules.spectroscopy.json`.
It covers 40 verified scalar fields (CHROMEX settings/timing, identified L8501
and MIT_CLOCK frequencies, and HIREX/HIREXJR spectrum counts). L8501 values are
stored in kHz, while MIT_CLOCK uses Hz. Twenty-three custom HIREX fields are
review-only: their units map is deliberately empty, so the existing client
cannot apply any numerical override there. These include HIREX_RDADC wavelength,
position, voltage, pressure and gas-flow readbacks and unverified duration
fields. Their physical units must be established from site code before allowing
automatic replacements. Supporting sources, hashes and limitations are in
`node-rules.spectroscopy.evidence.json`. Bounds labelled broad are screening
choices, not manufacturer specifications. The current client does not enforce
the L8501 discrete frequency table; the table is retained in the evidence.

With a new installation, run:

```sh
nci-repair spectroscopy 1000616005 --dry-run --model qwen3:32b \
  --node-rules "$HOME/.local/lib/nci-repair/node-rules.spectroscopy.json"
```

For an existing installation, copying only this JSON file and passing its path
with `--node-rules` is sufficient; no Python code update is required.

The subsequent compact-prompt client update is supplied separately as
`nci-repair-prompt-update.tar.gz`. Extract it on mfedata01 and run
`sh /tmp/nci-repair-prompt-update/apply_prompt_update.sh`. It checks package
hashes, runs controlled local tests and backs up the previous files before
updating the prompt client and inspector. It preserves your existing node rules,
configuration and all repair results. Reuse `/tmp/nci-repair-a100.json` and the
same dry-run/model/node-rules flags; the A100 service and SSH tunnel are unchanged.

The compact policy keeps every target-shot note intact, retains selected
donor/context notes, trims unrelated DAQ action blocks and later-shot sections
of long summaries, and excludes unrelated run-wide topics. The model receives
only mappings that can permit numeric replacements. Full source notes remain
in `logbook-context.json`; exact supplied excerpts, DBKEY/GUID, source offsets,
dates, omission reasons and input-size counters are in `logbook-model-review.json`.
The schema appears only in the API format. Large inputs use multiple bounded
requests; source excerpts overlap at splits, and contradictions are checked
jointly across requests. Quotes outside the particular request's supplied
excerpts cannot qualify. Complete-source shot/plan/unit/range checks still apply.

On the supplied 005 example, evidence shrank from 78,365 to 34,293 characters,
with 28 of 33 source entries retained and all four target-shot notes complete.
Twenty-three review-only rules are omitted from the model request. Token count,
GPU runtime and extraction results still need measuring on the actual A100 run.
Use the installed inspector afterward:

```sh
"$HOME/.local/lib/nci-repair/venv/bin/python" \
  "$HOME/.local/lib/nci-repair/app/inspect_prompt.py" \
  --latest --tree spectroscopy --shot 1000616005
```

The example mapping is a schema example, not a spectroscopy calibration. There
are no invented wavelength units in the supplied mapping. A valid claim must
cite an exact unvoided entry quote, explicitly belong to the target shot, name
the configured instrument/quantity, and contain the numeric value next to its
units. Conversion/range checks and datatype encoding run in Python. Conflicting
claims and plans are withheld. No settings are automatically carried to later
shots. Review `logbook-model-review.json` before enabling the model in config
with `model` and `node_rules`. `--no-llm` disables a configured model.

Evidence priority is surviving target data, qualified explicit logbook
observations, local interpolation, then the closest donor (before on a tie).
Target-data/logbook conflicts are flagged. Every inferred replacement retains
its provenance and uncertainty. Model confidence is not an acceptance rule.
The LLM has no tools, database credentials, or archive-write interface.

## Validation status

The development native test rebuilt spectroscopy 1000616005 in an isolated
missing-NCI copy: 3,837 populated records read successfully, 1,077 arrays were
checked and 445 compressed arrays expanded. Three HIREX wavelength values were
interpolated using 003/004/006; the discontinuity at 007 and observations from
008 remain documented. The logbook's HIREX_5 initialization failure is cited.
All original source files were unchanged.

Native validation was run on macOS, not on your Linux host. SQL reads and schema
were checked against the actual server; void-and-replace behavior and LLM extraction
guards were tested locally with controlled inputs. No real logbook INSERT, UPDATE or
local-model benchmark was performed during development. Run dry-run on Linux
first, then inspect the new entry and its voided predecessor after your normal trial.

Run the bundled checks without modifying the archive or remote logbook:

```sh
cd "$HOME/.local/lib/nci-repair/app"
../venv/bin/python -m unittest -v \
  test_nci_recover test_batch_recovery test_tree_filename_lookup \
  test_progression test_nci_repair test_logbook_model test_spectroscopy_rules
```
