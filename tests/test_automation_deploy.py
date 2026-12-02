import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('automation_deploy', Path(__file__).resolve().parents[1] / 'scripts/automation_deploy.py')
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
REPO = Path(__file__).resolve().parents[1]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(m.shutil, 'disk_usage',
                                       return_value=SimpleNamespace(free=500 * 1024**3)))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.root = self.home / '.local/share/chromiumQ'
        self.root.mkdir(parents=True)
        self.config = self.home / '.agent-browser/config.json'
        self.config.parent.mkdir()
        self.original = {'privateSetting': 'preserve', 'service': {'browserCapabilityRegistry': {'browserExecutables': [
            {'id': m.EXECUTABLE_ID, 'executablePath': 'old'}, {'id': 'unrelated', 'executablePath': 'untouched'}]}}}
        m.atomic_json(self.config, self.original)
        self.state = Path(self.temp.name) / 'state'
        self.candidate = Path(self.temp.name) / 'candidate'
        (self.candidate / 'chrome-linux').mkdir(parents=True)
        exe = self.candidate / 'chrome-linux/chrome'
        exe.write_bytes(b'fixture browser')
        smoke = self.candidate / 'smoke.json'
        smoke.write_text(json.dumps({'success': True, 'checks': {'navigatorWebdriver': False}}))
        self.manifest = {'schema': 'chromium-stealthcdp.artifact.v1', 'artifactName': '2+stealthcdp.test',
                         'platform': 'linux', 'chromeVersion': 'Chromium 2', 'chromium': {'dirty': False},
                         'patchset': {'dirty': False, 'patchQueueSha256': 'queue'},
                         'executable': {'relativePath': 'chrome-linux/chrome', 'sha256': m.sha256(exe)},
                         'smoke': {'relativePath': 'smoke.json', 'sha256': m.sha256(smoke)}}
        m.atomic_json(self.candidate / 'manifest.json', self.manifest)
        self.profile = self.home / '.config/chromium/Default/Preferences'
        self.profile.parent.mkdir(parents=True)
        self.profile.write_bytes(b'preserve this profile')
        (self.root / 'old').mkdir()
        (self.root / 'old/previous-browser').write_bytes(b'previous browser')
        (self.root / 'current').symlink_to('old')

    def test_bind_config_replaces_the_legacy_manifest_key(self):
        self.original['service']['browserBuildManifests'] = {
            'stealthcdp_chromium': {'manifestPath': 'previous', 'retained': True},
            'stock_chrome': {'manifestPath': 'stock'},
        }
        config = m.bind_config(self.original, self.root, self.manifest)
        self.assertEqual(config['service']['browserBuildManifests'], {
            'chromiumQ': {'manifestPath': str(self.root / 'manifest.json'), 'retained': True},
            'stock_chrome': {'manifestPath': 'stock'},
        })
        self.assertIn('stealthcdp_chromium', self.original['service']['browserBuildManifests'])

    def test_failed_acceptance_restores_config_alias_and_halts(self):
        before = self.config.read_bytes()
        with patch.object(m, 'qualify_agent_browser', side_effect=m.DeploymentError('bad webdriver')):
            with self.assertRaises(m.DeploymentError):
                m.deploy(self.candidate, self.state, REPO, home=self.home)
        self.assertEqual((self.root / 'current').readlink(), Path('old'))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.profile.read_bytes(), b'preserve this profile')
        self.assertEqual((self.root / 'old/previous-browser').read_bytes(), b'previous browser')
        self.assertFalse((self.home / '.local/bin/chromiumQ').exists())
        self.assertTrue((self.state / 'deployment-halted.json').exists())
        self.assertFalse((self.root / self.manifest['artifactName'] / m.OWNER_MARKER).exists())
        with self.assertRaisesRegex(m.DeploymentError, 'halted'):
            m.deploy(self.candidate, self.state, REPO, home=self.home)

    def test_installation_refuses_to_consume_disk_reserve(self):
        with patch.object(m.shutil, 'disk_usage', return_value=SimpleNamespace(free=200*1024**3)):
            with self.assertRaisesRegex(m.DeploymentError, 'free-disk reserve'):
                m.deploy(self.candidate, self.state, REPO, home=self.home)
        self.assertEqual((self.root / 'current').readlink(), Path('old'))
        self.assertFalse((self.state / 'deployment-transaction.json').exists())

    def test_success_updates_only_owned_bindings(self):
        with patch.object(m, 'qualify_agent_browser', return_value={'success': True}):
            result = m.deploy(self.candidate, self.state, REPO, home=self.home)
        self.assertEqual(result['status'], 'committed')
        config = json.loads(self.config.read_text())
        self.assertEqual(config['privateSetting'], 'preserve')
        rows = config['service']['browserCapabilityRegistry']['browserExecutables']
        self.assertEqual(rows[1], self.original['service']['browserCapabilityRegistry']['browserExecutables'][1])
        self.assertEqual(rows[0]['patchsetId'], 'queue')
        self.assertEqual(rows[0]['version'], 'Chromium 2')
        self.assertTrue((self.root / self.manifest['artifactName'] / m.OWNER_MARKER).exists())

    def test_interrupted_transaction_rolls_back_before_next_attempt(self):
        before = m._snapshot(self.config)
        m.atomic_json(self.state / 'deployment-transaction.json', {'status': 'prepared', 'before': {str(self.config): before}})
        self.config.write_text('partial new config')
        result = m.recover_deployment(self.state)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(json.loads(self.config.read_text()), self.original)
        self.assertTrue((self.state / 'deployment-halted.json').exists())

    def test_retention_protects_live_versions_and_unowned_data(self):
        proc = Path(self.temp.name) / 'proc'
        proc.mkdir()
        for i in range(6):
            version = self.root / str(i)
            version.mkdir()
            m.atomic_json(version / m.OWNER_MARKER, {'schema': 'stealthcdp.automation-owned.v1', 'acceptedAt': i})
        (proc / '123').mkdir()
        (proc / '123/exe').symlink_to(self.root / '0/chrome')
        result = m.retain_versions(self.root, proc_root=proc)
        self.assertEqual({Path(x).name for x in result['removed']}, {'1', '2'})
        self.assertTrue((self.root / '0').exists())
        self.assertTrue((self.root / 'old').exists())
        self.assertTrue((self.root / '5').exists())

    def test_private_cleanup_refuses_process_without_exact_socket_environment(self):
        import os
        runtime=self.root/'runtime'
        runtime.mkdir()
        (runtime/'runtime-host.pid').write_text(str(os.getpid()))
        with patch.object(m.os,'kill') as kill:
            with self.assertRaisesRegex(m.DeploymentError,'identity could not be proved'):
                m._stop_private_runtime({'AGENT_BROWSER_SOCKET_DIR':str(runtime)})
        kill.assert_not_called()

    def test_candidate_selection_uses_private_runtime_instead_of_shared_installed_browser(self):
        selected = {}
        candidate = self.candidate / 'chrome-linux/chrome'
        expected = self.manifest['executable']['sha256']
        real_hash = m.sha256
        def run(argv, **kwargs):
            if argv[-1] == '--version':
                return SimpleNamespace(stdout='Chromium 2\n', returncode=0)
            env=kwargs['env']
            if argv[-2:] == ['open', 'about:blank']:
                # Stateful Agent Browser routing: a unique session still maps to
                # the existing shared runtime unless its socket is isolated.
                selected['private']=bool(env.get('AGENT_BROWSER_SOCKET_DIR'))
                selected['hash']=expected if selected['private'] else 'installed-browser-sha'
            data={}
            if argv[-2:] == ['get','browser-pid']: data={'pid':2147483647}
            elif 'eval' in argv: data={'result':'{"webdriver":false,"userAgent":"fixture"}'}
            return SimpleNamespace(stdout=json.dumps({'success':True,'data':data}),stderr='',returncode=0)
        def hash_file(path):
            return selected['hash'] if str(path).startswith('/proc/') else real_hash(path)
        with patch.object(m.subprocess,'run',side_effect=run), \
             patch.object(m,'sha256',side_effect=hash_file), \
             patch.object(m.os,'readlink',return_value=str(candidate)):
            receipt=m.qualify_agent_browser(candidate,self.manifest,config_path=self.config)
        self.assertTrue(receipt['success'])
        self.assertTrue(selected['private'])

    def test_wrong_selected_binary_closes_only_unique_disposable_session(self):
        commands = []
        def command(argv, timeout=90, runtime_env=None):
            commands.append(argv)
            if argv[-2:] == ['get', 'browser-pid']:
                return {'pid': 2147483647}
            return {'closed': True}
        with patch.object(m.subprocess, 'run', return_value=SimpleNamespace(stdout='Chromium 2\n')), \
             patch.object(m, '_command', side_effect=command), \
             patch.object(m, 'sha256', side_effect=[self.manifest['executable']['sha256'], 'wrong']), \
             patch.object(m.os, 'readlink', return_value='/unexpected/chrome'):
            with self.assertRaisesRegex(m.DeploymentError, 'does not match'):
                m.qualify_agent_browser(self.candidate / 'chrome-linux/chrome', self.manifest, config_path=self.config, installed=True)
        self.assertEqual(commands[-1][-1], 'close')
        self.assertNotIn('--all', commands[-1])
        self.assertIn('--session', commands[-1])
        self.assertEqual(json.loads(self.config.read_text()), self.original)

    def test_retention_refuses_symlink_marked_directories(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        m.atomic_json(outside / m.OWNER_MARKER, {'schema': 'stealthcdp.automation-owned.v1', 'acceptedAt': 0})
        (self.root / 'escape').symlink_to(outside)
        proc = Path(self.temp.name) / 'proc'
        proc.mkdir()
        self.assertEqual(m.retain_versions(self.root, keep=0, proc_root=proc)['removed'], [])
        self.assertTrue(outside.exists())


if __name__ == '__main__':
    unittest.main()
