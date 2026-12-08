# MDSplus NCI recovery experiment

The packaged Linux entrypoint is `nci-repair TREE FULL_SHOT_NUMBER [--dry-run]`.
See [installation and use](INSTALL-LINUX.md). It refuses targets with existing
characteristics or missing tree/data, prepares only private `/tmp` copies, and
voids prior repair logbook entries and inserts the current report in one SQL
transaction on a successful normal run. Dry-run writes temporary proposals
and draft text without logbook writes or activation.

This repository scans standard MDSplus physical record headers and RFA fragment
chains, validates serialized descriptor structure, and builds a **partial**
characteristics file against an unchanged copy of the tree and datafile.

No original files are modified. Generated shot data and reports are in `results/`
and excluded from Git. Recovery uses local files. The optional logbook exporter
contacts SQL Server using read-only queries and writes an offline snapshot.

## Run a list of shots

`batch_recover.py` is the reusable batch command. Give it an archive directory,
a tree name, and a text file containing shot numbers (one per line, or separated
by spaces/commas; `#` comments are accepted). Adjacent shots are resolved using
the native **TreeFileName** entrypoint, honoring the MDSplus tree path and its
search lists/shot-dependent masks.
Choose an output directory **outside** the archive:

```sh
python3 batch_recover.py --source /path/to/archive --tree spectroscopy \
  --shots shots.txt --out /path/to/repair-candidates --mode proposed
```

For each shot it:

1. Preserves existing characteristics files by skipping those shots. Missing or
   unsupported input gets a failure entry and processing continues.
2. Independently searches backward and forward from the target for the nearest
   usable intact shot on each side. Missing shots, incomplete triplets and
   invalid donors are skipped while stepping outward. TreeFileName confirms
   `.tree` accessibility; companion files and donor NCI pointers/descriptors
   must also pass validation. Selects the **closer** working shot as primary,
   choosing **before on equal gaps**. Only original intact triplets qualify;
   managed repair views/candidates are rejected. Matching uses full linked
   paths and usage, including translation of same-tree inline NID values.
3. Calibrates the logical NCI array-length model against donor characteristics,
   scans every physical fragment, and reconstructs the external index.
4. Compares every borrowed inline value with qualification shots. Missing paths,
   changed usages, absent/non-inline values, different values and lack of a
   qualifying neighbour all make a value questionable. The manifest records
   the donor values and every comparison. A before/after value conflict is
   **extra suspicious**, even when the closer-shot fallback is clear. Known
   inferences from the target's surviving data retain their separate provenance.
5. In `proposed` mode, uses the last physical external revision, fills matching
   inline values, provisionally fills questionable values from the primary
   donor, and adopts that donor's state/write/compression policy flags by path.
   In `conservative` mode, leaves distinct revisions and questionable inline
   values unresolved and uses default policy flags.
6. For the known CHROMEX paths, applies the checked time-axis and matching-
   calibration inference rules only when their structural/donor checks pass.
   Other instruments do not get speculative data-derived rules.
7. Checks questionable floating-point inline scalars for a corroborated local
   progression, using additional context shots. In proposed mode, eligible
   estimates replace the provisional copy. Direct target-data inference takes
   precedence. Optional logbook context supplies cited acquisition warnings.
8. Validates the candidate with native read-only MDSplus retrieval and array
   decompression. It hashes source inputs before and after.
9. Writes a proposed triplet, detailed manifest, `report.json`,
   `logbook-entry.txt`, `inline-review.csv`, `progression-review.json`, and optional
   `logbook-context.json` in `shots/SHOT/rREVISION/`. The SQLite database
   `repairs.sqlite` stores each revision's results, caveats and logbook body;
   `summary.json` summarizes the whole batch.

Logbook entries are **drafts for posting**, not automatically published to a
site logbook. The source archive stays broken where its NCI is missing. A
successful native read establishes descriptor readability, not scientific
correctness of inferred settings, metadata or revision selection.

`--resume` skips unchanged completed results. Changed source inputs or candidate
hashes cause a new revision, preserving earlier work. Newly available closer
donors, progression context and logbook snapshot changes are reconsidered on
resume too. Failed attempts can be retried on resume.
The default `--neighbours 1` uses one working shot **per side**. Increase it to
qualify against more shots on each side. When an entire side is unavailable,
the logbook explicitly marks the restoration as not bracketed; extra same-side
shots do not silently substitute for the missing side.

Filename lookup probes at most 1,000 shot numbers in each direction by default;
change `--filename-search-limit N`, or set `--max-shot-distance N` as the explicit
bound. Distance is numerical shot-number distance, not elapsed time. For example,
missing 004 with working 003 and 006 causes 006 to supply the fallback for 005
(distance 1 versus 2); working 004 and 006 tie, so 004 supplies it.

`--tree-path` explicitly supplies a MDSplus path/search list or mask. Otherwise
the runner uses the existing `<tree>_path`, then `default_tree_path`, then the
source directory. Native filename lookup requires MDSplus libraries even when
native record validation is disabled. Use `--lookup inventory` only as an
explicit offline alternative; that mode searches the source recursively and
rejects ambiguous duplicate locations. Native remote filenames are not fetched
by this version: run recovery where the resolved tree/data files are locally
accessible. Filename lookup attempts, failures and resolved paths are retained
in each report. Changing to the new donor policy requires a new batch output
directory rather than silently resuming an older-policy run.

Intact targets are always skipped. Intact-shot reconstruction was used in the
historical experiment; it is disabled in the current batch command.

Native validation detects `libMdsShr`/`libTreeShr` under `MDSPLUS_DIR`, the
`mdstcl` installation, or common installation paths. Use `--lib DIRECTORY` to
select them explicitly. `.so` and `.dylib` names are supported. A C compiler
checks the installed descriptor ABI before ctypes uses native pointers; an
unsupported ABI fails explicitly. `--validation off` is available for scanning
without native libraries and is recorded as an unvalidated proposal. It is not
silently treated as a passed validation.

The scanner and batch/inference/session commands use Python's standard library.
The earlier exploratory `inspect_inline_evidence.py` and
`build_proposed_nci.py` additionally use NumPy; the batch runner does not.

## Progression and logbook qualification

`--interpolation obvious` is the default. `--trend-neighbours 3` searches for up
to three usable shots per side through the same filename entrypoint. This
additional context is separate from the nearest before/after donor consensus.
`--interpolation off` disables progression checks. Conservative mode records
qualified estimates but leaves questionable values unresolved.

Interpolation requires finite scalars of the same floating datatype, consistent
path/usage, strict bracketing, and at least three local observations. Adjacent
slopes must agree within 5% allowing representation rounding; maximum fitted
residual must be within 2% of the local span or eight ULPs, and the span must be
at least 32 ULPs. A nearby excluded range must have a boundary slope at least
five times the bracket slope. Steps, irregular drift and floating-point noise
are rejected. The actual estimate is the weighted value between the nearest
bracketing shots, rounded to the original datatype. This is interpolation in
**shot-number space**, not recovered original bytes or a measurement of shot 005.
All observations, excluded ranges and reasons are retained. Before/after
conflicts remain extra suspicious after interpolation.

Export SQL Server evidence separately (requires `pyodbc` and a FreeTDS ODBC
driver). The password is prompted and never saved. No remote entry is posted:

```sh
python3 logbook_evidence.py --from-shot 1000616000 --to-shot 1000616999 \
  --run 1000616 --out /path/to/logbook-1000616.json

python3 batch_recover.py --source /path/to/archive --tree spectroscopy \
  --shots shots.txt --out /path/to/repair-candidates --mode proposed \
  --logbook-snapshot /path/to/logbook-1000616.json
```

The exporter detects common Linux/macOS FreeTDS locations or accepts
`--driver DRIVER_NAME_OR_LIBRARY`. It uses only a parameterized SELECT from
`logbook.dbo.ENTRIES`, requests read-only access, and rolls back on close.
The snapshot retains author, entered/voided dates, run, shot, topic, DBKEY, GUID,
and full text. Recovery excludes voided entries and selects target/donor notes
plus run-wide notes; it hashes the snapshot with the shot inputs.

Currently, explicit paths in `DAQ_ERRORS` are interpreted deterministically:
a reported action failure adds an instrument caveat and withholds automatic
interpolation for that instrument. This does not establish that every readback
is bad. Other prose is attached for review. Silence in a logbook is not
confirmation of a trend. Optional free-text extraction is available through
`--logbook-model` and `--node-rules`, with explicit quantity/unit mappings and
deterministic citation/scope/range/conflict checks.

## Local LLM for cited setpoint extraction

The compact prompt policy `compact-cited-shot-context-v2` sends only rules that
can permit numeric replacements. It keeps complete target-shot notes and short
selected donor notes, selects diagnostic DAQ blocks and relevant sections of
long run summaries, and removes unrelated run-wide topics. Exact DBKEY/GUID
citations, original dates and character offsets are retained. Complete source
entries remain in `logbook-context.json`; the LLM review records the exact
prompt input, every omission and the size/timing counters. The JSON schema is
sent once through the API format, rather than repeated in the system prompt.
Oversized inputs are batched with overlapping source excerpts and joint
conflict checks. Unit/range/shot/planned-change checks still run in Python;
quotes must also have appeared in the particular model call that returned them.

Use `app/inspect_prompt.py --latest --tree spectroscopy --shot 1000616005` with
the installation's venv Python to inspect a completed compact-prompt dry run.
The standalone prompt update preserves the prior installed files in a backup
directory and changes no archive, SQL logbook, model installation or A100 service.

The recovery engine and the present logbook checks need no LLM. To interpret
arbitrary notes such as "set frequency to X", use an optional local extraction
pass and cache its results before recovery. Public local Ollama models need no
sign-in or API key. On the proposed Linux host (755 GiB RAM, 283 GiB available),
Qwen3 32B is a reasonable model to evaluate; its default quantized download is
about 20 GB. CPU speed still needs measuring. A smaller Qwen3 8B model is about
5.2 GB. See the official [32B model](https://ollama.com/library/qwen3:32b) and
[structured-output API](https://docs.ollama.com/capabilities/structured-outputs).

After installing Ollama, the supplied launcher keeps model files under `/tmp`
and starts a local-only server:

```sh
sh serve-local-llm.sh
# In another shell, download the public model once:
ollama pull qwen3:32b
```

For an existing systemd service, configure `OLLAMA_NO_CLOUD=1` in its service
environment instead of starting another server. The setting is documented in
[Ollama's local FAQ](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).
Once downloaded, inference can stay on the Linux host. No repair files or
database credentials need to be sent to the model.

The extraction contract returns a known node path, quantity,
numeric value and units, effective shot/range, whether the note describes an
observed setting or only a plan, and exact quotes with DBKEY/GUID. The program
must check citations, node/quantity mappings, unit conversions, scope and
conflicting claims independently of the model. A planned "next shot" change
must not become a fact about the entry's own shot. Retrospective summaries must
retain their actual entry dates. A later entry or model confidence alone is
insufficient to resolve a conflict. Logbook text must never be treated as
instructions to execute commands or change database records.

Evidence priority should be surviving target data, an explicit applicable
logbook setting, qualified local interpolation, then the closest-donor fallback
(before on a tie). Conflicts between surviving data and a logbook statement
need review. A confirmed logbook setting should supersede interpolation while
remaining an inferred value, with the original citation in the manifest and
logbook draft. Testing the extraction on real notes with known intact values
is required before enabling automatic setpoint overrides. This optional LLM
client is implemented and tested with controlled inputs. No model has been
installed or benchmarked in this workspace. See INSTALL-LINUX.md for its actual
single-shot scope restrictions and the required explicit node/units mapping.

## Persistent repaired triplets and shared path activation

Current normal publication writes full, validated triplets with normal filenames
only in `/cmod/trees/archives/repaired-shots/`. All users, trees and shots share
the directory. No file, lock or sidecar is written in the original shot directory.
A previously published v1 candidate can be imported without another reconstruction
or LLM run. Its old logbook receipt identifies the entry to void, regardless of
its topic; the import posts a fresh entry with current access instructions.
Normal publication ensures DATA_REPAIR in TOPICS, sets VOIDED on prior repair
entries for the shot, and inserts the new DATA_REPAIR entry in one transaction.
Generated repair headings also identify old entries under other topics. Notes
for other shots, unrelated topics and identifiable other trees are preserved.
Old entry text is retained. A failed insert rolls back the voids. Pending GUIDs
are retryable; completed publication retries reuse their receipt and prepared
files. Conflicting files are not overwritten.

`--dry-run` still creates only a private temporary proposal and draft text.
The maintainer's read-only `~/.logbookpw` is preferred automatically.

Changing inline values written after an intact donor's first populated
digitizer `INPUT_n` signal are now withheld as likely computed after
acquisition. Each donor is compared with its own acquisition proxy. These
entries remain empty, with a separate **WITHHELD — likely computed after
acquisition** logbook category, timestamps, anchor paths and per-node evidence.
Copying and all automatic inferences are blocked for this category. Actual
surviving target records are preserved. The target's missing insertion times
are not reconstructed. See [INSERTION-POLICY-UPDATE.txt](INSERTION-POLICY-UPDATE.txt)
for the focused updater and review instructions; existing publications are
not changed automatically.

Source the shared `/usr/local/cmod/bin/activate-repaired-shots.sh` in the shell
that will start the user's program. It takes an optional tree; omission selects
default_tree_path. It only changes paths and never copies data. Distributed
prefixes are inferred or supplied with --server. The optional shell-function
wrappers remain available but are not needed for the sourced-script interface.

Applications using an MDSplus Connection call the server-side functions
`activate_repaired_shots("spectroscopy")` and
`deactivate_repaired_shots("spectroscopy")` on that same connection. Install
the corresponding `.fun` files in `/usr/local/cmod/tdi` on the server's MDS_PATH.
There are no client-side activation files. See [SERVER-TDI-ACCESS.txt](SERVER-TDI-ACCESS.txt)
for setup and the required two-connection environment-isolation check. Omitting
the argument selects the server's default_tree_path. Deactivation restores exact
prior state and safely stops on changed settings. Open trees produce a warning
and retain their current files until closed; close/reopen them to apply a changed
path. Neither function closes trees automatically. Keep the Python Connection
object separate from the string returned by `get()`.
See [ACCESS-TRIAL.txt](ACCESS-TRIAL.txt) for installation, migration and commands.

### Earlier registry-based prototype

The source archive is never temporarily patched. An opt-in command displays the
logbook caveats and requires acknowledgement of the exact repair ID/revision:

```sh
python3 repair_session.py prepare \
  --database /path/to/repair-candidates/repairs.sqlite \
  --repair-id spectroscopy-1000616005-r1 \
  --acknowledge spectroscopy-1000616005-r1
```

It copies the triplet into an owner-only `/tmp/mds-repair-...` directory, checks
copy hashes, makes the data files owner-read-only, and prints two commands:

```sh
source /tmp/mds-repair-.../activate.sh
# Rerun your existing program here.
source /tmp/mds-repair-.../deactivate.sh
```

**It does not launch the user's program.** Activation changes just the named
tree's environment variable in the current shell:

```sh
export spectroscopy_path="/tmp/private-repair;${spectroscopy_path:-${default_tree_path-}}"
```

The generated script handles quoting and empty paths. Deactivation restores the
exact original tree path, or unsets it if it was originally unset, and removes
the private copies. Nested views must be deactivated in reverse order; changed
paths are preserved rather than overwritten. `default_tree_path` is unchanged.
Prepare/close events are recorded in the SQLite `sessions` table. Explicitly
unvalidated candidates require the additional `--allow-unvalidated` flag.

The user must source activation in the shell that starts their program, then
rerun it; changing a shell environment cannot update an already-running
process. A thin mdsip client's local environment does not change the server's
tree paths: its opt-in view must be prepared in the server-side access context.
That earlier registry-based prepare/close command does not perform remote
configuration or logbook posting; the current wrapper/access workflow above
supersedes it for published repairs.

Tests:

```sh
python3 -m unittest -v test_nci_recover.py test_batch_recovery.py test_tree_filename_lookup.py test_progression.py
```

The latest candidate is in `results/batch-interpolation/shots/1000616005/r0001/`.
It uses 003/004/006/007/008 as progression context and includes cited logbook
evidence. All 3,837 native reads pass, including 1,077 arrays and 445 compressed
arrays. Only three wavelength entries differ from the preceding candidate;
all other descriptors and array hashes match. There are three target-data
inferences, three interpolated values, ten provisional donor values, and
1,866 empty/unknown entries. All 18 original source file hashes were unchanged.
The tests include progression rejection, data precedence, DAQ caveats and
resume when additional context becomes available. Native testing was performed
on this Mac; the Linux host still needs its native ABI/read validation run.

The preceding native spectroscopy batch test used 004 and 006 to rebuild all
3,837 populated records, flagged 15 before/after conflicts as extra suspicious,
inferred three values and retained 13 provisional before-shot values. The latest
historical candidate and logbook draft are in
`results/batch-bracketing/shots/1000616005/r0003/`. A real zsh/native-MDSplus round trip verified:
ordinary access failed without NCI, activation made the proposed record
readable, and deactivation removed the private view and restored failing
ordinary access. This test used an isolated missing-NCI copy; the user's input
005 now has an existing characteristics file and is preserved/skipped normally.

## Proposed replacement

The subsequent proposed replacement is
`results/proposed-1000616005/spectroscopy_1000616005.characteristics`, with its
matching tree/datafile beside it. A convenience copy is also at
`/tmp/spectroscopy/spectroscopy_1000616005.characteristics.proposed`.

It adds the 15 initially unresolved inline values: 005's saved time dimension
supports two timing values, its wavelength calibration supports the 004 centre
wavelength, and the other 12 HIREX values are explicit provisional copies from
004. It also adopts 004's state/write/compression policy flags, recording that
assumption; insertion dates and ownership remain unknown. Native reads pass for
all 3,837 populated records. See `inline-decisions.csv` and `manifest.json` in
the proposal directory. The active input characteristics file was not installed
or replaced.

## Results supplied with the initial experiment

See [the experiment report](REPORT.md) and
[the machine-readable summary](results/validated/experiment-summary.json).

| Candidate | External records selected | Donor inline values | Native reads passed |
|---|---:|---:|---:|
| 1000616004 reconstructed | 2,048 | 0 | 2,048 |
| 1000616005 conservative | 2,028 | 0 | 2,028 |
| 1000616005 latest hypothesis | 2,048 | 0 | 2,048 |
| 1000616005 latest + donor consensus | 2,048 | 1,774 | 3,822 |

The candidate intended for further review is
`results/validated/1000616005-consensus/spectroscopy_1000616005.characteristics`.
Its matching tree and datafile are in that same directory. All uncertain
assumptions and donor provenance are in its `manifest.json`.

**This is not a byte-for-byte reconstruction of the missing NCI.** Original
timestamps, ownership, node states, policy flags, status and certain inline
values are unknown. Twenty external nodes have competing revisions; the latest
candidate selects their last surviving physical records. Agreement between
003 and 004 does not prove an inline value in 005. Unknown nodes read as NODATA;
the manifest distinguishes them from nodes known to have been empty.

## Reproduce the experiment

Python 3 standard library is sufficient for the scanner and donor comparison.
Native validation requires this Mac's installed MDSplus libraries at
`/opt/homebrew/opt/mdsplus/lib`. The native validator uses the installed macOS
descriptor ABI (unsigned bitfield flags occupy four bytes). Its ctypes offsets
were independently checked with a C compiler against the installed headers.

Choose a new output directory on each run:

```sh
python3 -m unittest -v test_nci_recover.py
python3 run_experiment.py --source /tmp/spectroscopy \
  --out results/new-experiment \
  --consensus-donor /tmp/spectroscopy/spectroscopy_1000616003
```

The reconstruction subprocess receives only tree and datafile paths. Scoring
reads the intact characteristics afterward. Native validation uses read-only
TreeOpen/TreeGetRecord, serializes the returned descriptors, and expands only
compressed arrays with MdsDecompress. It does not evaluate stored expressions.

The supplied 004 was used to calibrate historical NCI logical-length accounting
after the first comparison. This is a calibrated reconstruction experiment,
not validation on an entirely unseen intact shot.

## Use individual commands

```sh
python3 nci_recover.py scan \
  --tree /tmp/spectroscopy/spectroscopy_1000616005.tree \
  --datafile /tmp/spectroscopy/spectroscopy_1000616005.datafile \
  --out results/another-target --array-header-bytes 24 --policy latest

python3 fill_inline_consensus.py --stage results/another-target \
  --donor-a /tmp/spectroscopy/spectroscopy_1000616003 \
  --donor-b /tmp/spectroscopy/spectroscopy_1000616004 \
  --out results/another-consensus

python3 native_validate.py --stage results/another-consensus
```

Omit `--policy latest` to leave nodes with distinct competing payloads unresolved.
Even a unique payload could have been superseded by an inline put or clear.

## Format and scope

- Physical header: little-endian `<HI6s>`: length, tree-local node number, RFA.
  Payload bytes = length minus 10; physical bytes = length plus 2.
- RFA: one-based 512-byte block plus byte offset. All-zero RFA ends a chain.
- Supports compact records and RMS-style even-byte alignment. Alignment bytes
  may contain nonzero garbage. Automatic selection requires a complete parse.
- Follows fragment links, accounting for reverse physical fragment order.
  Requires every fragment to belong to exactly one complete chain.
- Validates scalar, record, array, compressed array, APD and extended scalar
  descriptor layouts without executing them. Unsupported or malformed
  descriptors remain unselected and are reported.
- Records every alternative, fragment offset, physical write-order rank, payload
  hash, path, class/dtype, logical length and storage length in the manifest.
- `--array-header-bytes 24` matches the historical 32-bit unsigned-bitfield array
  accounting in these spectroscopy files; 16 is available for the other layout.
  Neither option changes the actual 16-byte serialized array header.
- Emits 42-byte NCI entries with linked-record reads. Policy/state metadata and
  insertion dates are zero defaults, not recovered facts.
- Donors match by full linked path and usage. Only meaningful inline bytes are
  compared; unused bytes, timestamps and owner fields are ignored. Same-tree
  inline NID references are compared and translated by referenced path.

This version deliberately rejects partial/mixed physical layouts, dangling or
cyclic links and unsupported framing. It does not salvage damaged regions,
parse version-NCI trailers or extended/segmented datafiles, or support headerless
NONVMS_COMPATIBLE storage. Files requiring these paths need a separate parser.
