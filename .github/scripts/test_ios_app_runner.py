from pathlib import Path
import os
import re
import subprocess
import textwrap
import unittest


class AppRunnerTests(unittest.TestCase):
    workflow = (Path(__file__).resolve().parents[1] / 'workflows/ios-app.yml').read_text()

    def test_standard_images_only(self):
        self.assertIn('default: macos-26\n', self.workflow)
        self.assertIn('options: [macos-26, macos-26-intel]', self.workflow)
        # An API dispatch must never supply the runs-on label directly.
        self.assertIn("runs-on: ${{ inputs.macos == 'macos-26-intel' && 'macos-26-intel' || 'macos-26' }}",
                      self.workflow)

    def test_runner_guard_before_checkout(self):
        preamble = self.workflow.split('- uses: actions/checkout@', 1)[0]
        self.assertIn('IMAGE: ${{ inputs.macos }}', preamble)
        self.assertIn('BUILD_IPA: ${{ inputs.ipa }}', preamble)
        guard = textwrap.dedent(preamble.split('run: |\n', 1)[1])
        for image, ipa, valid in [('macos-26', 'false', True), ('macos-26', 'true', True),
                                  ('macos-26-intel', 'false', True), ('macos-26-intel', 'true', False),
                                  ('macos-26-large', 'false', False), ('self-hosted', 'false', False)]:
            with self.subTest(image=image, ipa=ipa):
                run = subprocess.run(['bash', '-ec', guard], capture_output=True,
                                     env=dict(os.environ, IMAGE=image, BUILD_IPA=ipa))
                self.assertEqual(run.returncode == 0, valid)

    def test_ipa_steps_require_original_image(self):
        guards = re.findall(r'if: .*inputs\.ipa.*', self.workflow)
        self.assertEqual(guards, ["if: ${{ inputs.ipa && inputs.macos == 'macos-26' }}"] * 3)
