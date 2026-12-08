"""Run a guarded private payload switch with the real browser fixture's systemd Host."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from local_install import Backend, Installer, manifest, restart_gate
from test_protocol_compatibility import receipt


ROOT = Path(os.environ['AGENTJ_RESTART_TEST_ROOT'])
SERVICE = os.environ['AGENTJ_SERVICE_NAME']
assert SERVICE == 'agentj-restart-' + ROOT.name.split('-')[-1]
QUEUE = SERVICE + '-gray-fixture'
STORE = ROOT / 'gray-store'
FIXTURE = ROOT / 'gray-fixture'
IDLE_SECONDS = 12


class IsolatedGrayBackend(Backend):
    """The actual restart/readiness/health logic controls the disposable real unit."""

    def __init__(self):
        super().__init__(service=SERVICE + '.service', state=ROOT / 'state')

    def installed_root(self):
        return Path((FIXTURE / 'selected').read_text())

    def build(self, source, release):
        site_packages = release / 'venv/lib/python3.13/site-packages'
        shutil.copytree(source, site_packages)
        launcher = release / 'venv/bin/agentj'
        launcher.parent.mkdir()
        launcher.touch()
        return launcher

    def smoke(self, executable, release):
        assert (release / 'source/agentj/payload-test.py').read_text() == 'candidate\n'

    def snapshot(self, release):
        return {'selected': str(self.installed_root())}

    def activate(self, executable):
        site = executable.parent.parent / 'lib/python3.13/site-packages'
        (FIXTURE / 'selected').write_text(str(site))

    def restore(self, release, snapshot):
        (FIXTURE / 'selected').write_text(snapshot['selected'])

    def start_queue(self):
        keys = ('AGENTJ_RESTART_TEST_ROOT', 'AGENTJ_SERVICE_NAME', 'PYTHONPATH', 'HOME', 'PYTHONDONTWRITEBYTECODE')
        subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + QUEUE,
                        '--property=StartLimitIntervalSec=0',
                        '--on-active=1s', '--on-unit-inactive=1s', '--timer-property=AccuracySec=100ms',
                        *(f'--setenv={key}={os.environ[key]}' for key in keys), sys.executable, __file__, 'retry'],
                       check=True, timeout=15)

    def stop_queue(self):
        subprocess.run(['systemctl', '--user', 'stop', QUEUE + '.timer'], check=True, timeout=15)


def run(action):
    if action == 'cleanup':
        subprocess.run(['systemctl', '--user', 'stop', QUEUE + '.timer', QUEUE + '.service'],
                       capture_output=True, timeout=15)
        return
    gate = restart_gate()
    gate.GRAY_IDLE = IDLE_SECONDS
    gate.gray_night = lambda state, now: False
    installer = Installer(STORE, IsolatedGrayBackend(), window=.3, interval=.3, debounce=0)
    if action == 'retry':
        outcome = installer.resume_queue()
    else:
        installed = FIXTURE / 'baseline'
        candidate = FIXTURE / 'candidate'
        for tree, value in ((installed, 'baseline\n'), (candidate, 'candidate\n')):
            (tree / 'agentj').mkdir(parents=True)
            (tree / 'agentj/payload-test.py').write_text(value)
        package = Path(__file__).resolve().parents[1] / 'agentj'
        for name in ('restart_gate.py', 'shared_pty.py', 'shared.py', 'serve.py'):
            shutil.copyfile(package / name, candidate / 'agentj' / name)
        (candidate / 'pyproject.toml').write_text('[project]\nname="gray-systemd-fixture"\nversion="1.0"\n')
        (FIXTURE / 'selected').write_text(str(installed))
        before, after = manifest(installed), manifest(candidate)
        path = 'agentj/payload-test.py'
        withdrawals = {path: {'sha256': before[path], 'new_sha256': after[path], 'reason': 'isolated payload switch'}}
        proof = receipt(FIXTURE / 'compat', before, after)
        outcome = installer.run([candidate], 'isolated-gray-systemd', withdrawals=withdrawals, protocol_evidence=proof)
    print(json.dumps(outcome, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
