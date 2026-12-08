# Implemented repaired-shot access

The final destination is `/cmod/trees/archives/repaired-shots/`, shared by all
users, trees and shots. Every published triplet has normal filenames directly
in that directory. Original archives receive no files or sidecars.

`prepared_triplet.py` performs source eligibility, verified copies, durable
pending publication, no-overwrite file installation and manifest validation.
Source tree/datafile and the validated NCI are copied during preparation only.
A public .tree appears last, after the void-and-replace logbook transaction commits.
The pending GUID/body survive failure; a matching committed result is reused.
Previously published v1 candidates are imported without a second model run.
The original receipt identifies the entry to void under its original topic;
a fresh receipt and entry describe access through the repaired directory.
Original archive sidecars are read-only and remain unchanged.

The repair generator refuses an intact original or missing tree/datafile.
TreeFileName lookup excludes the dedicated repaired directory and prior
managed views, so reconstructed files cannot qualify as intact donors.
Dry-run retains its temporary proposal-only behavior.

The executable shared entrypoint is
`/usr/local/cmod/bin/activate-repaired-shots.sh`. It accepts an optional tree;
no tree selects default_tree_path. `--deactivate` restores the exact prior
unset/empty/set state. All return guards run inside functions; direct execution
without --thin prints the source instruction and stops. Activation creates no
shot files and needs no per-user data directory.

Local activation prepends the dedicated directory. Distributed activation
infers an existing host:: prefix or accepts --server. Applications using an
MDSplus Connection call activate_repaired_shots / deactivate_repaired_shots
through that same connection. Their .fun files live on the server's MDS_PATH
in /usr/local/cmod/tdi; there are no workstation activation files. The optional
tree argument selects <tree>_path, or default_tree_path when omitted. The
functions preserve existence, refuse changed settings, and return a receipt
identifying the reconstructed view. Open contexts produce a warning and retain
their current files; close/reopen affected trees to use a changed path. Neither
function closes trees automatically. Verify two-connection OS
environment isolation before enabling them on a service. An optional loopback
service provides one worker process per connection if the usual service shares
its environment. No user program is launched.

`logbook_client.py` prefers the maintainer's read-only ~/.logbookpw.
Publication checks the live TOPICS schema, inserts DATA_REPAIR if absent, voids
prior repair entries for the shot and inserts the new ENTRIES row in the same
transaction. Previous receipts and generated repair headings find older topics.
Only old repair entries' VOIDED timestamps change; their text remains intact.
Unrelated notes and identifiable other trees are preserved. Failure rolls back
the voids and insert together; GUID retries reuse the active entry. Access-only
helpers import no SQL client and never read the password.

See ACCESS-TRIAL.txt for the current installation, import and access commands.
The tests exercise an original directory made read-only, failure/retry,
legacy import, multiple trees/shots, no-copy activation, shell guard failures,
unset/empty/set restoration, native local/distributed/thin reads and independent
thin connections. Site SQL permissions and mfedata01:8000 are checked by the
server trial. The user will paste the finalized ticket note; no message has
been sent on their behalf.
