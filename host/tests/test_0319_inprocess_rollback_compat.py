"""Ticket st_mWra7 (fPlD5X, Omarchy, 0.30.55 → 0.31.8 failed at the service step, rollback_failed TypeError).

A fenced `agentj update apply` (an Agent's turn) asks the host serve to roll back (elevate.sock upgrade op `rollback`), so
update.roll_back runs INSIDE the long-running old serve, after the package on disk is already the new version. Modules
that serve had loaded stay old (auto_update, upgrade_diag); modules it imports for the first time come from the new
package (upgrade_wheels). 0.30.65 gave auto_update._private_dir a `harden_under` keyword; the new upgrade_wheels passed it
on the rollback path too → TypeError in a 0.30.47–0.30.57 serve → rollback failed, the serve stayed old on a new package
(each later lazy import mixes versions again: privacy_check_failed, AI session never confirmed ready).
Rule pinned here: what in-process rollback reaches in upgrade_wheels calls old-serve modules only with the oldest
signatures that can host it (0.30.47, the first roll_back that goes through upgrade_wheels)."""
import _hermetic  # noqa: F401
import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import auto_update, upgrade_diag, upgrade_wheels

HERE = Path(upgrade_wheels.__file__)

# auto_update / upgrade_diag as a 0.30.47 serve holds them: name → parameters (positional, then keyword-only).
LEGACY = {
    ('auto_update', '_private_dir'): ('fd',),
    ('auto_update', 'check_artifact'): ('pin',),
    ('auto_update', 'retry_limit'): ('started', 'lease_end'),
    ('upgrade_diag', 'dependency_fields'): ('res',),
    ('upgrade_diag', 'bound_evidence'): ('raw',),
    ('upgrade_diag', 'dependency_evidence'): ('raw', 'env'),
    ('upgrade_diag', 'installer_reason'): ('exc', 'stderr'),
    ('upgrade_diag', 'uv_failure_class'): ('text',),
}
# harden=True only with prepare=True, which only the new version's own process runs (never an in-process rollback).
NEW_PROCESS_ONLY = {('check_cache_dir', 'auto_update', '_private_dir', None)}   # **{'harden_under': …} only if harden


REAL_PRIVATE_DIR = auto_update._private_dir


def legacy_private_dir(fd):        # the 0.30.47–0.30.57 signature, same check
    return REAL_PRIVATE_DIR(fd)


class LegacyServeModules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = self.tmp / 'dependencies'
        self.store.mkdir(mode=0o700)

    def test_rollback_cache_check_takes_an_old_private_dir(self):
        with patch.object(auto_update, '_private_dir', legacy_private_dir):
            upgrade_wheels.check_cache_dir(self.store)            # 0.31.8: TypeError … 'harden_under'

    def test_unsafe_store_still_refused_with_an_old_private_dir(self):
        os.chmod(self.store, 0o755)
        with patch.object(auto_update, '_private_dir', legacy_private_dir):
            with self.assertRaises(ValueError) as cm:
                upgrade_wheels.check_cache_dir(self.store)
        self.assertNotIsInstance(cm.exception, TypeError)
        self.assertEqual((str(cm.exception), cm.exception.fields.get('subreason')), ('install_artifact_changed', 'unsafe_store'))

    def test_harden_still_passes_harden_under(self):
        seen = []
        real = auto_update._private_dir
        with patch.object(auto_update, '_private_dir', lambda fd, **kw: seen.append(kw) or real(fd, **kw)):
            upgrade_wheels.check_cache_dir(self.store, harden=True)
            upgrade_wheels.check_cache_dir(self.store)
        self.assertEqual([set(k) for k in seen], [{'harden_under'}, set()])

    def test_failure_classifiers_with_an_old_upgrade_diag(self):
        class Old:                                 # ≤ 0.30.52: no resolve_detail, ≤ 0.30.57: no artifact_exception_fields
            def __getattr__(self, name):
                if name in ('resolve_detail', 'artifact_exception_fields'):
                    raise AttributeError(name)
                return getattr(upgrade_diag, name)
        with patch('agentj.upgrade_diag', Old()), patch.dict('sys.modules', {'agentj.upgrade_diag': Old()}):
            self.assertIsInstance(upgrade_wheels.local_preparation_failure(OSError(2, 'x')), ValueError)
            self.assertIsInstance(upgrade_wheels.resolver_failure(b'error: something odd happened'), ValueError)
            self.assertIsInstance(upgrade_wheels._resolver_failure(b'error: unexpected argument --foo'), ValueError)


def _rollback_closure(tree):
    fns = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    seen, todo = set(), ['for_rollback']
    while todo:
        f = todo.pop()
        if f in seen or f not in fns:
            continue
        seen.add(f)
        todo += [n.id for n in ast.walk(fns[f]) if isinstance(n, ast.Name) and n.id in fns]
    return {f: fns[f] for f in seen}


class InProcessRollbackGate(unittest.TestCase):
    """Gate: every direct call from what upgrade_wheels.for_rollback reaches into an old-serve module fits LEGACY."""

    def test_rollback_path_calls_fit_the_oldest_hosting_serve(self):
        bad = []
        for fname, fn in _rollback_closure(ast.parse(HERE.read_text())).items():
            for n in ast.walk(fn):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                        and isinstance(n.func.value, ast.Name) and n.func.value.id in ('auto_update', 'upgrade_diag')):
                    continue
                key = (n.func.value.id, n.func.attr)
                params = LEGACY.get(key)
                where = f'{fname}:{n.lineno} {key[0]}.{key[1]}'
                if params is None:
                    bad.append(where + ' — not in a 0.30.47 serve; look it up with getattr and a fallback')
                    continue
                if len(n.args) > len(params):
                    bad.append(where + ' — too many positional arguments for the old signature')
                bad += [f'{where} — keyword {k.arg!r}' for k in n.keywords
                        if k.arg not in params and (fname, *key, k.arg) not in NEW_PROCESS_ONLY]
        self.assertEqual(bad, [])

    def test_closure_covers_the_rollback_entry(self):
        names = set(_rollback_closure(ast.parse(HERE.read_text())))
        self.assertLessEqual({'for_rollback', 'wheelhouse', 'check_cache_dir', 'offline_command', 'resolver_failure',
                              'local_preparation_failure'}, names)


if __name__ == '__main__':
    unittest.main()
