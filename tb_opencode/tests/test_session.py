"""Actual SDK/session/v3 broker over Unix socket. Simulate Docker CLI, with a stdio fallback if socket listen is forbidden.
No real containers, host commands from tools, profile, or inference."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
ID = 'a' * 64


def fake_docker():
    args = sys.argv[1:]
    assert args[:8] == [
        '--host',
        'unix:///nonexistent',
        'exec',
        '-i',
        '--workdir',
        '/app',
        ID,
        '/usr/bin/env',
    ]
    base = Path(os.environ['HOME']).resolve() / 'sim'

    def mapped(s):
        candidate = (base / s.lstrip('/')).resolve()
        assert candidate.is_relative_to(base)
        return str(candidate)
    start = args.index('/opt/opencode-fixture/python3')
    helper, op, *params = args[start + 1:]
    if helper.endswith('container-files.py'):
        path, *rest = params
        if op == 'move':
            rest = [mapped(rest[0])]
        os.execv(
            sys.executable,
            [sys.executable, str(HERE / 'backend/container-files.py'), op, mapped(path), *rest],
        )
    token, *rest = params
    if op == 'cancel':
        (base / token).touch()
        return
    if op == 'verify':
        return
    cwd, exe, *argv = rest
    if exe.split('/')[-1] == 'rg':
        assert exe == '/opt/opencode-fixture/rg'
        os.chdir(mapped(cwd))
        os.execv(os.environ['SIM_RG'], ['rg', *[mapped(a) if a.startswith('/') else a for a in argv]])
    # Never evaluate untrusted command text in a host shell.
    cmd = argv[-1]
    if 'sleep 40' in cmd:
        for _ in range(320):
            if (base / token).exists():
                sys.exit(137)
            time.sleep(0.05)
    if 'sleep 1' in cmd:
        time.sleep(0.35)
    if 'exit 7' in cmd:
        sys.exit(7)
    for text in ('AFTER', 'FINAL_OK', 'RECOVERED', 'BACKGROUND_OK', 'ISOLATED'):
        if text in cmd or (text == 'AFTER' and 'cat oc-' in cmd):
            print(text)
    print('simulated')


def required_executable(name):
    path = shutil.which(name)
    if path is None:
        hint = 'Install ripgrep (brew install ripgrep on macOS).' if name == 'rg' else 'Install Bun 1.4.4.'
        raise FileNotFoundError(f"Missing required executable '{name}' on PATH. {hint}")
    return os.path.abspath(path)


def session(mode, model, task, compact=False):
    bun = Path(required_executable('bun'))
    # Only the sustained tool sequence searches files. Resolve before the shim changes PATH.
    search = required_executable('rg') if mode == 'sustained' and not compact else None
    assert subprocess.check_output([bun, '--version'], text=True).strip() == '1.4.4'
    with tempfile.TemporaryDirectory(dir='/tmp') as d, tempfile.TemporaryDirectory(dir=HERE / '.local/opencode/packages/sdk/test') as entry:
        home = Path(d)
        stage = Path(entry)
        for directory in ['out', 'config', 'sim/app/drift_monitor', 'sim/app/app', 'sim/app/data']:
            (home / directory).mkdir(parents=True)
        for p in ['app', 'drift_monitor', 'data']:
            (home / 'sim/app' / p / 'sample.txt').write_text('x')
        for f in [
            'production-diagnostic.ts',
            'native-live-policy.mjs',
            'native-live-plugin.ts',
            'unattended.ts',
            'broker-client.mjs',
        ]:
            shutil.copy(HERE / ('backend' if f == 'broker-client.mjs' else 'native') / f, stage / f)
        shutil.copy(HERE / 'backend/harbor-driver.mjs', stage)
        code = (HERE / 'native/native-live-session.ts').read_text().replace('/opt/parity/', './').replace(
            "'/out'",
            repr(d + '/out'),
        ).replace(
            '/run/opencode-broker/',
            d + '/',
        ).replace(
            '/native-profile/config/opencode',
            d + '/config',
        ).replace("'../src/", "'../../src/")
        if compact:
            # Invoke the official manual compaction API only in this isolated test.
            code = code.replace('  if (pendingInteraction) stop', """  yield* sdk.session.compact({sessionID:root})
  yield* sdk.experimental.session.wait({sessionID:root})
  if (pendingInteraction) stop""")
            stub = stage / 'production-diagnostic.ts'
            stub.write_text(stub.read_text().replace(
                'const steps = scenario(mode, task)',
                'const steps=[]',
            ).replace(
                "body.reasoning?.effort !== 'high' || count > steps.length",
                'count>2',
            ).replace('Diagnostic complete', '## Objective\\n- Summary of the test'))
        (stage / 'test.ts').write_text(code)
        shim = home / 'docker'
        shim.write_text('#!' + sys.executable + '\nimport runpy,os,sys\nsys.stderr=open(os.environ["HOME"]+"/shim.log","a")\nrunpy.run_path(' + repr(str(Path(__file__).resolve())) + ')["fake_docker"]()\n')
        shim.chmod(0o700)
        env = dict(
            PATH=d + ':' + str(bun.parent) + ':/usr/bin:/bin',
            HOME=d,
            DOCKER_HOST='unix:///nonexistent',
            OPENCODE_BROKER_KEY='b' * 64,
            OPENCODE_ACTIVE_SECONDS='12' if mode == 'budget' else '90',
            OPENCODE_DIAGNOSTIC=mode,
            OPENCODE_DIAGNOSTIC_TASK=task,
            OPENCODE_TASK_INSTRUCTION='Exercise the deterministic workspace.',
            OPENCODE_LIVE_APPROVED='no',
            OPENCODE_AUTH_ONLY='0',
            XDG_DATA_HOME=d + '/data',
            XDG_CONFIG_HOME=d + '/config',
            XDG_CACHE_HOME=d + '/cache',
            XDG_STATE_HOME=d + '/state',
        )
        if search is not None:
            env['SIM_RG'] = search
        sock = home / 'control.sock'
        with (home / 'broker.log').open('wb') as output:
            broker = subprocess.Popen(
                [bun, HERE / 'backend/execution-broker.mjs', ID, sock],
                env=env,
                stdout=output,
                stderr=output,
            )
            try:
                for _ in range(100):
                    if sock.exists() or broker.poll() is not None:
                        break
                    time.sleep(0.02)
                if not sock.exists():
                    assert 'EPERM' in (home / 'broker.log').read_text(), (home / 'broker.log').read_text()[-400:]
                    print('Unix socket unavailable; testing broker command validation via stdio')
                    # Same validated argv, no HTTP channel in restricted shells.
                    (stage / 'broker-client.mjs').write_text("\nimport {dockerCommand} from '" + str(HERE) + """/backend/execution-broker.mjs'
if(process.argv[2].endsWith('outage.sock'))process.exit(125)
const args=dockerCommand('""" + ID + "',JSON.parse(Buffer.from(process.argv[3],'base64url')))\nconst child=Bun.spawn(['" + str(shim) + "','--host','unix:///nonexistent',...args],{\n  stdin:'inherit',stdout:'inherit',stderr:'inherit',env:" + json.dumps(env) + '})\nprocess.exit(await child.exited)\n')
                proc = subprocess.run(
                    [bun, stage / 'test.ts', ID, model],
                    env=env,
                    timeout=100,
                    capture_output=True,
                )
            finally:
                broker.terminate()
                broker.wait()

        def rows(name):
            f = home / 'out' / (name + '.jsonl')
            return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        terminal = rows('controller-result')
        events = rows('native-events')
        tools = [(x['data']['id'], x['type']) for x in events if x['type'] in (
            'session.tool.success',
            'session.tool.failed',
        )]
        print(
            mode,
            model,
            terminal,
            len(rows('scripted')),
            len(tools),
            [x['decision'] for x in rows('interactions')],
            flush=True,
        )
        if not terminal or (mode == 'sustained' and terminal[-1]['status'] != 'completed'):
            print(
                'phases',
                rows('infrastructure'),
                [x['type'] for x in events[-6:]],
                (home / 'broker.log').read_text()[-280:],
            )
            print([l[:160] for l in proc.stderr.decode().splitlines() if 'error:' in l.lower()][:3])
        return (terminal, tools, rows('interactions'), rows('provider-usage'), rows('inference'), events)


class TestEmbedded(unittest.TestCase):

    def test_missing_ripgrep_fails_before_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'bun').symlink_to(sys.executable)
            with patch.dict(os.environ, {'PATH': directory}), patch.object(subprocess, 'Popen') as launch:
                with self.assertRaisesRegex(FileNotFoundError, "required executable 'rg'.*ripgrep"):
                    session('sustained', 'gpt-6-sol', 'embedding-drift-monitor')
                launch.assert_not_called()

    def test_sustained(self):
        for model, task in [
            ('gpt-6-sol', 'embedding-drift-monitor'),
            ('gpt-6.2-sol', 'session-window-debug'),
        ]:
            terminal, tools, interactions, usage, ledger, events = session('sustained', model, task)
            self.assertEqual(terminal[-1]['termination'], 'stop')
            self.assertEqual([x['decision'] for x in interactions], ['cancel', 'reject'])
            self.assertEqual(len([x for x in ledger if x['event'] == 'http.dispatch']), 20)
            self.assertEqual(len(usage), 20)
            root = [r for r in ledger if r['event'] == 'http.dispatch']
            self.assertEqual(len(set((x['dispatchID'] for x in usage))), 20)
            self.assertTrue(all(((
                r['tools_sha256']
                and {'read', 'shell', 'glob', 'patch', 'grep', 'question'} <= set(r['toolNames'])
            ) for r in root)))
            self.assertTrue(all((r['wireEffort'] == 'high' and r['model'] == model for r in root)))
            self.assertEqual(sum((e['type'] == 'session.step.ended' for e in events)), 20)
            self.assertEqual(len(tools), 23)
            self.assertEqual(
                [i for i, t in tools if t.endswith('failed')],
                ['diag-10-0', 'diag-13-0', 'diag-14-0'],
            )

    def test_compaction(self):
        terminal, _, _, usage, ledger, events = session(
            'sustained',
            'gpt-6-sol',
            'embedding-drift-monitor',
            compact=True,
        )
        sent = [r for r in ledger if r['event'] == 'http.dispatch']
        self.assertEqual([r['kind'] for r in sent], ['primary', 'compaction'])
        self.assertFalse(sent[-1]['primary'])
        self.assertEqual(len(usage), 2)
        self.assertEqual(terminal[-1]['termination'], 'stop')

    def test_stops(self):
        for mode, reason in [
            ('quota', 'quota_exhausted'),
            ('transport', 'execution_transport_failure'),
            ('budget', 'execution_budget_exhausted'),
        ]:
            with self.subTest(mode=mode):
                terminal, _, _, _, ledger, _ = session(mode, 'gpt-6-sol', 'embedding-drift-monitor')
                self.assertEqual(terminal[-1]['termination'], reason)
                self.assertLessEqual(len([x for x in ledger if x['event'] == 'http.dispatch']), 1)
if __name__ == '__main__':
    unittest.main()
