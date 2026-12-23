import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import automation as m
from automation_pipeline import build_recipe_sha256


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.asset = Path(tmp.name) / 'manifest.json'
        self.asset.write_text('{}')
        recipe = build_recipe_sha256()
        self.ctx = dict(version='159.0.8154.112', patch_queue_sha256='c'*64,
                        build_recipe_sha256=recipe, patchset_repo=str(Path(tmp.name) / 'source'),
                        distribution_qualification=dict(success=True, build_recipe_sha256=recipe),
                        packages=[str(self.asset)], package_sha256={str(self.asset): m.digest(self.asset)})
        self.tag = f'v159.0.8154.112-chromiumq.{"c"*12}.build.{recipe[:12]}'
        self.github = m.GitHub()
        self.draft = dict(id=41, tag_name=self.tag, assets=[], draft=True, prerelease=False,
                          html_url='https://example.invalid/41')
        self.uploaded = dict(self.draft, assets=[dict(name=self.asset.name,
                             digest='sha256:' + m.digest(self.asset))])
        self.public = dict(self.uploaded, draft=False)

        self.writes = self.enterContext(patch.object(self.github, 'gh'))
        self.reads = self.enterContext(patch.object(self.github, 'api'))
        self.sleep = self.enterContext(patch.object(m.time, 'sleep'))
        self.enterContext(patch.object(m, 'command', side_effect=[
            f'https://github.com/{m.REPOSITORY}.git', 'b'*40 + ' refs/tags/' + self.tag]))

    def publish(self, *responses):
        self.reads.side_effect = responses
        return self.github.publish(self.ctx, {'source_commit': 'b'*40})

    def operations(self):
        return [c.args[1] for c in self.writes.call_args_list]

    def test_stale_list_after_creation(self):
        result = self.publish([], [], [self.draft], self.uploaded, self.public)
        self.assertEqual(result['tag'], self.tag)
        self.assertEqual(self.operations(), ['create', 'upload', 'edit'])
        self.sleep.assert_called_once_with(1)

    def test_invisible_draft_stops_with_context(self):
        with self.assertRaisesRegex(RuntimeError, 'draft creation.*5 reads'):
            self.publish(*([[]] * 6))
        self.assertEqual(self.operations(), ['create'])

    def test_delayed_digest_and_public_state_only_repeat_reads(self):
        pending = dict(self.uploaded, assets=[dict(name=self.asset.name, digest=None)])
        self.publish([self.draft], self.draft, pending, self.uploaded, self.uploaded, self.public)
        self.assertEqual(self.operations(), ['upload', 'edit'])
        for call in self.reads.call_args_list[1:]:
            self.assertEqual(call.args, ('releases/41',))

    def test_incomplete_upload_never_promoted(self):
        with self.assertRaisesRegex(RuntimeError, 'asset upload'):
            self.publish([self.draft], *([self.draft] * 5))
        self.assertEqual(self.operations(), ['upload'])

    def test_changed_release_never_promoted(self):
        with self.assertRaisesRegex(RuntimeError, 'identity changed'):
            self.publish([self.uploaded], dict(self.uploaded, id=42))
        self.assertEqual(self.operations(), [])

    def test_conflicting_digest_never_promoted(self):
        conflict = dict(self.uploaded, assets=[dict(name=self.asset.name, digest='sha256:wrong')])
        with self.assertRaisesRegex(RuntimeError, 'digest mismatch'):
            self.publish([self.draft], conflict)
        self.assertEqual(self.operations(), ['upload'])

    def test_public_release_is_read_only(self):
        self.publish([self.public], self.public)
        self.assertEqual(self.operations(), [])

    def test_quarantine_is_preserved(self):
        with self.assertRaisesRegex(RuntimeError, 'prerelease'):
            self.publish([dict(self.public, prerelease=True)])
        self.assertEqual(self.operations(), [])

    def test_failed_read_is_not_absence(self):
        with self.assertRaisesRegex(RuntimeError, 'auth'):
            self.publish(RuntimeError('auth'))
        self.assertEqual(self.operations(), [])

    def test_no_writes_before_checking_all_collisions(self):
        other = self.asset.with_name('other')
        other.write_text('data')
        self.ctx['packages'].insert(0, str(other))
        self.ctx['package_sha256'][str(other)] = m.digest(other)
        conflict = dict(self.draft, assets=[dict(name=self.asset.name, digest='sha256:wrong')])
        with self.assertRaisesRegex(RuntimeError, 'no overwrite'):
            self.publish([conflict])
        self.assertEqual(self.operations(), [])

    def test_publication_timeout_does_not_repeat_edit(self):
        with self.assertRaisesRegex(RuntimeError, 'after publication'):
            self.publish([self.uploaded], *([self.uploaded] * 6))
        self.assertEqual(self.operations(), ['edit'])
