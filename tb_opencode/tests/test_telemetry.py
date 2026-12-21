import json
import unittest

from telemetry import parse


def stream(reasoning=0):

    def event(kind, timestamp, **part):
        return json.dumps(dict(type=kind, timestamp=timestamp, sessionID='fixture', part=part))
    return [
        event('step_start', 1000, messageID='a'),
        event('tool_use', 1100, id='t', tool='shell', state={'status': 'completed'}),
        event(
            'step_finish',
            2000,
            messageID='a',
            reason='stop',
            cost=0,
            tokens=dict(input=3, output=7, reasoning=reasoning, cache=dict(read=20, write=2)),
        ),
    ]


class TelemetryTests(unittest.TestCase):

    def test_separate_cache_buckets(self):
        result = parse(stream(), 'gpt-6-sol', 'high')
        self.assertEqual((result['in_tok'], result['out_tok'], result['calls']), (25, 7, 1))
        self.assertEqual((result['shell_actions'], result['event_span_seconds']), (1, 1))
        self.assertIsNone(result['observed_provider_model'])
        self.assertIsNone(result['active_seconds'])

    def test_nonzero_reasoning_is_separate_native_output(self):
        result = parse(stream(reasoning=4), 'gpt-6.2-sol', 'high')
        self.assertEqual(result['out_tok'], 11)
        self.assertEqual(result['total_tokens'], 36)
        self.assertEqual(result['steps'][0]['raw_native_usage']['reasoning'], 4)
        self.assertEqual((result['native_output'], result['reasoning_tok']), (7, 4))

    def test_interrupted_step_is_not_completed(self):
        result = parse(stream()[:-1], 'gpt-6-sol', 'high')
        self.assertEqual(result['unfinished_steps'], 1)
        self.assertIsNone(result['stop'])
        self.assertIsNone(result['in_tok'])

    def test_duplicate_finish_is_rejected(self):
        rows = stream()
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            parse(rows + rows[-1:], 'gpt-6-sol', 'high')
