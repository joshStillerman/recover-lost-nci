import contextlib
import hashlib
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import install_global_shell_functions as hooks


class GlobalFunctionsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='nci global functions ')
        self.root=Path(self.temp.name);self.etc=self.root/'etc';self.etc.mkdir()
        self.prefix=self.root/'shared prefix';self.package=self.root/'package';self.package.mkdir()
        files=['install-shared-access.sh','install_global_shell_functions.py','install-global-shell-functions.sh',
               'repaired-shots-functions.sh','activate-repaired-shots.sh','repair_access.py','native_validate.py','repair_mdsip_server.py']
        checks=[]
        for name in files:
            payload=Path(__file__).with_name(name).read_bytes()
            (self.package/name).write_bytes(payload)
            checks.append(hashlib.sha256(payload).hexdigest()+'  '+name)
        (self.package/'SHA256SUMS').write_text('\n'.join(checks)+'\n')
        self.original={}
        for name in ('profile','bash.bashrc','bashrc','zsh/zshrc'):
            path=self.etc/name;path.parent.mkdir(exist_ok=True)
            path.write_text('# Original '+name+'\n')
            self.original[name]=path.read_bytes()
        (self.etc/'profile').chmod(0o444)
        self.env=dict(os.environ)
        for name in ('NCI_REPAIR_ACCESS','NCI_REPAIR_SHARED_LIB','NCI_REPAIR_ENTRYPOINT'):
            self.env.pop(name,None)

    def tearDown(self):self.temp.cleanup()

    def install(self,**kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return hooks.install(self.prefix,self.etc,self.package,**kwargs)

    def shell(self,code,shell='bash',**extra):
        command=([shell,'--noprofile','--norc','-c',code] if shell=='bash' else [shell,'-f','-c',code])
        return subprocess.run(command,env=dict(self.env,**extra),text=True,capture_output=True,check=True)

    def test_installs_global_hooks_with_backups_and_is_idempotent(self):
        result=self.install()
        self.assertEqual(result['changed'],5)
        backup=Path(result['backup'])
        self.assertEqual(backup.stat().st_mode&0o777,0o700)
        for name,payload in self.original.items():
            self.assertEqual((backup/name).read_bytes(),payload)
            current=(self.etc/name).read_text()
            self.assertTrue(current.startswith(payload.decode()))
            self.assertEqual(current.count(hooks.BEGIN),1)
        self.assertEqual((self.etc/'profile').stat().st_mode&0o777,0o444)
        before={str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()}
        self.assertEqual(self.install()['changed'],0)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()})

    def test_public_functions_change_the_current_shell_and_restore_it(self):
        self.install()
        for shell in ('bash','zsh'):
            if not shutil.which(shell):continue
            startup=self.etc/('profile' if shell=='bash' else 'zsh/zshrc')
            code=('. '+shlex.quote(str(startup))+'; '
                  'activate-repaired-shots spectroscopy; printf "%s\\n" "$spectroscopy_path"; '
                  'deactivate-repaired-shots spectroscopy; printf "%s\\n" "$spectroscopy_path"; '
                  'set -- unrelated-caller-argument; activate-repaired-shots; printf "%s\\n" "$default_tree_path"; '
                  'deactivate-repaired-shots; printf "%s\\n" "$default_tree_path"')
            result=self.shell(code,shell,spectroscopy_path='/original',default_tree_path='/default')
            self.assertEqual(result.stdout.splitlines(),['/cmod/trees/archives/repaired-shots;/original','/original',
                                                       '/cmod/trees/archives/repaired-shots;/default','/default'])
            self.assertNotIn('can only',result.stderr)

    def test_loading_global_profile_is_silent_and_does_not_activate(self):
        self.install()
        for shell in ('bash','zsh'):
            if not shutil.which(shell):continue
            startup=self.etc/('profile' if shell=='bash' else 'zsh/zshrc')
            code='. '+shlex.quote(str(startup))+'; printf "%s\\n" "$spectroscopy_path" "$default_tree_path"'
            result=self.shell(code,shell,spectroscopy_path='/original',default_tree_path='/default')
            self.assertEqual(result.stdout.splitlines(),['/original','/default'])
            self.assertEqual(result.stderr,'')

    def test_interactive_bash_rc_loads_the_functions(self):
        self.install()
        result=subprocess.run(['bash','--noprofile','--rcfile',str(self.etc/'bash.bashrc'),'-ic',
                               'type -t activate-repaired-shots; type -t deactivate-repaired-shots'],
                              env=self.env,text=True,capture_output=True,check=True)
        self.assertEqual(result.stdout.splitlines(),['function','function'])

    def test_thin_arguments_are_forwarded_without_changing_client_paths(self):
        self.install()
        stub=self.root/'stub'
        stub.write_text('#!/bin/sh\nprintf "<%s>\\n" "$@"\n');stub.chmod(0o700)
        code=('. '+shlex.quote(str(self.etc/'profile'))+'; '
              'activate-repaired-shots spectroscopy --thin; deactivate-repaired-shots spectroscopy --thin; '
              'printf "%s\\n" "$spectroscopy_path"')
        result=self.shell(code,NCI_REPAIR_ACCESS=str(stub),spectroscopy_path='/original')
        self.assertEqual(result.stdout.splitlines(),['<environment>','<activate>','<spectroscopy>','<--thin>',
                                                     '<environment>','<deactivate>','<spectroscopy>','<--thin>','/original'])

    def test_dry_run_does_not_install_or_change_files(self):
        before={str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()}
        with patch.object(hooks.subprocess,'run') as command:
            self.assertTrue(self.install(dry_run=True)['dry_run']);command.assert_not_called()
        self.assertFalse(self.prefix.exists())
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()})

    def test_hooks_only_reads_shared_code_without_reinstalling_it(self):
        self.install()
        shared={str(p):p.read_bytes() for p in self.prefix.rglob('*') if p.is_file()}
        with patch.object(hooks.subprocess,'run') as command:
            self.assertEqual(self.install(hooks_only=True)['changed'],0)
            command.assert_not_called()
        self.assertEqual(shared,{str(p):p.read_bytes() for p in self.prefix.rglob('*') if p.is_file()})

    def test_hooks_only_refuses_missing_shared_code_before_startup_changes(self):
        before={str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError,'missing/outdated'):self.install(hooks_only=True)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.etc.rglob('*') if p.is_file()})

    def test_symlink_is_refused_before_any_changes(self):
        original=self.etc/'profile';original.unlink()
        outside=self.root/'outside';outside.write_text('unchanged')
        original.symlink_to(outside)
        with self.assertRaisesRegex(ValueError,'symlink'):self.install()
        self.assertFalse(self.prefix.exists());self.assertEqual(outside.read_text(),'unchanged')

    def test_failure_restores_already_modified_startup_files(self):
        original_replace=hooks.replace;attempts=[]
        def fail_second(*args,**kwargs):
            attempts.append(args[0])
            if len(attempts)==2:raise OSError('simulated write failure')
            return original_replace(*args,**kwargs)
        with patch.object(hooks,'replace',side_effect=fail_second):
            with self.assertRaisesRegex(OSError,'simulated'):self.install()
        for name,payload in self.original.items():self.assertEqual((self.etc/name).read_bytes(),payload)
        self.assertFalse((self.etc/'profile.d/nci-repaired-shots.sh').exists())

    def test_posix_bash_can_read_the_profile_without_function_syntax_errors(self):
        self.install()
        result=subprocess.run(['bash','--posix','-c','. "$1"; printf "%s\\n" ok','test',str(self.etc/'profile')],
                              env=self.env,text=True,capture_output=True,check=True)
        self.assertEqual(result.stdout,'ok\n');self.assertEqual(result.stderr,'')


if __name__=='__main__':unittest.main()
