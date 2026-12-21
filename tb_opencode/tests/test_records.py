"""Portable reproductions of the observed failure shapes, with no private logs."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import protocol
import run
from gate import evidence_checks, sha, validate_report
from metrics import normalize


class AttemptTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)
        self.manifest = json.loads((protocol.ROOT / 'protocol.json').read_text())
        self.cells = self.manifest['cells']
        self.attempt = self.output / '0000/attempt-0001'
        self.trial = self.attempt / 'harbor/job/trial'
        self.agent = self.trial / 'agent'
        self.agent.mkdir(parents=True)
        self.write(
            self.attempt / 'manifest.json',
            {**self.manifest, **self.cells[0], 'launcher': protocol.LAUNCHER, 'variant': 'high', 'freeze_sha256': sha(protocol.ROOT / 'release.json')},
        )
        self.result = {'reward_valid': True, 'verifier_result': {'rewards': {'reward': 0.0}}}
        self.write(self.trial / 'result.json', self.result)
        self.write(
            'controller-isolation.json',
            {
                'network': 'bridge',
                'docker_socket': False,
                'profile_scope': 'trusted native process only',
                'task_network': 'none',
            },
        )
        self.write('controller-identities.json', {'task': 'a' * 64})
        self.write('container-resolution.json', {'running': True, 'container_id': 'a' * 64})
        self.write('controller-cleanup.json', {'all_removed': True})
        self.write('authentication.jsonl', {'methodID': 'chatgpt-token-sharing'})
        self.write('session-startup.jsonl', {'event': 'prior_session_recovery_disabled'})
        self.write(
            'controller-result.jsonl',
            {'phase': 'task_execution', 'status': 'completed', 'termination': 'stop'},
        )
        for name in ('broker.log', 'task-dependencies.txt'):
            (self.agent / name).touch()
        self.primary = {
            'event': 'http.dispatch',
            'primary': True,
            'dispatchID': 1,
            'path': '/v1/responses',
            'model': self.cells[0]['model'],
            'wireEffort': 'high',
        }
        self.write('inference.jsonl', self.primary)

    def write(self, path, *rows):
        (self.agent / path).write_text(''.join((json.dumps(row) + '\n' for row in rows)))

    def test_zero_survives_checkpoint_loss(self):
        metrics = normalize(self.attempt)
        self.assertTrue(metrics['official'])
        self.assertEqual(metrics['reward'], 0)
        self.assertIsNone(metrics['observed_provider_model'])
        self.assertIsNone(metrics['observed_provider_effort'])
        self.assertEqual(run.scheduled(self.manifest, self.output), self.cells[1:])
        run.recover_checkpoints(self.manifest, self.output)
        complete = self.attempt.parent / 'complete.json'
        self.assertEqual(json.loads(complete.read_text())['reward'], 0)
        self.write(complete, {'attempt': self.attempt.name, 'reward': 1, 'status': 'completed'})
        with self.assertRaisesRegex(RuntimeError, 'Checkpoint mismatch'):
            run.scheduled(self.manifest, self.output)

    def test_quota_retains_partial_usage_and_only_retries_pending(self):
        self.write(
            'inference.jsonl',
            self.primary,
            dict(self.primary, dispatchID=2, primary=False, kind='compaction'),
        )
        self.write(
            'provider-usage.jsonl',
            {'dispatchID': 1, 'usage': {'input_tokens': 150, 'output_tokens': 20}},
        )
        self.write('quota.jsonl', {'status': 429, 'quota': {'x-ratelimit-reset-tokens': '20s'}})
        self.write(
            'infrastructure.jsonl',
            {'phase': 'task_execution', 'reason': 'quota_exhausted'},
            {'reason': 'native_session_failed'},
        )
        self.write(
            'controller-result.jsonl',
            {'status': 'infrastructure_interruption', 'termination': 'quota_exhausted'},
        )
        self.write(
            self.trial / 'result.json',
            dict(self.result, exception_info={'exception_type': 'RuntimeError'}),
        )
        metrics = normalize(self.attempt)
        self.assertEqual(metrics['termination_class'], 'provider_quota')
        self.assertEqual(metrics['classification'], 'quota')
        self.assertFalse(metrics['official'])
        self.assertIsNone(metrics['reward'])
        self.assertEqual(metrics['verifier_reward_raw'], 0)
        self.assertEqual(metrics['auxiliary_dispatches'], 1)
        self.assertEqual(metrics['provider_token_totals']['input'], 150)
        self.assertIsNone(metrics['total_tokens'])
        self.assertEqual(metrics['quota_observations'][0]['quota']['x-ratelimit-reset-tokens'], '20s')
        self.assertEqual(run.scheduled(self.manifest, self.output), self.cells)

    def test_provider_totals_include_auxiliary_and_reasoning_once(self):
        self.write('inference.jsonl', self.primary, dict(self.primary, primary=False, dispatchID=2))
        self.write(
            'provider-usage.jsonl',
            *[{
                'dispatchID': i,
                'usage': {
                    'input_tokens': 100,
                    'input_tokens_details': {'cached_tokens': 30, 'cache_write_tokens': 5},
                    'output_tokens': 20,
                    'output_tokens_details': {'reasoning_tokens': 8},
                },
            } for i in (1, 2)],
        )
        result = normalize(self.attempt)
        self.assertTrue(result['all_dispatch_usage_complete'])
        for key, expected in {
            'total_tokens': 240,
            'uncached_input': 130,
            'cache_read': 60,
            'cache_write': 10,
            'native_output': 24,
            'reasoning_tok': 16,
        }.items():
            self.assertEqual(result[key], expected)

    def test_budget_only_eligible_without_earlier_failure(self):
        self.write(
            'controller-result.jsonl',
            {
                'phase': 'task_execution',
                'status': 'budget_exhausted',
                'termination': 'execution_budget_exhausted',
            },
        )
        self.assertTrue(normalize(self.attempt)['official'])
        self.write('infrastructure.jsonl', {'reason': 'execution_transport_failure'})
        self.assertFalse(normalize(self.attempt)['official'])

    def test_transport_interruption_never_becomes_a_zero(self):
        self.write(
            'controller-result.jsonl',
            {
                'status': 'infrastructure_interruption',
                'phase': 'task_execution',
                'termination': 'execution_transport_failure',
            },
        )
        self.write(
            'infrastructure.jsonl',
            {'phase': 'task_execution', 'reason': 'execution_transport_failure'},
        )
        self.write('inference.jsonl', *[dict(self.primary, dispatchID=i) for i in range(17)])
        steps = []
        for i in range(16):
            for kind in ('step_start', 'step_finish'):
                steps.append({
                    'type': kind,
                    'sessionID': 'synthetic',
                    'part': {
                        'messageID': str(i),
                        'tokens': {
                            'input': 4,
                            'cache': {'read': 1, 'write': 0},
                            'output': 3,
                            'reasoning': 2,
                        },
                    },
                })
        self.write('events.jsonl', *steps)
        metrics = normalize(self.attempt)
        self.assertEqual(metrics['termination_class'], 'transport')
        self.assertEqual(metrics['calls'], 16)
        self.assertEqual(metrics['primary_dispatches'], 17)
        self.assertEqual(metrics['root_step_usage']['total_tokens'], 160)
        self.assertIsNone(metrics['total_tokens'])
        self.assertFalse(metrics['official'])

    def test_missing_startup_or_interruption_or_script_never_scores(self):
        for path in (
            self.agent / 'scripted.jsonl',
            self.attempt / 'interruption.json',
            self.agent / 'session-startup.jsonl',
        ):
            self.write(path, {'category': 'user_interruption'})
            self.assertFalse(normalize(self.attempt)['official'])
            path.unlink()

    def test_agent_exception_is_not_a_model_failure(self):
        self.write(
            self.trial / 'result.json',
            dict(
                self.result,
                exception_info={
                    'exception_type': 'AttributeError',
                    'exception_message': 'missing _find_container_id',
                },
            ),
        )
        metrics = normalize(self.attempt)
        self.assertFalse(metrics['official'])
        self.assertIsNone(metrics['reward'])

    def test_manifest_and_gate_reject_stale_or_missing_evidence(self):
        self.assertFalse(any(evidence_checks(self.output, self.cells[0]).values()))
        stale = self.output / 'preflight-result.json'
        self.write(stale, {'status': 'PASS', 'binding': {}})
        with self.assertRaises(RuntimeError):
            validate_report(stale, {'launcher': 'different'}, self.manifest)
        self.write(
            self.output / 'release.json',
            {'launcher': protocol.LAUNCHER, 'sha256': {stale.name: '0' * 64}},
        )
        with patch.object(protocol, 'ROOT', self.output), self.assertRaisesRegex(
            RuntimeError,
            'freeze mismatch',
        ):
            protocol.verify_release()
