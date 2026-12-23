from pathlib import Path
import os
import subprocess
import tempfile
import unittest


class MaestroSelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'maestro'
        self.source.mkdir()
        for name in ('01_onboarding', '14_exit_copy_surfaces', '14_pairing_paywall_upgrade'):
            (self.source / (name + '.yaml')).write_text(name)

    def select(self, names):
        return subprocess.run(
            ['python3', '-I', str(Path(__file__).with_name('maestro_selection.py'))],
            env=dict(os.environ, RUNNER_TEMP=str(self.root), MAESTRO_FLOWS=names),
            cwd=self.root, capture_output=True, text=True,
        )

    def test_empty_selection_keeps_whole_directory(self):
        result = self.select('')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'maestro')

    def test_linked_directory_is_rejected(self):
        moved = self.source.rename(self.root / 'moved')
        self.source.symlink_to(moved, target_is_directory=True)
        self.assertNotEqual(self.select('01_onboarding').returncode, 0)

    def test_selects_only_requested_files_with_shared_number(self):
        names = ['14_exit_copy_surfaces', '14_pairing_paywall_upgrade']
        result = self.select(','.join(names))
        self.assertEqual(result.returncode, 0, result.stderr)
        output = Path(result.stdout.strip())
        self.assertEqual(sorted(p.read_text() for p in output.iterdir()), names)
        self.assertEqual(len(list(self.source.iterdir())), 3)

    def test_invalid_selection_never_falls_back_to_full_suite(self):
        (self.source / '02_link.yaml').symlink_to('01_onboarding.yaml')
        for names in (' ', '01_onboarding,', '../01_onboarding', '*', '01_onboarding,99_missing',
                      '01_onboarding,01_onboarding', '02_link', '01_onboarding;exit 0'):
            with self.subTest(names=names):
                result = self.select(names)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout)
