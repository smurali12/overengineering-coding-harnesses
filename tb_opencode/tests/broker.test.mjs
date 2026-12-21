import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { dockerCommand, makeBroker } from '../backend/execution-broker.mjs'

const id = 'a'.repeat(64)
const request = {
  kind: 'run',
  token: 'b'.repeat(32),
  cwd: '/app',
  command: 'sh',
  args: ['-c', 'literal ; space'],
  env: {},
}

test('broker constructs fixed Docker operations and rejects ambient authority', () => {
  const argv = dockerCommand(id, request)
  assert.deepEqual(argv.slice(0, 5), ['exec', '-i', '--workdir', '/app', id])
  assert.deepEqual(argv.slice(-3), ['sh', '-c', 'literal ; space'])
  for (const invalid of [
    { ...request, id: 'c'.repeat(64) },
    { ...request, dockerFlags: ['--privileged'] },
    { ...request, cwd: 'relative' },
    { ...request, env: { OPENAI_API_KEY: 'synthetic' } },
    { kind: 'inspect' },
    { kind: 'file', op: 'read', path: '/app/a', args: ['-3', '4'] },
  ])
    assert.throws(() => dockerCommand(id, invalid))
})

test('Unix broker streams stdin, stdout and stderr and preserves exit status', async (t) => {
  const directory = await mkdtemp(join(tmpdir(), 'oc-broker-'))
  const socket = join(directory, 'control.sock')
  const calls = []
  const key = 'f'.repeat(64)
  const broker = makeBroker({
    id,
    key,
    endpoint: 'unix:///trusted.sock',
    spawnProcess(command, args, opts) {
      calls.push([command, args])
      return spawn(
        process.execPath,
        ['-e', 'process.stdin.pipe(process.stdout); process.stderr.write("err"); process.exitCode = 7'],
        opts,
      )
    },
  })
  try {
    broker.listen(socket)
    try {
      await once(broker, 'listening')
    } catch (error) {
      if (error.code === 'EPERM' || error.code === 'EACCES') {
        t.skip('Managed shell does not permit Unix socket listen')
        return
      }
      throw error
    }
    const bridge = fileURLToPath(new URL('../backend/broker-client.mjs', import.meta.url))
    const run = (input, capability = key) =>
      spawn(process.execPath, [bridge, socket, Buffer.from(JSON.stringify(input)).toString('base64url')], {
        env: { OPENCODE_BROKER_KEY: capability },
      })
    const child = run(request)
    const [out, err] = [[], []]
    child.stdout.on('data', (chunk) => out.push(chunk))
    child.stderr.on('data', (chunk) => err.push(chunk))
    const done = once(child, 'close')
    child.stdin.end(Buffer.from([0, 65, 255]))
    assert.equal((await done)[0], 7)
    assert.deepEqual(Buffer.concat(out), Buffer.from([0, 65, 255]))
    assert.equal(Buffer.concat(err).toString(), 'err')
    const rejected = run({ ...request, container: 'foreign' })
    const rejection = once(rejected, 'close')
    rejected.stdin.end()
    assert.equal((await rejection)[0], 125)
    const untrusted = run(request, '')
    const denied = once(untrusted, 'close')
    untrusted.stdin.end()
    assert.equal((await denied)[0], 125)
    assert.equal(calls.length, 1)
    assert.deepEqual(calls[0][1].slice(0, 3), ['--host', 'unix:///trusted.sock', 'exec'])
  } finally {
    broker.closeAllConnections()
    broker.close()
    await rm(directory, { recursive: true, force: true })
  }
})

test('unauthenticated request cannot spawn a process even with valid operation metadata', () => {
  const records = []
  const broker = makeBroker({
    id,
    endpoint: 'unix:///trusted.sock',
    key: 'f'.repeat(64),
    audit: (record) => records.push(record),
    spawnProcess() {
      assert.fail('Unauthenticated request reached Docker')
    },
  })
  let status
  broker.emit(
    'request',
    {
      method: 'POST',
      url: '/',
      headers: {
        'x-operation': Buffer.from(JSON.stringify(request)).toString('base64url'),
      },
    },
    {
      writeHead(code) {
        status = code
        return this
      },
      end() {},
    },
  )
  assert.equal(status, 401)
  assert.deepEqual(JSON.parse(JSON.stringify(records)), [
    { event: 'authentication_rejected', request: 1, dispatched: false },
  ])
})
