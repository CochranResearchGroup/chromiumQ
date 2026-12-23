import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import automation as m
from automation_pipeline import build_recipe_sha256

class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {'state_dir': str(self.root / 'state'), 'source_repo': str(self.root / 'source'), 'depot_tools': '/depot', 'installed_root': str(self.root/'nonexistent')}
        (self.root / 'source/patches').mkdir(parents=True)
        (self.root / 'source/patches/one.patch').write_text('approved')
        self.target = {'version': '156.0.8078.47', 'upstream_revision': 'a'*40}

    def fake_command(self, argv, cwd=None, timeout=300):
        if argv[:2] == ['git', 'clone']:
            import shutil
            shutil.copytree(self.root / 'source', Path(argv[-1]))
        return ''

    def github(self):
        from unittest.mock import Mock
        gh = Mock()
        gh.preflight.return_value = {'push': True}
        gh.notify.return_value = {'delivered': True}
        return gh

    def controller(self):
        return m.Controller(self.config, github=self.github(), discover_fn=lambda: dict(self.target))

    def test_legacy_baseline_cannot_hide_codec_recipe_change(self):
        controller = self.controller()
        m.atomic_json(controller.root/'baseline.json', {'version':self.target['version'],
            'patch_queue_sha256':m.patch_digest(self.root/'source')})
        with patch.object(m,'command',side_effect=self.fake_command), \
             patch.object(m,'headroom',return_value={'ready':False}):
            result=controller.run()
        self.assertEqual(result['state'],'deferred')
        self.assertIn('build_recipe_sha256',result['target'])
        controller.github.publish.assert_not_called()

    def test_conservative_admission_accepts_16_gib(self):
        from collections import namedtuple

        meminfo = self.root / 'meminfo'
        meminfo.write_text('MemAvailable: 16777216 kB\n')
        disk = namedtuple('Disk', 'free')(200 * 1024**3)
        with patch.object(m.shutil, 'disk_usage', return_value=disk):
            self.assertTrue(m.headroom(self.root, meminfo, memory_gib=16)['ready'])
            self.assertFalse(m.headroom(self.root, meminfo, memory_gib=32)['ready'])
            meminfo.write_text('MemAvailable: 16777215 kB\n')
            self.assertFalse(m.headroom(self.root, meminfo, memory_gib=16)['ready'])

    def test_unchanged_never_builds_or_publishes(self):
        controller = self.controller()
        m.atomic_json(controller.root / 'baseline.json', {'version': self.target['version'], 'patch_queue_sha256': m.patch_digest(self.root/'source'), 'build_recipe_sha256':build_recipe_sha256()})
        with patch.object(m, 'command', side_effect=self.fake_command):
            result = controller.run()
        self.assertEqual(result['state'], 'unchanged')
        controller.github.integrate.assert_not_called()
        controller.github.publish.assert_not_called()

    def test_failure_same_target_stops_without_rebuilding(self):
        controller = self.controller()
        target = dict(self.target, approved_patch_queue_sha256=m.patch_digest(self.root/'source'))
        identity = m.target_id(target)
        m.atomic_json(controller.root/'runs'/identity/'run.json', {'id':identity,'state':'failed'})
        with patch.object(m, 'command', side_effect=self.fake_command):
            result=controller.run()
        self.assertEqual(result['state'],'stopped')
        controller.github.publish.assert_not_called()

    def test_resource_shortage_defers_without_pipeline(self):
        controller=self.controller()
        with patch.object(m,'command',side_effect=self.fake_command), patch.object(m,'headroom',return_value={'ready':False}):
            result=controller.run()
        self.assertEqual(result['state'],'deferred')
        controller.github.publish.assert_not_called()

    def test_requeue_after_export_uses_original_publication(self):
        controller = self.controller()
        recipe = build_recipe_sha256()
        target = dict(self.target, approved_patch_queue_sha256='a'*64, build_recipe_sha256=recipe)
        identity = m.target_id(target)
        context = dict(target, run_id=identity, patch_queue_sha256=m.patch_digest(self.root/'source'),
                       distribution_qualification=dict(success=True, build_recipe_sha256=recipe))
        run = dict(id=identity, target=target, stage='publish', state='failed', context=context,
                   integration=dict(source_commit='b'*40), error='old failure')
        controller.deploy_fn = lambda *args, **kwargs: {'status': 'committed'}
        context['artifact'] = str(self.root/'candidate')
        controller.save(run)
        with patch.object(m, 'command', side_effect=self.fake_command), \
             patch.object(controller, 'maintain', return_value={}), \
             patch.object(m, 'headroom', side_effect=AssertionError('unexpected rebuild')):
            self.assertEqual(controller.run()['state'], 'stopped')
            controller.github.publish.return_value = {'tag': 'fixture'}
            result = controller.run(requeue=True)
        self.assertEqual((result['id'], result['state']), (identity, 'complete'))
        self.assertNotIn('error', result)
        controller.github.publish.assert_called_once_with(context, run['integration'])
        history, = (controller.root/'runs'/identity).glob('previous-*.json')
        self.assertEqual(m.load(history), run)

    def test_requeue_deploy_respects_halt_and_skips_publication(self):
        controller = self.controller()
        recipe = build_recipe_sha256()
        target = dict(self.target, approved_patch_queue_sha256='a'*64, build_recipe_sha256=recipe)
        identity = m.target_id(target)
        context = dict(target, run_id=identity, patch_queue_sha256=m.patch_digest(self.root/'source'),
                       distribution_qualification=dict(success=True, build_recipe_sha256=recipe),
                       artifact=str(self.root/'candidate'))
        controller.save(dict(id=identity, target=target, stage='deploy', state='failed',
                             context=context, publication=dict(tag='fixture')))
        controller.deploy_fn = lambda *args, **kwargs: {'status': 'committed'}
        stop = controller.root/'deployment-stopped.json'
        m.atomic_json(stop, {'id': identity})
        with patch.object(m, 'command', side_effect=self.fake_command), \
             patch.object(controller, 'maintain', return_value={}), \
             patch.object(m, 'headroom', side_effect=AssertionError('unexpected rebuild')):
            self.assertEqual(controller.run(requeue=True)['state'], 'stopped')
            stop.unlink()
            self.assertEqual(controller.run()['state'], 'stopped')
            result = controller.run(requeue=True)
        self.assertEqual((result['id'], result['state']), (identity, 'complete'))
        controller.github.publish.assert_not_called()
        controller.github.integrate.assert_not_called()

    def test_ambiguous_publication_resumes_readback_not_build(self):
        controller=self.controller()
        target=dict(self.target, approved_patch_queue_sha256=m.patch_digest(self.root/'source'), build_recipe_sha256=build_recipe_sha256())
        identity=m.target_id(target)
        run={'id':identity,'target':target,'state':'active','stage':'publish','context':{'build_recipe_sha256':build_recipe_sha256(),'distribution_qualification':{'success':True,'build_recipe_sha256':build_recipe_sha256()}},'integration':{'source_commit':'b'*40}}
        controller.save(run)
        controller.github.publish.side_effect=RuntimeError('remote outcome uncertain')
        with patch.object(m,'command',side_effect=self.fake_command):
            with self.assertRaisesRegex(RuntimeError,'uncertain'):
                controller.run()
        controller.github.integrate.assert_not_called()
        self.assertEqual(m.load(controller.root/'runs'/identity/'run.json')['stage'],'publish')
        controller.github.notify.assert_called_once()


    def test_full_success_then_noop_does_not_repeat_effects(self):
        from unittest.mock import Mock
        context={'artifact':str(self.root/'artifact'),'patchset':str(self.root/'exported'),
                 'patch_queue_sha256':m.patch_digest(self.root/'source'),'build_recipe_sha256':build_recipe_sha256(),'distribution_qualification':{'success':True,'build_recipe_sha256':build_recipe_sha256()}}
        factory=Mock()
        factory.return_value.run.return_value=context
        deploy=Mock(return_value={'status':'committed'})
        gh=self.github()
        gh.integrate.return_value={'source_commit':'b'*40}
        gh.publish.return_value={'tag':'v156-fixture'}
        controller=m.Controller(self.config,github=gh,discover_fn=lambda:dict(self.target),pipeline_factory=factory,deploy_fn=deploy)
        with patch.object(m,'command',side_effect=self.fake_command),patch.object(m,'headroom',return_value={'ready':True}):
            first=controller.run()
            second=controller.run()
        self.assertEqual(first['state'],'complete')
        self.assertEqual(second['state'],'unchanged')
        factory.return_value.run.assert_called_once()
        gh.integrate.assert_called_once()
        gh.publish.assert_called_once()
        deploy.assert_called_once()
        self.assertEqual(first['context']['patchset_repo'],context['patchset'])

    def test_cleanup_runs_after_durable_deployment_and_does_not_fail_it(self):
        from unittest.mock import Mock
        gh = self.github()
        gh.integrate.return_value = {'source_commit': 'b'*40}
        gh.publish.return_value = {'tag': 'fixture'}
        context = {'artifact': str(self.root/'artifact'), 'patchset': str(self.root/'exported'),
                   'patch_queue_sha256': m.patch_digest(self.root/'source'),'build_recipe_sha256':build_recipe_sha256(),'distribution_qualification':{'success':True,'build_recipe_sha256':build_recipe_sha256()}}
        factory = Mock()
        factory.return_value.run.return_value = context
        deploy = Mock(return_value={'status': 'committed'})
        controller = m.Controller({**self.config, 'build_profile': 'conservative'}, github=gh,
                                  discover_fn=lambda: dict(self.target),
                                  pipeline_factory=factory, deploy_fn=deploy)
        calls = []
        def cleanup():
            baseline = m.load(controller.root/'baseline.json', {})
            calls.append(baseline.get('run_id'))
            if len(calls) == 2:
                self.assertEqual(m.load(controller.root/'runs'/baseline['run_id']/'run.json')['state'], 'complete')
                raise OSError('cleanup receipt storage failure')
            return {}
        with patch.object(m, 'command', side_effect=self.fake_command), \
             patch.object(m, 'headroom', return_value={'ready': True}), \
             patch.object(controller, 'maintain', side_effect=cleanup):
            result = controller.run()
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['build_profile'], 'conservative')
        self.assertEqual(factory.call_args.args[0].jobs, 2)
        self.assertEqual(factory.call_args.args[0].command_timeout, 36 * 3600)
        self.assertFalse((controller.root/'deployment-stopped.json').exists())
        gh.notify.assert_not_called()
        deploy.assert_called_once()

    def test_preflight_failure_records_undelivered_after_prior_run(self):
        from unittest.mock import Mock
        config_path=self.root/'config.json'
        m.atomic_json(config_path,self.config)
        m.atomic_json(Path(self.config['state_dir'])/'active.json',{'id':'previous'})
        gh=self.github()
        gh.preflight.side_effect=RuntimeError('auth unavailable')
        gh.notify.side_effect=RuntimeError('auth unavailable')
        with patch.object(m,'GitHub',return_value=gh),patch.object(sys,'argv',['automation','--config',str(config_path),'run']):
            self.assertEqual(m.main(),1)
        self.assertIs(m.load(Path(self.config['state_dir'])/'last-error.json')['notification']['delivered'],False)
        gh.notify.assert_called_once()

    def test_distinct_preflight_invocations_get_distinct_slack_failure_ids(self):
        from unittest.mock import Mock
        import automation_notify
        config_path=self.root/'config.json'
        m.atomic_json(config_path,self.config)
        controller=Mock()
        controller.run.side_effect=RuntimeError('offline')
        gh=self.github()
        with patch.object(m,'Controller',return_value=controller), \
             patch.object(m,'GitHub',return_value=gh), \
             patch.object(automation_notify,'announce') as notify, \
             patch.object(sys,'argv',['automation','--config',str(config_path),'run']):
            for invocation in ('one','two'):
                with patch.dict(m.os.environ,{'INVOCATION_ID':invocation}):
                    self.assertEqual(m.main(),1)
        failures=[c.args[1] for c in notify.call_args_list if c.args[1].get('state')=='failed']
        self.assertEqual({v['id'] for v in failures},{'controller-check-one','controller-check-two'})

    def test_publication_requires_approved_remote_before_any_effect(self):
        with patch.object(m,'command',return_value='/local/clone'):
            with self.assertRaisesRegex(RuntimeError,'remote is outside'):
                m.GitHub().publish({'patchset_repo':str(self.root),'version':'156.0.8078.47','patch_queue_sha256':'c'*64,'build_recipe_sha256':build_recipe_sha256(),'distribution_qualification':{'success':True,'build_recipe_sha256':build_recipe_sha256()}},{'source_commit':'b'*40})

    def test_atomic_state_keeps_exact_values(self):
        path=self.root/'receipt.json'
        m.atomic_json(path,{'state':'active','version':'156.0.8078.47'})
        self.assertEqual(m.load(path)['version'],'156.0.8078.47')
        self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_cleanup_has_no_provider_or_notification_effects(self):
        import automation_notify
        config_path = self.root/'config.json'
        m.atomic_json(config_path, self.config)
        with patch.object(m.Controller, 'maintain', return_value={'removed': []}) as maintain, \
             patch.object(m, 'command') as command, patch.object(m.GitHub, 'preflight') as preflight, \
             patch.object(automation_notify, 'announce') as announce, \
             patch.object(sys, 'argv', ['automation', '--config', str(config_path), 'cleanup']):
            self.assertEqual(m.main(), 0)
        maintain.assert_called_once()
        command.assert_not_called()
        preflight.assert_not_called()
        announce.assert_not_called()

    def test_cleanup_failure_does_not_notify_or_requeue(self):
        import automation_notify
        config_path = self.root/'config.json'
        m.atomic_json(config_path, self.config)
        with patch.object(m.Controller, 'cleanup', side_effect=RuntimeError('probe unavailable')), \
             patch.object(m.GitHub, 'notify') as notify, \
             patch.object(automation_notify, 'announce') as announce, \
             patch.object(sys, 'argv', ['automation', '--config', str(config_path), 'cleanup']):
            self.assertEqual(m.main(), 1)
        notify.assert_not_called()
        announce.assert_not_called()

    def test_cleanup_defers_while_upgrade_lock_is_held(self):
        import fcntl
        controller = m.Controller(self.config)
        with (controller.root/'controller.lock').open('a+') as lock, \
             patch.object(controller, 'maintain') as maintain:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(controller.cleanup()['state'], 'busy')
        maintain.assert_not_called()

    def test_stable_discovery_rejects_unpinned_identity(self):
        with self.assertRaises(ValueError):
            m.discover(lambda:[{'version':'latest','hashes':{'chromium':'bad'}}])

    def test_stable_discovery_retries_transient_once(self):
        from unittest.mock import Mock
        fetch=Mock(side_effect=[TimeoutError(),[{'version':'156.0.8078.47','hashes':{'chromium':'a'*40}}]])
        self.assertEqual(m.discover(fetch)['upstream_revision'],'a'*40)
        self.assertEqual(fetch.call_count,2)

    def test_repository_scope_is_fixed(self):
        with self.assertRaises(ValueError):
            m.GitHub('somewhere/else')

if __name__=='__main__':
    unittest.main()
