import unittest
from unittest.mock import Mock

from agent import resolve_docker_endpoint


class DockerEndpointTests(unittest.TestCase):

    def test_active_nondefault_context(self):
        parent = {'HOME': '/parent', 'DOCKER_CONFIG': '/custom'}
        command = Mock(side_effect=['desktop-test\n', 'unix:///tmp/custom.sock\n'])
        self.assertEqual(resolve_docker_endpoint(parent, command), 'unix:///tmp/custom.sock')
        self.assertEqual(command.call_args_list[0].args[0], ['docker', 'context', 'show'])
        self.assertEqual(command.call_args_list[1].args[0][-1], 'desktop-test')
        self.assertEqual(command.call_args_list[1].kwargs['env'], parent)

    def test_explicit_context_wins_over_host(self):
        command = Mock(return_value='unix:///tmp/context.sock\n')
        self.assertEqual(
            resolve_docker_endpoint(
                {'DOCKER_CONTEXT': 'override', 'DOCKER_HOST': 'unix:///tmp/host.sock'},
                command,
            ),
            'unix:///tmp/context.sock',
        )
        self.assertEqual(command.call_args.args[0][-1], 'override')

    def test_explicit_host_does_not_read_context(self):
        command = Mock()
        self.assertEqual(
            resolve_docker_endpoint({'DOCKER_HOST': 'unix:///tmp/host.sock'}, command),
            'unix:///tmp/host.sock',
        )
        command.assert_not_called()
