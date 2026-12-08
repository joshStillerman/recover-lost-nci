# Spectroscopy recovery results

## Current bracketing policy and shot 006

The current proposal is
`results/batch-bracketing/shots/1000616005/r0003/spectroscopy_1000616005.characteristics`.
Its logbook draft, `inline-review.csv`, manifest and native validation report
are in the same directory; the batch SQLite registry is in
`results/batch-bracketing/repairs.sqlite`.

Adjacent discovery now calls the native **TreeFileName** entrypoint, honoring
MDSplus's tree path/search list and filename masks. It searches outward
independently before and after the target, skipping missing/incomplete triplets
and donors whose NCI/descriptor validation fails. The closer working donor
supplies fallback values; equal gaps choose before. Conflicting before/after
values are explicitly marked **extra suspicious**, including when the nearer
donor is after the target. Known target-data inferences retain separate
provenance instead of being treated as copied donor values.

For 005, the nearest usable donors are **004 and 006**, with 004 selected on the
equal-distance tie. The new comparison identifies **15 extra-suspicious inline
conflicts**: two CHROMEX timing values and thirteen HIREX values. The timing
values are inferred from 005's saved axis; the thirteen HIREX values use 004
provisionally. The wavelength-centre setting agrees across 004 and 006 and is
also supported by 005's saved calibration. Final populations are:

- 2,048 recovered external records, including 20 latest-revision hypotheses.
- 1,773 values retained with bracketing-donor consensus.
- Three separately identified target-data inferences.
- Thirteen provisional before-shot values with before/after conflicts.
- All **3,837 populated records** pass native MDSplus retrieval; 1,077 arrays
  and 445 decompressions pass. The resulting NCI bytes equal the earlier
  proposed file, while the per-node caveat classification is now different.

The test used an isolated copy with 005's NCI omitted so the input
`/tmp/spectroscopy/spectroscopy_1000616005.characteristics` was preserved.
All supplied original input hashes were verified unchanged afterward. The
archive remains untouched; use still requires the private opt-in repair view.

Twenty-four automated tests pass, including outward search across missing and
invalid shots, before/after priority, before-on-tie conflicts, closer-after
conflicts, and resume when a nearer donor becomes available. A native filename
test using `~a` directories verified that missing 006 companions lead to 007,
and invalid 004 leads to closer 006 instead of farther 003. Its audit is in
`results/filename-lookup-verification.json`. The sections below preserve the
earlier experiments and their then-current donor assumptions.

## Subsequent proposed replacement

The proposed file is at
`results/proposed-1000616005/spectroscopy_1000616005.characteristics`.
A `.characteristics.proposed` copy is beside the source files in
`/tmp/spectroscopy`. Neither replaces an active file.

Every one of the 2,048 independently recovered external records in 005 was
inspected structurally without evaluating stored expressions. Expanded numeric
array evidence and descriptor summaries are in `results/inline-evidence`.
The analysis keeps actual 005 external records separate from donor-filled
inline values to avoid treating donor assumptions as independent evidence.

- `CHROMEX.SETTINGS:LAMBDA_CTR`: propose **405 nm**. The full 19,872-value saved
  wavelength calibration in 005 equals 004's, covering 369.52246–439.73663 nm.
  Shot 003 instead covers 725.03363–794.15100 nm and had a 760 nm setting.
  This supports 405, but is not direct recovery of the original inline bytes.
- `CHROMEX.CAMAC:TIME_START`: propose **-0.11819694936275482 s**, the first sample
  of the saved 35-element time dimension in 005's ANAL_SPECTRA. The same first-
  sample rule exactly reproduces the original TIME_START in intact 003 and 004.
- `CHROMEX.CAMAC:DELTA_TIME`: propose **0.05620002746582031 s**. This float32
  value agrees with the first time increment and rounded least-squares slope.
  It is also the best of nearby float32 intervals for reproducing the saved
  axis. The maximum residual is 2.98e-8 s; the original inline bit pattern
  is not guaranteed. Comparable rounding discrepancies occur in intact shots.
- The twelve differing HIREX values have no identified independent sensor
  readbacks in the supplied recovered records. The saved acquisition command
  calls `HIREX_RDADC`; its source and separate raw readbacks were not supplied.
  Photon spectra/counts alone do not establish those encoder/voltage/pressure
  readings. The proposal uses the nearest shot, 004, explicitly provisionally.

The complete fifteen-row comparison, both donor values and the proposed values,
is in `results/proposed-1000616005/inline-decisions.csv` and `.json`.
The CHROMEX time dimension's stored unit label is misleading (`bin`); dimension
shape, numeric values, intact-shot comparisons and the saved CHROMEX README were
used to identify it. This label issue exists in the intact donor records too.

The proposal retains the 20 latest-record revision choices and 1,774 inline
consensus values. It adopts 004's state/setup/write/compression-policy flags
because 004 and 005 trees are identical, preserving computed data-reference
flags and excluding cached/version/segmented/compressible bits. Original
insertion dates, ownership and status remain zero/unknown.

Native MDSplus reads pass for all **3,837 populated records**, including 1,077
arrays and 445 decompressions. All 3,822 records present in the earlier
consensus candidate have identical native descriptor/array contents. Source
input hashes are unchanged. Verification, proposal hash and assumptions are
stored with the proposal. The following sections describe the earlier, more
conservative experiment and retain its original uncertainty statements.

All eight source files currently supplied under `/tmp/spectroscopy` were read
only. The five files used in the initial experiment have identical hashes
before and after; donor tree and characteristics hashes were also verified
after filling. Final hashes are in `results/validated/experiment-summary.json`.

## Intact reference: shot 1000616004

The reconstruction command used only its `.tree` and `.datafile`. The original
characteristics was withheld from that subprocess and read afterward for scoring.

- 5,703 allocated tree nodes; 16,971,731 datafile bytes.
- Compact physical framing, 2,439 fragments and 2,048 complete logical records.
- One record per external node, monotonically increasing node order; no invalid
  descriptor graphs or leftover bytes.
- All 2,048 class, dtype, RFA, stored length and payload hashes matched the
  original characteristics on the first pass.
- The first logical-length model matched 1,259 records. The remaining 789 had
  discrepancies of eight bytes per logical array. After selecting the historical
  24-byte array-accounting convention, all 2,048 logical lengths matched too.
- The installed MDSplus library retrieved all 2,048 reconstructed records. The
  original and reconstructed trees produced identical normalized descriptor
  hashes and all 1,077 expanded array hashes; 472 compressed arrays were expanded
  in each. No stored expressions were evaluated.
- The original also has 1,789 inline values and 1,866 empty entries. The datafile
  scanner alone cannot recover those inline values or prove empty status.

Thus the experiment demonstrates exact reconstruction of the **external data
index and descriptor contents** for this sample, after length calibration. It
does not demonstrate original metadata recovery or independent validation on an
unseen intact shot. Original policy flags, owner, timestamp, status and filler
bytes were deliberately not copied into the reconstruction.

## Missing characteristics: shot 1000616005

Its tree file is byte-identical to 004's. All 20,407,218 datafile bytes parse as
RMS-style even-aligned physical records. Of the alignment bytes, 932 are nonzero,
so requiring zero padding would incorrectly reject this valid layout.

There are 2,574 fragments, 2,070 complete logical records and 2,048 represented
node numbers. All descriptor graphs validate, and the represented node set
equals 004's external node set. Twenty nodes have multiple distinct payloads:
18 have two candidates and two have three candidates.

- Conservative candidate: 2,028 uniquely represented payloads; 20 revision choices
  left unresolved. All 2,028 selected records are readable through MDSplus.
- Latest hypothesis: 2,048 records, selecting the last physical record for the
  20 competing nodes. All 2,048 read successfully; 1,077 array payloads were
  checked and 445 compressed arrays expanded.

Alternatives are recorded in `1000616005-alternatives.csv` and each manifest.
They cluster in bolometer AXUV results/calibration and CHROMEX analysis,
including `ANAL_SPECTRA`, response/calibration arrays and molybdenum-analysis
results. No alternatives were discarded.

## Adjacent-shot inline consensus

Shot 003 has 5,660 nodes, while 004/005 have 5,703. Its tree therefore cannot be
matched by node index. Matching full linked paths and usages establishes:

- 1,774 of the 1,789 inline values in 004 have identical meaningful values in 003.
- 82 of those matching paths have different donor node numbers.
- Fifteen values differ; none was copied to 005.

The `1000616005-consensus` candidate combines the latest-record hypothesis with
the 1,774 inferred inline values. MDSplus retrieved all **3,822 populated records**
successfully, including exact verification of the native inline values against
their expected donor bytes. Its 2,048 external descriptors and array hashes are
unchanged from the external-only candidate.

The unresolved inline paths are:

- `\TOP.CHROMEX.SETTINGS:LAMBDA_CTR`
- `\TOP.CHROMEX.CAMAC:TIME_START` and `:DELTA_TIME`
- `\TOP.HIREX.CAMAC:HIREX_1:WAVELENGTH`, `:HIGH_VOLTAGE`
- `\TOP.HIREX.CAMAC:HIREX_2:WAVELENGTH`, `:HIGH_VOLTAGE`, `:PRESSURE`
- `\TOP.HIREX.CAMAC:HIREX_3:PRESSURE`
- `\TOP.HIREX.CAMAC:HIREX_4:WAVELENGTH`, `:POSITION`, `:HIGH_VOLTAGE`, `:PRESSURE`
- `\TOP.HIREX.CAMAC:HIREX_5:WAVELENGTH`, `:HIGH_VOLTAGE`

Full values and donor node mappings are in the consensus directory's
`inline-disagreements.json` and `.csv`. Matching donor values are an inference
about 005, not direct recovery. Historical node states and policy metadata
remain unknown, and an absent candidate cannot distinguish an originally empty
node from a missing inline value. These candidates should retain their manifest
when used for analysis.

## Failed-clean hypothesis

The layouts support 004 having undergone a rewrite and 005 retaining its earlier
write-order layout: 004 has no node-order descents, while 005 has 639 across its
physical records, even alignment, and surviving revised analysis records.
No torn chain or unparsed tail was found in either file.

The historical TreeCleanDatafile implementation creates `.characteristics#`
and `.datafile#`, then removes the original characteristics before removing the
original datafile and renaming the temporary pair. A failure between those steps
could leave a missing characteristics alongside an older datafile. This is a
plausible mechanism, not a demonstrated cause; surviving `#` variants or old
logs would provide stronger evidence.

Physical placement is not a recovered TIME_INSERTED timestamp. Same-size
overwrites, later inline puts, and clears can break a simple append chronology.
The 20 latest selections therefore remain explicitly marked hypotheses.

## Code checks

Eight unit tests pass, covering reverse fragment order, nonzero RMS padding,
block-boundary RFAs, competing revisions, malformed/truncated input, compressed
logical lengths, inline padding/metadata exclusion, path-based NID comparison,
and donor consensus/disagreement. Native descriptor ABI offsets were checked
against the installed C headers before comparing descriptor and array hashes.

## Current progression and logbook proposal

The later candidate in `results/batch-interpolation/shots/1000616005/r0001/`
uses 004/006 as the nearest donor pair and 003/004/006/007/008 as progression
context. Three local wavelength progressions qualify using 003/004/006:

| Inline path suffix | Proposed float32 value for 005 |
|---|---:|
| HIREX_1:WAVELENGTH | 3935.41943359375 |
| HIREX_2:WAVELENGTH | 3968.88916015625 |
| HIREX_4:WAVELENGTH | 3946.011962890625 |

Values are in their existing stored numerical convention; no physical units
were invented. A sharp jump at 007 has a boundary slope 32–34 times the local
bracket slope. Both 007 and 008 remain in the evidence as excluded observations
from the other range. The other trends are steps, irregular or too small to
distinguish from representation noise. These are estimates in shot-number
space and do not establish the original inline bytes.

The SQL logbook snapshot contains 114 entries for run 1000616, five voided.
For this reconstruction, 33 non-voided target/donor/run-wide entries were retained.
Entry 80791 reports HIREX_5 INIT_ACTION failure on 005; corresponding donor
entries report the same failure. The failure qualifies the affected readbacks
and withholds automatic interpolation there. The notes supply no explicit
replacement wavelengths and do not explain the numerical break at 007.
RF tuning/PCS plans are not treated as HIREX wavelength settings. Run summaries
entered in 2004 retain their actual entry dates.

Native MDSplus retrieved all 3,837 populated records: 2,048 external,
1,773 donor-consensus inline, three target-data inferences, three interpolated
values and ten provisional donor values. All 1,077 array hashes were checked,
including 445 expanded compressed arrays. Exactly three NCI entries and native
scalar descriptors changed from the preceding 004/006 candidate; all other
descriptor and array hashes match. All 18 original input file hashes remained
unchanged, including the existing user-supplied 005 characteristics.

The packaged `nci-repair` command adds a dry-run and an optional local Ollama
claim extractor with configured node/units mappings. Normal use creates a
prepared triplet and posts its caveats to the logbook, voiding prior repair
entries for the shot in the same transaction. It refuses existing
characteristics and missing tree/data and never writes a standard NCI in the
archive. SQL publication uses SELECT, INSERT and updates to prior repair entries'
VOIDED timestamps. Legacy import posts a fresh entry and voids the entry identified
by its original receipt, regardless of topic. No remote logbook entry was inserted
or voided during development. See INSTALL-LINUX.md for Linux setup,
validation limits, NFS `/home` handling and `/tmp` model storage.
