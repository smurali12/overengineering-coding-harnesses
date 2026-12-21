import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, chmod, readFile, rm, stat, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { harborDriver } from '../backend/harbor-driver.mjs'

const helper = fileURLToPath(new URL('../backend/container-files.py', import.meta.url))
const id = 'a'.repeat(64)
class NotFound extends Error {}
class WrongKind extends Error {}
const FileError = { NotFound, WrongKind }

test('file RPC matches local binary/range/mode semantics and keeps argument boundaries', async () => {
  const root = await mkdtemp(join(tmpdir(), 'oc-driver-'))
  try {
    const driver = harborDriver({
      containerID: id,
      make: (impl) => impl,
      FileError,
      spawnProcess(command, args, opts) {
        assert.equal(command, 'docker')
        assert.equal(args[4], id)
        assert.ok(!args.includes('-t'))
        const i = args.indexOf('/usr/bin/python3')
        assert.ok(i > 0)
        return spawn('python3', [helper, ...args.slice(i + 2)], opts)
      },
    })
    const path = join(root, 'literal ; \$(no-shell)')
    const bytes = Buffer.alloc(1024 * 1024, 0xff)
    bytes[0] = 0
    await writeFile(path, bytes)
    await chmod(path, 0o640)
    await driver.files.write(path, bytes)
    assert.deepEqual(await readFile(path), bytes)
    assert.equal((await stat(path)).mode & 0o777, 0o640)
    assert.deepEqual(
      (await driver.files.read(path, { offset: 0, length: 512 })).bytes,
      bytes.subarray(0, 512),
    )
    await driver.files.append(path, Buffer.from('end'))
    assert.equal((await driver.files.stat(path)).size, bytes.length + 3)
    const link = join(root, 'link')
    await symlink(path, link)
    assert.equal((await driver.files.stat(link)).type, 'symlink')
    assert.deepEqual((await driver.files.read(link, { offset: 0, length: 1 })).bytes, Buffer.from([0]))
    await assert.rejects(driver.files.read(root), WrongKind)
    await assert.rejects(driver.files.read(join(root, 'missing')), NotFound)
    await assert.rejects(driver.files.read('relative'), /absolute/)
    await assert.rejects(driver.files.read(path, { offset: -1, length: 1 }), /range/)
    const dir = join(root, 'dest')
    await driver.files.mkdir(dir)
    await driver.files.move(path, dir)
    assert.equal((await driver.files.list(dir)).length, 1)
    await driver.files.remove(dir)
    await driver.close()
    await assert.rejects(driver.files.stat(root), /closed/)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
})

test('cancellation targets only the designated trial and fails closed', async () => {
  const seen = []
  const driver = harborDriver({
    containerID: id,
    make: (impl) => impl,
    FileError,
    spawnProcess(command, args, opts) {
      seen.push([command, args])
      if (args[0] === 'kill') return spawn('true', [], opts)
      if (args.includes('verify')) return spawn('false', [], opts)
      return spawn('sleep', ['0.2'], opts)
    },
  })
  const controller = new AbortController()
  const proc = await driver.exec({
    command: 'printf',
    args: ['a; b'],
    cwd: '/app',
    env: { TEST: 'v a' },
    signal: controller.signal,
    stdin: 'ignore',
  })
  await assert.rejects(proc.kill(), /verify failed/)
  assert.ok(seen.some(([command, args]) => command === 'docker' && args[0] === 'kill' && args[1] === id))
  assert.ok(seen[0][1].includes('TEST=v a'))
  assert.ok(seen[0][1].includes('a; b'))
  await assert.rejects(driver.files.stat('/app'), /closed/)
  await assert.rejects(proc.exitCode, /verify failed/)
})

test(
  'Docker cancellation reaps a detached descendant and preserves streamed process fields',
  { skip: !process.env.OPENCODE_DRIVER_DOCKER_TEST },
  async () => {
    const { execFileSync } = await import('node:child_process')
    const run = (...args) => execFileSync('docker', args, { encoding: 'utf8' }).trim()
    const containerID = run(
      'run',
      '--detach',
      '--network',
      'none',
      '--workdir',
      '/app',
      process.env.OPENCODE_DRIVER_DOCKER_TEST,
      'sleep',
      'infinity',
    )
    try {
      const driver = harborDriver({ containerID, make: (impl) => impl, FileError })
      run('exec', containerID, 'mkdir', '-p', '/opt/opencode-fixture')
      run('cp', helper, `${containerID}:/opt/opencode-fixture/container-files.py`)
      run(
        'cp',
        fileURLToPath(new URL('../backend/container-process.py', import.meta.url)),
        `${containerID}:/opt/opencode-fixture/container-process.py`,
      )
      const contents = Buffer.alloc(2 * 1024 * 1024, 0xab)
      await driver.files.write('/app/bytes.bin', contents)
      run('exec', containerID, 'chmod', '640', '/app/bytes.bin')
      await driver.files.write('/app/bytes.bin', contents)
      assert.equal(run('exec', containerID, 'stat', '-c', '%a', '/app/bytes.bin'), '640')
      assert.deepEqual(
        (await driver.files.read('/app/bytes.bin', { offset: 4095, length: 257 })).bytes,
        contents.subarray(4095, 4352),
      )
      await assert.rejects(driver.files.read('/app/missing'), NotFound)
      await assert.rejects(driver.files.read('/app'), WrongKind)
      const controller = new AbortController()
      const processInput = new ReadableStream({
        start(stream) {
          stream.enqueue(Buffer.from('stdin\n'))
          stream.close()
        },
      })
      const child = await driver.exec({
        command: 'sh',
        args: ['-c', 'cat; printf "%s|%s" "$PWD" "$MARKER"; printf "stderr" >&2; exit 7'],
        cwd: '/app',
        env: { MARKER: 'literal ; value' },
        signal: controller.signal,
        stdin: processInput,
      })
      const [stdout, stderr, status] = await Promise.all([
        new Response(child.stdout).text(),
        new Response(child.stderr).text(),
        child.exitCode,
      ])
      assert.equal(stdout, 'stdin\n/app|literal ; value')
      assert.equal(stderr, 'stderr')
      assert.equal(status.code, 7)
      const pending = await driver.exec({
        command: 'sh',
        args: ['-c', 'setsid sleep 60 </dev/null >/dev/null 2>&1 & printf "%s\n" "$!"; wait'],
        cwd: '/app',
        env: {},
        signal: controller.signal,
        stdin: 'ignore',
      })
      const reader = pending.stdout.getReader()
      const first = await reader.read()
      assert.match(Buffer.from(first.value).toString(), /^\d+\n$/)
      const descendant = Buffer.from(first.value).toString().trim()
      run('exec', containerID, 'test', '-d', `/proc/${descendant}`)
      await pending.kill()
      await pending.exitCode
      assert.equal(run('inspect', '--format', '{{.State.Running}}', containerID), 'true')
      run('exec', containerID, 'test', '!', '-e', `/proc/${descendant}`)
      assert.equal((await driver.files.stat('/app/bytes.bin')).size, contents.length)
      const recovered = await driver.exec({
        command: 'test',
        args: ['-f', '/app/bytes.bin'],
        cwd: '/app',
        env: {},
        signal: controller.signal,
        stdin: 'ignore',
      })
      const [, , recoveredExit] = await Promise.all([
        new Response(recovered.stdout).text(),
        new Response(recovered.stderr).text(),
        recovered.exitCode,
      ])
      assert.equal(recoveredExit.code, 0)
    } finally {
      run('rm', '-f', containerID)
    }
  },
)

test('non-default endpoint is controller-only and daemon errors are not missing files', async () => {
  const endpoint = 'unix:///tmp/non-default-docker.sock'
  let transportFailures = 0
  const seen = []
  const driver = harborDriver({
    containerID: id,
    endpoint,
    make: (impl) => impl,
    FileError,
    onTransportFailure: () => {
      transportFailures++
    },
    spawnProcess(command, args, opts) {
      seen.push([command, args])
      return spawn('false', [], opts)
    },
  })
  await assert.rejects(driver.files.read('/app/secret'), (error) => !(error instanceof NotFound))
  for (const [command, args] of seen) {
    assert.equal(command, 'docker')
    assert.deepEqual(args.slice(0, 2), ['--host', endpoint])
    assert.ok(!args.some((arg) => arg.startsWith('DOCKER_')))
  }
  assert.equal(transportFailures, 1)
})
