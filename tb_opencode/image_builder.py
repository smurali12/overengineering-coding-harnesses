"""Build a disposable Linux controller from the pinned Git archive."""

import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from protocol import ROOT

PIN = 'd98c6c183c72d0f9aa66108721b2a27c04936df2'


@contextmanager
def controller_image(output):
    image = f'opencode-parity-{uuid4().hex}:stock'
    try:
        with tempfile.TemporaryDirectory(prefix='native-live-build-') as directory:
            stage = Path(directory)
            with (stage / 'source.tar').open('wb') as archive:
                subprocess.run(
                    ['git', '-C', str(ROOT / '.local/opencode'), 'archive', PIN],
                    check=True,
                    stdout=archive,
                )
            for name in (
                'harbor-driver.mjs',
                'broker-client.mjs',
                'execution-broker.mjs',
                'native-live-session.ts',
                'native-live-plugin.ts',
                'native-live-entry.sh',
                'native-live-policy.mjs',
                'production-diagnostic.ts',
                'unattended.ts',
            ):
                source = 'backend' if name in (
                    'harbor-driver.mjs',
                    'execution-broker.mjs',
                    'broker-client.mjs',
                ) else 'native'
                shutil.copy2(ROOT / source / name, stage / name)
            shutil.copy2(ROOT / 'backend/rg', stage / 'rg')
            (stage / 'Dockerfile').write_text('\n'.join([
                'FROM oven/bun:1.4.4 AS bun',
                'FROM docker:29.10.1-cli AS dockercli',
                (ROOT / 'native/Dockerfile.base').read_text(),
                'COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun',
                'COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker',
                'WORKDIR /opt/opencode',
                'ADD source.tar /opt/opencode/',
                'RUN test "$(bun --version)" = 1.4.4 && bun install --frozen-lockfile',
                'COPY unattended.ts production-diagnostic.ts native-live-session.ts native-live-plugin.ts native-live-policy.mjs packages/sdk/test/',
                'COPY harbor-driver.mjs broker-client.mjs execution-broker.mjs native-live-policy.mjs native-live-entry.sh /opt/parity/',
                'RUN mkdir /opt/search && cp /usr/bin/rg /opt/search/rg.bin && cp -L /usr/lib/*/libpcre2-8.so.0 /opt/search/ && cp -L /usr/lib/*/libgcc_s.so.1 /opt/search/',
                'COPY rg /opt/search/rg',
                'WORKDIR /app',
                'ENTRYPOINT ["/bin/sh", "/opt/parity/native-live-entry.sh"]',
            ]))
            with (output / 'build.log').open('wb') as log:
                subprocess.run(
                    ['docker', 'build', '-t', image, str(stage)],
                    check=True,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
        yield image
    finally:
        subprocess.run(['docker', 'image', 'rm', image], capture_output=True)
