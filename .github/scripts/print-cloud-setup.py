#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Tanner Golden
# SPDX-License-Identifier: MIT
"""Print the Claude Code cloud setup script, pinned to one release.

WHY THIS EXISTS. setup/claude-cloud-setup.sh keeps placeholders where a
release's version and the SHA-256 of each file it downloads belong, so the
copy in the repository can never install something nobody pinned. This fills
them in from the release's tag, from the very files a session downloads, and
prints the script ready to paste into the cloud environment's settings.

    python3 .github/scripts/print-cloud-setup.py v1.0.0
    python3 .github/scripts/print-cloud-setup.py v1.0.0 --intelligence v0.12.0

`make cloud-setup VERSION=v1.0.0` runs the same. The tag has to be here, so
fetch it first (`git fetch --tags`). Nothing is written.

ONE PASTE FOR BOTH. The setup field also holds the intelligence hub's script,
which installs the rules for AI agents and ends by exiting, so it has to come
last. `--intelligence vX.Y.Z` (`INTELLIGENCE=vX.Y.Z` to make) appends it,
printed by the hub's own renderer from a shallow clone of that tag, so its
pins come from the hub's tag in git exactly as `make cloud-setup` there
gives them. Nothing of the hub's is copied here: one paste, in the right
order, for any pair of releases.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = 'setup/claude-cloud-setup.sh'

# Each placeholder, and the file at the tag whose SHA-256 fills it.
PINS = {
    'INSTALL_SHA256': 'toolchain/install.sh',
    'VERSIONS_SHA256': 'toolchain/versions',
    'REQUIREMENTS_SHA256': 'toolchain/requirements.txt',
    'PACKAGE_SHA256': 'toolchain/package.json',
    'LOCK_SHA256': 'toolchain/package-lock.json',
}

# The intelligence hub, cloned at the tag `--intelligence` names. INTELLIGENCE_REPO
# points it elsewhere, which is how the tests serve a hub of their own.
HUB = 'https://github.com/tannergolden/intelligence'
HUB_RENDERER = '.github/scripts/render.py'

VERSION = re.compile(r'^v[0-9]+\.[0-9]+\.[0-9]+$')
PLACEHOLDER = re.compile(r'@[A-Z0-9_]+@')


class Missing(Exception):
    """A file the setup script needs is not in the release."""


def at_tag(version: str, path: str) -> bytes:
    """The file as the tag holds it, which is what a session downloads."""
    result = subprocess.run(['git', 'show', f'refs/tags/{version}:{path}'], cwd=ROOT,
                            capture_output=True, check=False)
    if result.returncode != 0:
        raise Missing(f'{path} is not in {version}')
    return result.stdout


def hub_script(version: str) -> str:
    """The intelligence hub's setup script for `version`, as the hub's own renderer prints it."""
    url = os.environ.get('INTELLIGENCE_REPO', HUB)
    with tempfile.TemporaryDirectory(prefix='intelligence-') as clone:
        fetched = subprocess.run(['git', 'clone', '-q', '-c', 'advice.detachedHead=false', '--depth', '1',
                                  '--branch', version, url, clone],
                                 capture_output=True, text=True, check=False)
        if fetched.returncode != 0:
            raise Missing(f'the intelligence hub has no tag {version} that could be fetched')
        printed = subprocess.run([sys.executable, '-I', HUB_RENDERER, '--setup', version], cwd=clone,
                                 capture_output=True, text=True, check=False)
        if printed.returncode != 0 or not printed.stdout:
            raise Missing(f"the intelligence hub's renderer could not print {version}: {printed.stderr.strip()}")
    lines = printed.stdout.splitlines(keepends=True)
    if lines and lines[0].startswith('#!'):
        lines = lines[1:]  # one shebang for the whole paste, this repository's
    return (f"\n# --- The intelligence hub's setup, {version}: last, because it ends by exiting. ---\n"
            + ''.join(lines))


def main(argv: list[str]) -> int:
    usage = ('usage: print-cloud-setup.py vX.Y.Z [--intelligence vX.Y.Z], '
             'or make cloud-setup VERSION=vX.Y.Z [INTELLIGENCE=vX.Y.Z]')
    hub = None
    if len(argv) == 4 and argv[2] == '--intelligence' and VERSION.match(argv[3]):
        hub = argv[3]
    elif len(argv) != 2:
        print(usage, file=sys.stderr)
        return 2
    if not VERSION.match(argv[1]):
        print(usage, file=sys.stderr)
        return 2
    version = argv[1]
    known = subprocess.run(['git', 'rev-parse', '-q', '--verify', f'refs/tags/{version}'], cwd=ROOT,
                           capture_output=True, check=False)
    if known.returncode != 0:
        print(f'print-cloud-setup: there is no tag {version} here; fetch it with git fetch --tags, '
              'or cut the release first', file=sys.stderr)
        return 1
    try:
        script = at_tag(version, SCRIPT).decode('utf-8').replace('@VERSION@', version)
        for placeholder, path in PINS.items():
            script = script.replace(f'@{placeholder}@', hashlib.sha256(at_tag(version, path)).hexdigest())
    except Missing as exc:
        print(f'print-cloud-setup: {exc}, so the setup script could not be pinned to it', file=sys.stderr)
        return 1
    left = sorted(set(PLACEHOLDER.findall(script)))
    if left:
        print(f'print-cloud-setup: {SCRIPT} in {version} has placeholders this does not fill: '
              f'{", ".join(left)}', file=sys.stderr)
        return 1
    if hub:
        try:
            script += hub_script(hub)
        except Missing as exc:
            print(f'print-cloud-setup: {exc}, so nothing was printed', file=sys.stderr)
            return 1
    sys.stdout.write(script)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
