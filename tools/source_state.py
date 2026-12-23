"""Which source a qualification tool ran: the commit, and whether the app's files were still that commit's.
Developers only; never part of a packaged build.

A result is only evidence for a commit when ``tree`` is ``'clean'``. An edited, new or ignored file under
spindle/ or app.py makes it ``'changed'``; ``'unknown'`` means Git could not say, and counts as changed.
Edited tools are listed too, but do not change what was tested.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

APP = ('app.py', 'spindle')


def _git(root: Path, *args) -> str:
    # No optional locks: a tool never writes to the repository, not even its index.
    done = subprocess.run(['git', '--no-optional-locks', '-c', 'core.quotepath=false', '-C', str(root), *args],
                          capture_output=True, timeout=120)
    if done.returncode:
        raise OSError(done.stderr.decode('utf-8', 'replace').strip())
    return done.stdout.decode('utf-8', 'replace')


def _changed(root: Path, *paths) -> list[str]:
    lines = _git(root, 'status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', '--ignored', '--',
                 *paths).split('\0')
    names = [line[3:] for line in lines if line]
    return sorted(n for n in names if '__pycache__' not in n.split('/') and not n.endswith('.pyc'))


def source_state(root: Path) -> dict:
    """{'commit', 'tree': 'clean' | 'changed' | 'unknown', 'changed': [...], 'tools_changed': [...]}"""
    try:
        commit = _git(root, 'rev-parse', '--verify', 'HEAD').strip()
        if not re.fullmatch(r'[0-9a-f]{40,64}', commit) or not _git(root, 'ls-files', '--', *APP):
            raise OSError('Git does not know these files.')
        changed, tools = _changed(root, *APP), _changed(root, 'tools')
    except (OSError, subprocess.SubprocessError):
        return {'commit': '', 'tree': 'unknown', 'changed': [], 'tools_changed': []}
    return {'commit': commit, 'tree': 'changed' if changed else 'clean', 'changed': changed, 'tools_changed': tools}


def still(root: Path, began: dict) -> dict:
    """``began`` when the app's files are as they were then; otherwise a changed tree, whatever it is now.
    Tools edited meanwhile are added to the list. A commit that left the app alone is only named."""
    now = source_state(root)
    ended = {**began, 'tools_changed': sorted({*began['tools_changed'], *now['tools_changed']})}
    names, moved = {*now['changed']}, now['commit'] != began['commit']
    same = now['tree'] == began['tree'] and now['changed'] == began['changed']
    if moved and now['commit'] and began['commit']:
        try:
            between = {n for n in _git(root, 'diff', '--name-only', '--no-renames', '-z', began['commit'],
                                       now['commit'], '--', *APP).split('\0') if n}
        except (OSError, subprocess.SubprocessError):
            same, between = False, set()
        names |= between
        same = same and not between
    if same:
        return {**ended, 'commit_at_the_end': now['commit']} if moved else ended
    return {**ended, 'tree': 'changed', 'changed': sorted({*began['changed'], *names}),
            'changed_while_it_ran': {'commit': now['commit'], 'tree': now['tree']}}


def judge(complete: bool, correct: bool, source: dict) -> tuple[str, int]:
    """A long run's verdict and its exit code. Only a clean tree can give the first one. A failed check
    counts whether the run finished or not: running it again would not undo what it found."""
    if not correct:
        return 'FAILED', 1
    if not complete:
        return 'INCOMPLETE', 3
    return ('CORRECT', 0) if source['tree'] == 'clean' else ('CHANGED TREE', 4)
