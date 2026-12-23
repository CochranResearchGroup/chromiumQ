import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

scripts = Path(__file__).resolve().parents[1] / 'scripts'
installer = runpy.run_path(str(scripts / 'install-process-probe.py'))


class ProbeReplacementTests(unittest.TestCase):
    def test_only_fixed_no_argument_commands_are_granted(self):
        rules = installer['rules']('operator')
        self.assertEqual(rules.splitlines(), [
            'operator ALL=(root) NOPASSWD: /usr/local/libexec/chromiumQ-process-probe ""',
            'operator ALL=(root) NOPASSWD: /usr/local/libexec/chromiumQ-replace-probe ""',
        ])
        if not Path('/usr/sbin/visudo').exists():
            self.skipTest('visudo is unavailable')
        subprocess.run(['/usr/sbin/visudo', '-cf', '-'], input=rules, text=True, check=True)

    def test_helper_only_restores_approved_bytes(self):
        data = (scripts / 'automation_process_probe.py').read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp) / 'replace'
            helper.write_bytes(installer['replacement_helper'](data))
            self.assertTrue(helper.read_bytes().startswith(b'#!/usr/bin/python3 -I\n'))
            with patch('os.geteuid', return_value=0), patch('tempfile.mkstemp') as denied, \
                    patch('sys.argv', [str(helper), 'other']), self.assertRaises(SystemExit):
                runpy.run_path(str(helper), run_name='__main__')
            denied.assert_not_called()
            with patch('os.geteuid', return_value=0), patch('sys.argv', [str(helper)]), \
                    patch('tempfile.mkstemp', side_effect=RuntimeError('stop before write')) as create:
                with self.assertRaisesRegex(RuntimeError, 'stop before write'):
                    runpy.run_path(str(helper), run_name='__main__')
                self.assertEqual(Path(create.call_args.kwargs['dir']), Path('/usr/local/libexec'))
            self.assertEqual(runpy.run_path(str(helper))['APPROVED'], data)

    def test_replacement_is_atomic_and_preserves_approved_bytes(self):
        data = (scripts / 'automation_process_probe.py').read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp) / 'replace'
            helper.write_bytes(installer['replacement_helper'](data))
            target = Path(tmp) / 'probe'
            target.write_bytes(b'previous')
            previous = target.stat().st_ino
            module = runpy.run_path(str(helper))
            with patch.object(Path, 'lstat', return_value=os.stat('/')), \
                    patch('os.fchown') as owner:
                module['install'](target, module['APPROVED'], 0o755)
            owner.assert_called_once()
            self.assertEqual(owner.call_args.args[1:], (0, 0))
            self.assertNotEqual(target.stat().st_ino, previous)
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
