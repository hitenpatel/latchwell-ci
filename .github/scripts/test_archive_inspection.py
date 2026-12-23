import os
from pathlib import Path
import subprocess
import textwrap
import unittest


class ArchiveInspection(unittest.TestCase):
    workflow = (Path(__file__).resolve().parents[1] / 'workflows/testflight.yml').read_text()

    def test_runner_is_a_boolean_opt_in_for_inspection_only(self):
        start = self.workflow.split('- uses: actions/checkout@', 1)[0]
        self.assertIn('inspect_intel:', start)
        self.assertIn("runs-on: ${{ inputs.inspect_intel && 'macos-26-intel' || 'macos-26' }}", start)
        self.assertIn('INTEL: ${{ inputs.inspect_intel }}', start)
        guard = textwrap.dedent(start.split('run: |\n', 1)[1])
        for mode, intel, accepted in [('INSPECT', 'true', True), ('INSPECT', 'false', True),
                                      ('UPLOAD', 'false', True), ('UPLOAD', 'true', False),
                                      ('upload', 'false', False), ('', 'true', False)]:
            with self.subTest(mode=mode, intel=intel):
                status = subprocess.run(['bash', '-ec', guard], capture_output=True,
                                        env=dict(os.environ, CONFIRM=mode, INTEL=intel))
                self.assertEqual(status.returncode == 0, accepted)

    def test_inspection_checks_local_export_before_export_command(self):
        step = self.workflow.split('      - name: Archive and upload')[1]
        before, after = step.split('xcodebuild -exportArchive')
        self.assertIn('Set :destination export', before)
        self.assertIn('Print :destination', before)
        self.assertIn('= export ] || exit 1', before)
        self.assertIn('if [ "$CONFIRM" = INSPECT ]', after)
        self.assertLess(after.index('exit 0'), after.index('uploaded build'))
