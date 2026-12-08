#!/usr/bin/env python3
"""Exercise the installed .fun files in isolated native TDI/MDSip processes.

No SQL, LLM, original-archive writes, or /usr/local/cmod installation.
Only the copied test activation file substitutes a temporary fixture directory.
"""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from native_access_trial import Local, read_record
from native_validate import find_library_dir
from repair_access import Connection, probe_isolation


def run():
    root = Path(__file__).resolve().parent
    library = find_library_dir()
    os.environ['MDSPLUS_DIR'] = str(library.parent)
    os.environ['MDS_PATH'] = str(root) + ';' + str(library.parent/'tdi')
    local = Local()
    directory = '/cmod/trees/archives/repaired-shots'
    checks = []

    def failure(client, expression):
        try:
            client.get(expression)
        except ValueError:
            return
        raise AssertionError('Unexpectedly accepted: ' + expression)

    def setenv(client, name, value=None):
        command = name if value is None else name + '=' + value
        assert client.get('setenv(' + json.dumps(command) + ')') & 1

    def unreadable(client):
        try:
            read_record(client)
        except ValueError:
            return
        raise AssertionError('Read an unrepaired missing-characteristics fixture')

    def exists(client, name):
        return bool(client.get('_old=""; MdsShr->TranslateLogicalXd(descr(' + json.dumps(name) + '),xd(_old))') & 1)

    for tree, variable in [('spectroscopy', 'spectroscopy_path'), (None, 'default_tree_path')]:
        args = json.dumps(tree) if tree else ''
        activate = 'activate_repaired_shots(' + args + ')'
        deactivate = 'deactivate_repaired_shots(' + args + ')'
        for prior in (None, '', '/original with spaces;server::/archive', '/quotes";literal$(echo value)'):
            setenv(local, 'default_tree_path', '/default')
            setenv(local, variable, prior)
            receipt = local.get(activate)
            fallback = prior or ('' if tree is None else '/default')
            expected = directory + (';' + fallback if fallback else '')
            assert local.get('getenv(' + json.dumps(variable) + ')') == expected
            assert local.get(activate) == receipt
            assert 'RECONSTRUCTED SHOT VIEW' in receipt
            local.get(deactivate)
            assert local.get('getenv(' + json.dumps(variable) + ')') == (prior or '')
            assert exists(local, variable) == (prior is not None)
            failure(local, deactivate)
            checks.append((tree or 'default') + ':' + repr(prior))

    setenv(local, 'spectroscopy_path', '/original')
    for bad in ('"bad;name"', '"1bad"', '"bad-name"', '1', '["spectroscopy","other"]'):
        for operation in ('activate', 'deactivate'):
            failure(local, operation + '_repaired_shots(' + bad + ')')
            assert local.get('getenv("spectroscopy_path")') == '/original'
    local.get('activate_repaired_shots(" SPECTROSCOPY ")')
    setenv(local, 'spectroscopy_path', '/user-changed')
    failure(local, 'activate_repaired_shots("spectroscopy")')
    failure(local, 'deactivate_repaired_shots("spectroscopy")')
    assert local.get('getenv("spectroscopy_path")') == '/user-changed'
    setenv(local, 'spectroscopy_path', directory + ';/original')
    local.get('deactivate_repaired_shots("spectroscopy")')
    local.get('activate_repaired_shots()')
    local.get('activate_repaired_shots("spectroscopy")')
    local.get('deactivate_repaired_shots()')
    local.get('deactivate_repaired_shots("spectroscopy")')
    assert local.get('getenv("spectroscopy_path")') == '/original'
    local.get('activate_repaired_shots("")')
    local.get('deactivate_repaired_shots("")')

    fixture = Path(json.loads((root/'results/native-persistent-access-verification.json').read_text())['fixture'])
    original = fixture/'original'
    repaired = fixture/'repaired-shots'
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
              for folder in (original, repaired) for p in folder.iterdir() if p.is_file()}
    trial = Path(tempfile.mkdtemp(prefix='nci-server-tdi-', dir='/tmp'))
    functions = trial/'tdi'
    functions.mkdir()
    for name in ('activate_repaired_shots.fun', 'deactivate_repaired_shots.fun'):
        content = (root/name).read_text()
        if name.startswith('activate_'):
            content = content.replace('"' + directory + '"', json.dumps(str(repaired)))
        (functions/name).write_text(content)
    with socket.socket() as port_socket:
        port_socket.bind(('127.0.0.1', 0))
        port = port_socket.getsockname()[1]
    environment = dict(os.environ, spectroscopy_path=str(original), default_tree_path=str(original),
                       MDS_PATH=str(functions)+';'+str(library.parent/'tdi'))
    log = (trial/'mdsip.log').open('w')
    server = subprocess.Popen([sys.executable, str(root/'repair_mdsip_server.py'), '--port', str(port)],
                              env=environment, stdout=log, stderr=log)
    endpoint = '127.0.0.1:' + str(port)
    a = b = c = None
    try:
        for _ in range(50):
            if server.poll() is not None:
                raise RuntimeError((trial/'mdsip.log').read_text())
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        probe_isolation(endpoint)
        a, b = Connection(endpoint), Connection(endpoint)
        for client in (a, b):
            assert client.get('getenv("spectroscopy_path")') == str(original)
            unreadable(client)
        receipt = a.get('activate_repaired_shots("spectroscopy")')
        assert 'RECONSTRUCTED SHOT VIEW' in receipt
        value = read_record(a)
        assert value == -0.11819694936275482
        assert b.get('getenv("spectroscopy_path")') == str(original)
        unreadable(b)
        a.get('TreeOpen("spectroscopy",1000616005,1)')
        repeated = a.get('activate_repaired_shots("spectroscopy")')
        assert 'WARNING: Trees are already open' in repeated
        assert a.get('getdbi("NUMBER_OPENED")') > 0
        message = a.get('deactivate_repaired_shots("spectroscopy")')
        assert 'WARNING: Trees are already open' in message
        assert a.get('getenv("spectroscopy_path")') == str(original)
        assert a.get('data(\\TOP.CHROMEX.CAMAC:TIME_START)') == value
        assert a.get('getdbi("NUMBER_OPENED")') > 0
        a.get('TreeClose("spectroscopy",1000616005)')
        unreadable(a)
        # Activation with the original broken tree already open changes the
        # search path but must not close or silently replace its current files.
        a.get('TreeOpen("spectroscopy",1000616005,1)')
        assert a.get('getdbi("NUMBER_OPENED")') > 0
        message = a.get('activate_repaired_shots("spectroscopy")')
        assert 'WARNING: Trees are already open' in message
        assert a.get('getenv("spectroscopy_path")') == str(repaired)+';'+str(original)
        assert a.get('getdbi("NUMBER_OPENED")') > 0
        failure(a, 'data(\\TOP.CHROMEX.CAMAC:TIME_START)')
        a.get('TreeClose("spectroscopy",1000616005)')
        assert read_record(a) == value
        a.get('deactivate_repaired_shots("spectroscopy")')
        assert b.get('getenv("spectroscopy_path")') == str(original)
        setenv(a, 'spectroscopy_path')
        a.get('activate_repaired_shots()')
        assert read_record(a) == value
        a.get('deactivate_repaired_shots()')
        a.get('activate_repaired_shots("spectroscopy")')
        a.close()
        a = Connection(endpoint)
        assert a.get('getenv("spectroscopy_path")') == str(original)
        failure(a, 'deactivate_repaired_shots("spectroscopy")')
        # Exercise the actual Python API used in the reported traceback. The
        # result is an MDSplus string; keeping it separate preserves Connection.
        sys.path.insert(0, str(library.parent/'python'))
        from MDSplus import Connection as PythonConnection
        c = PythonConnection(endpoint)
        c.openTree('spectroscopy', 1000616005)
        receipt = c.get('activate_repaired_shots()')
        assert 'WARNING: Trees are already open' in str(receipt.data())
        assert isinstance(c, PythonConnection)
        assert int(c.get('getdbi("NUMBER_OPENED")').data()) > 0
        c.closeAllTrees()
        c.get('deactivate_repaired_shots()')
        receipt = c.get('activate_repaired_shots("spectroscopy")')
        assert isinstance(c, PythonConnection)
        assert not hasattr(receipt, 'openTree')
        c.openTree('spectroscopy', 1000616005)
        assert float(c.get('data(\\TOP.CHROMEX.CAMAC:TIME_START)').data()) == value
        message = c.get('deactivate_repaired_shots("spectroscopy")').data()
        assert 'WARNING' in str(message)
        assert isinstance(c, PythonConnection)
        c.closeAllTrees()
        c.disconnect()
        c = None
        listener = json.loads((trial/'mdsip.log').read_text().splitlines()[0])
        server_output = Path(listener['log']).read_text()
        assert 'Close and reopen affected trees to use the repaired path.' in server_output
        assert 'Future opens use the restored path.' in server_output
        assert {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                for folder in (original, repaired) for p in folder.iterdir() if p.is_file()} == hashes
        result = dict(files={name: hashlib.sha256((root/name).read_bytes()).hexdigest()
                             for name in ('activate_repaired_shots.fun', 'deactivate_repaired_shots.fun')},
                      original_functions_autoloaded=True, local_path_roundtrips=checks,
                      invalid_arguments_refused=True, changed_paths_preserved=True,
                      default_and_named_states_independent=True, empty_argument_selects_default=True,
                      remote_autoload_without_client_files=True, second_connection_unaffected=True,
                      open_tree_activation_and_deactivation_warn=True,
                      open_tree_warnings_written_to_server_output=True,
                      existing_trees_keep_their_files=True, close_reopen_applies_new_path=True,
                      functions_do_not_close_trees=True, reconnect_resets_state=True,
                      python_connection_preserved_after_get=True,
                      python_activation_after_openTree_passed=True,
                      python_openTree_after_activation_passed=True,
                      repaired_shot_read=value, fixture_files_unchanged=True, sql_access=False, llm_access=False,
                      server_installation_performed=False, site_mfedata01_test_performed=False,
                      fixture=str(trial))
        (root/'results/server-tdi-access-verification.json').write_text(json.dumps(result, indent=2)+'\n')
        print(json.dumps(result, indent=2))
    finally:
        if c:
            c.closeAllTrees()
            c.disconnect()
        if a:
            a.close()
        if b:
            b.close()
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        log.close()


if __name__ == '__main__':
    run()
