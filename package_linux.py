#!/usr/bin/env python3
"""Build a source-only Linux bundle; excludes credentials, models and shot data."""
import hashlib
import io
from pathlib import Path
import tarfile

ROOT=Path(__file__).resolve().parent
FILES=[
    'nci_repair.py','batch_recover.py','nci_recover.py','fill_inline_consensus.py','recovery_rules.py',
    'progression.py','insertion_timing.py','native_validate.py','tree_filename_lookup.py','repair_session.py',
    'logbook_client.py','logbook_evidence.py','logbook_support.py','logbook_model.py','inspect_prompt.py','compare_dry_runs.py',
    'repair_artifact.py','prepared_triplet.py','repair_access.py','repair_mdsip_server.py','ACCESS-TRIAL.txt','REPAIR-ACCESS-PLAN.md','USER-NOTICE-DRAFT.txt',
    'activate_repaired_shots.fun','deactivate_repaired_shots.fun','SERVER-TDI-ACCESS.txt',
    'apply_insertion_policy_update.sh','INSERTION-POLICY-UPDATE.txt',
    'configure_credentials.py','install.sh','install-shared-access.sh','activate-repaired-shots.sh','rerun-spectroscopy-repairs.sh',
    'repaired-shots-functions.sh','install-global-shell-functions.sh','install_global_shell_functions.py','SHELL-FUNCTIONS.txt',
    'serve-local-llm.sh','requirements.txt',
    'config.example.json','node-rules.example.json','node-rules.spectroscopy.json',
    'node-rules.spectroscopy.evidence.json','INSTALL-LINUX.md',
    'test_nci_recover.py','test_batch_recovery.py','test_tree_filename_lookup.py',
    'test_progression.py','test_nci_repair.py','test_logbook_model.py','test_spectroscopy_rules.py','test_repair_access.py','test_shell_functions.py','test_insertion_timing.py']
SHELL_FILES=['repair_access.py','native_validate.py','repair_mdsip_server.py','activate-repaired-shots.sh',
             'activate_repaired_shots.fun','deactivate_repaired_shots.fun','SERVER-TDI-ACCESS.txt',
             'repaired-shots-functions.sh','install-shared-access.sh','install-global-shell-functions.sh',
             'install_global_shell_functions.py','SHELL-FUNCTIONS.txt']
PROMPT_UPDATE_FILES=['logbook_model.py','test_logbook_model.py','inspect_prompt.py',
                     'apply_prompt_update.sh','PROMPT-UPDATE.txt']
TIMING_UPDATE_FILES=['nci_recover.py','batch_recover.py','insertion_timing.py',
                     'test_nci_recover.py','test_batch_recovery.py','test_progression.py','test_insertion_timing.py',
                     'apply_insertion_policy_update.sh','INSERTION-POLICY-UPDATE.txt']


def build_bundle(name,files):
    destination=ROOT/'dist'/(name+'.tar.gz')
    destination.parent.mkdir(exist_ok=True)
    checks=[]
    with tarfile.open(destination,'w:gz') as archive:
        for filename in files:
            path=ROOT/filename
            payload=path.read_bytes()
            checks.append(hashlib.sha256(payload).hexdigest()+'  '+filename)
            item=tarfile.TarInfo(name+'/'+filename)
            item.size=len(payload);item.mode=0o755 if filename.endswith('.sh') else 0o644
            archive.addfile(item,io.BytesIO(payload))
        payload=('\n'.join(checks)+'\n').encode()
        item=tarfile.TarInfo(name+'/SHA256SUMS');item.size=len(payload);item.mode=0o644
        archive.addfile(item,io.BytesIO(payload))
    checksum=hashlib.sha256(destination.read_bytes()).hexdigest()
    destination.with_suffix(destination.suffix+'.sha256').write_text(checksum+'  '+destination.name+'\n')
    print(str(destination));print(f'{destination.stat().st_size:,} bytes; {len(files)} source/config/document files')


def build():
    build_bundle('nci-repair-linux',FILES)
    build_bundle('nci-repair-shell-functions',SHELL_FILES)
    build_bundle('nci-repair-insertion-update',TIMING_UPDATE_FILES)
    # Keep the previous prompt-only updater frozen; this release changes publication too.


if __name__=='__main__':build()
