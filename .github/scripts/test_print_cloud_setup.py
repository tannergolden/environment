#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Tanner Golden
# SPDX-License-Identifier: MIT
"""Tests for the cloud setup printer.

WHY THIS EXISTS. The script `print-cloud-setup.py` prints is pasted into
every Claude Code cloud environment, and a session installs only what its
pins name. A pin taken from the wrong file, or from the working tree rather
than the tag, would make every session refuse the release, or install one
nobody tagged.

Every test builds a throwaway repository with a tagged release, runs the real
script as a subprocess, and asserts on what it prints. One then runs what it
printed against the release, as a session would, so the printer and the setup
script are held to the same pairing of pin and file.

Run it:

    python3 .github/scripts/test_print_cloud_setup.py
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / 'print-cloud-setup.py'
SETUP = HERE.parents[1] / 'setup' / 'claude-cloud-setup.sh'
FILES = ('install.sh', 'versions', 'requirements.txt', 'package.json', 'package-lock.json')
STAND_IN = '#!/bin/sh\nprintf "%s" "$*" > "$MARKER"\n'


class Release:
    """A throwaway repository holding the printer, the setup script and a toolchain."""

    def __init__(self) -> None:
        self.root = pathlib.Path(tempfile.mkdtemp(prefix='cloud-setup-test-'))
        self.git('init', '-q', '.')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'tag.gpgsign', 'false')
        self.write('.github/scripts/print-cloud-setup.py', SCRIPT.read_text(encoding='utf-8'))
        self.write('setup/claude-cloud-setup.sh', SETUP.read_text(encoding='utf-8'))
        for name in FILES:
            self.write(f'toolchain/{name}', f'{name} as released\n')

    def git(self, *args: str) -> None:
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def tag(self, version: str) -> None:
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'release')
        self.git('tag', version)

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, '.github/scripts/print-cloud-setup.py', *args],
                              cwd=self.root, capture_output=True, text=True, check=False)

    def serve(self, version: str) -> pathlib.Path:
        """The tag's toolchain, laid out as raw.githubusercontent.com serves it."""
        base = self.root / 'served'
        folder = base / version / 'toolchain'
        folder.mkdir(parents=True)
        for name in FILES:
            shown = subprocess.run(['git', 'show', f'refs/tags/{version}:toolchain/{name}'], cwd=self.root,
                                   check=True, capture_output=True)
            (folder / name).write_bytes(shown.stdout)
        return base

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class PrintCloudSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.release = Release()
        self.addCleanup(self.release.cleanup)

    def test_pins_every_file_to_the_tag(self) -> None:
        self.release.tag('v1.2.3')
        result = self.release.run('v1.2.3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VERSION='v1.2.3'", result.stdout)
        for name in FILES:
            self.assertIn(sha256(f'{name} as released\n'), result.stdout, name)
        self.assertNotRegex(result.stdout, r'@[A-Z0-9_]+@')

    def test_the_printed_script_installs_the_release_it_names(self) -> None:
        self.release.write('toolchain/install.sh', STAND_IN)
        self.release.tag('v1.2.3')
        printed = self.release.run('v1.2.3')
        self.assertEqual(printed.returncode, 0, printed.stderr)
        pasted = self.release.root / 'pasted.sh'
        pasted.write_text(printed.stdout, encoding='utf-8')
        marker = self.release.root / 'installer-ran'
        env = dict(os.environ, ENVIRONMENT_BASE=self.release.serve('v1.2.3').as_uri(), MARKER=str(marker))
        result = subprocess.run(['bash', str(pasted)], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists(), result.stderr)
        self.assertEqual(marker.read_text(encoding='utf-8'), '--user')

    def test_refuses_a_setup_script_with_a_pin_it_cannot_fill(self) -> None:
        setup = SETUP.read_text(encoding='utf-8') + "EXTRA='@EXTRA_SHA256@'\n"
        self.release.write('setup/claude-cloud-setup.sh', setup)
        self.release.tag('v1.2.3')
        result = self.release.run('v1.2.3')
        self.assertEqual(result.returncode, 1)
        self.assertIn('@EXTRA_SHA256@', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_reads_the_tag_not_the_working_tree(self) -> None:
        self.release.tag('v1.2.3')
        self.release.write('toolchain/install.sh', 'edited after the release\n')
        result = self.release.run('v1.2.3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(sha256('install.sh as released\n'), result.stdout)
        self.assertNotIn(sha256('edited after the release\n'), result.stdout)

    def test_refuses_a_tag_that_is_not_here(self) -> None:
        self.release.tag('v1.2.3')
        result = self.release.run('v9.9.9')
        self.assertEqual(result.returncode, 1)
        self.assertIn('there is no tag v9.9.9', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_refuses_a_release_missing_a_file(self) -> None:
        (self.release.root / 'toolchain' / 'package-lock.json').unlink()
        self.release.tag('v1.2.3')
        result = self.release.run('v1.2.3')
        self.assertEqual(result.returncode, 1)
        self.assertIn('toolchain/package-lock.json is not in v1.2.3', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_refuses_anything_but_a_version(self) -> None:
        for args in ((), ('1.2.3',), ('v1.2',), ('v1.2.3', 'v1.2.4')):
            with self.subTest(args=args):
                result = self.release.run(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn('usage:', result.stderr)

    def test_refuses_a_flag_it_does_not_know(self) -> None:
        self.release.tag('v1.2.3')
        for args in (('v1.2.3', '--hub', 'v0.1.0'), ('v1.2.3', '--intelligence', '0.1.0'),
                     ('v1.2.3', '--intelligence')):
            with self.subTest(args=args):
                result = self.release.run(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn('usage:', result.stderr)


# The hub's renderer, standing in for tannergolden/intelligence's: it prints a
# setup script that names its release, leaves a marker, and ends by exiting.
HUB_RENDERER = """import sys
assert sys.argv[1:3] == ['--setup', sys.argv[2]], sys.argv
print('#!/usr/bin/env bash')
print('# the hub setup')
print(f"HUB_VERSION='{sys.argv[2]}'")
print('printf hub > "$HUB_MARKER"')
print('exit 0')
"""


class IntelligenceHubTests(unittest.TestCase):
    """`--intelligence` appends the hub's script, printed by the hub's renderer at its tag."""

    def setUp(self) -> None:
        self.release = Release()
        self.addCleanup(self.release.cleanup)
        self.hub = pathlib.Path(tempfile.mkdtemp(prefix='cloud-setup-hub-'))
        self.addCleanup(shutil.rmtree, self.hub, True)
        for args in (('init', '-q', '.'), ('config', 'user.name', 'Test'),
                     ('config', 'user.email', 'test@example.invalid'), ('config', 'commit.gpgsign', 'false'),
                     ('config', 'tag.gpgsign', 'false')):
            subprocess.run(['git', *args], cwd=self.hub, check=True, capture_output=True)
        renderer = self.hub / '.github' / 'scripts' / 'render.py'
        renderer.parent.mkdir(parents=True)
        renderer.write_text(HUB_RENDERER, encoding='utf-8')
        for args in (('add', '-A'), ('commit', '-q', '-m', 'release'), ('tag', 'v0.9.0')):
            subprocess.run(['git', *args], cwd=self.hub, check=True, capture_output=True)

    def run_printer(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, INTELLIGENCE_REPO=self.hub.as_uri())
        return subprocess.run([sys.executable, '.github/scripts/print-cloud-setup.py', *args],
                              cwd=self.release.root, env=env, capture_output=True, text=True, check=False)

    def test_appends_the_hubs_script_after_this_one(self) -> None:
        self.release.tag('v1.2.3')
        result = self.run_printer('v1.2.3', '--intelligence', 'v0.9.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VERSION='v1.2.3'", result.stdout)
        self.assertIn("HUB_VERSION='v0.9.0'", result.stdout)
        self.assertLess(result.stdout.index("VERSION='v1.2.3'"), result.stdout.index("HUB_VERSION='v0.9.0'"))
        self.assertEqual(result.stdout.count('#!'), 1, 'one shebang for the whole paste')
        self.assertTrue(result.stdout.startswith('#!'))
        self.assertTrue(result.stdout.rstrip().endswith('exit 0'))

    def test_the_one_paste_runs_both(self) -> None:
        self.release.write('toolchain/install.sh', STAND_IN)
        self.release.tag('v1.2.3')
        printed = self.run_printer('v1.2.3', '--intelligence', 'v0.9.0')
        self.assertEqual(printed.returncode, 0, printed.stderr)
        pasted = self.release.root / 'pasted.sh'
        pasted.write_text(printed.stdout, encoding='utf-8')
        marker = self.release.root / 'installer-ran'
        hub_marker = self.release.root / 'hub-ran'
        env = dict(os.environ, ENVIRONMENT_BASE=self.release.serve('v1.2.3').as_uri(), MARKER=str(marker),
                   HUB_MARKER=str(hub_marker))
        result = subprocess.run(['bash', str(pasted)], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists(), result.stderr)
        self.assertTrue(hub_marker.exists(), result.stderr)

    def test_refuses_a_hub_tag_it_cannot_fetch(self) -> None:
        self.release.tag('v1.2.3')
        result = self.run_printer('v1.2.3', '--intelligence', 'v9.9.9')
        self.assertEqual(result.returncode, 1)
        self.assertIn('no tag v9.9.9', result.stderr)
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
