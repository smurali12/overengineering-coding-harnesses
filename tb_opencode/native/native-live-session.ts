import { Integration } from '@opencode/core/integration'
import { webSocketConstructor } from '@opencode/core/effect/app-node-platform'
import { Socket } from 'effect/socket'
import { Plugin as NativePlugin } from '@opencode/core/plugin'
import { LocationServiceMap } from '@opencode/core/location-service-map'
import { Scope } from 'effect'
// Staged at packages/sdk/test/native-live-session.ts in the pinned Linux source.
import { responseFor, freshAttemptBoot } from './unattended'
import { scripted, permissionProbe } from './production-diagnostic'
import fs from 'node:fs'
import { createLivePolicy, resolveNativeAuthPreflight, controllerBudget } from './native-live-plugin'
import { Credential } from '@opencode/core/credential'
import { WorkspaceDriver } from '@opencode/core/workspace/driver'
import { CodeModeApi } from '@opencode/core/codemode/api'
import { Effect, Layer, Stream, Latch } from 'effect'
import { EffectSdk } from '../src/internal/effect'
import { acquireDriver } from '../src/internal/environment/promise'
import { EnvironmentDriver } from '../src/environment'
import { AbsolutePath, Location } from '../src/effect'
import { Environment } from '@opencode/schema/environment'
import { Model } from '@opencode/core/model'
import { Provider } from '@opencode/core/provider'
import { harborDriver } from '/opt/parity/harbor-driver.mjs'

const [containerID, selected] = process.argv.slice(2)
if (!/^[a-f0-9]{64}$/.test(containerID ?? '') || !['gpt-6-sol', 'gpt-6.2-sol'].includes(selected ?? ''))
  throw new Error('Invalid live cell')
const activeSeconds = Number(process.env.OPENCODE_ACTIVE_SECONDS ?? 90)
const diagnostic = process.env.OPENCODE_DIAGNOSTIC || ''
if (
  diagnostic &&
  (!['budget', 'quota', 'transport', 'sustained'].includes(diagnostic) ||
    process.env.OPENCODE_LIVE_APPROVED !== 'no' ||
    process.env.OPENCODE_AUTH_ONLY !== '0')
)
  throw new Error('Mixed execution modes')
if (![90, 1500].includes(activeSeconds) && !(diagnostic === 'budget' && activeSeconds === 12))
  throw new Error('Unreviewed execution budget')
const authOnly = process.env.OPENCODE_AUTH_ONLY === '1'
if (!authOnly && !diagnostic && process.env.OPENCODE_LIVE_APPROVED !== 'yes')
  throw new Error('Explicit live approval flag required')
const logs = '/out'
let phase = 'embedded_startup'
let root = ''
let attached: unknown
let fatal: string | undefined
let final: string | undefined
const secrets = new Set<string>()
const started = performance.now()
const toolNames = new Map<string, string>()
const scrub = (value: unknown) => {
  let text = JSON.stringify(value)
  for (const secret of secrets) text = text.replaceAll(secret, '<redacted>')
  return text
}
const record = (file: string, value: unknown) =>
  fs.appendFileSync(`${logs}/${file}`, scrub(value) + '\n', { mode: 0o600 })
let interrupt!: () => void
const failed = new Promise<void>((resolve) => {
  interrupt = resolve
})
let closing = false
let pendingInteraction = false
function fail(reason: string, detail = {}) {
  if (fatal) return
  fatal = reason
  record('infrastructure.jsonl', { reason, phase, time: Date.now(), ...detail })
  interrupt()
}
const stop = (reason: string): never => {
  fail(reason)
  throw new Error(reason)
}
const simulated = diagnostic
  ? scripted(diagnostic, process.env.OPENCODE_DIAGNOSTIC_TASK!, selected, record, stop)
  : undefined
if (diagnostic) globalThis.fetch = (async () => stop('unexpected_native_network_request')) as typeof fetch
let trustedHost: any
const policy = createLivePolicy({
  selected,
  getRoot: () => root,
  record,
  stop,
  secrets,
  authOnly,
  readCredential: async (id) => {
    const entry = await trustedHost.runtime.runPromise(
      Credential.Service.use((c) => c.get(Credential.ID.make(id))),
    )
    return entry?.value
  },
})
const execute = Effect.gen(function* () {
  if (!diagnostic) {
    phase = 'native_profile_access'
    fs.accessSync('/native-profile/data/opencode/opencode.db', fs.constants.R_OK)
    fs.accessSync('/native-profile/data/opencode', fs.constants.W_OK)
    record('authentication-preflight.jsonl', {
      phase,
      profileReadable: true,
      dataDirectoryWritable: true,
      platform: process.platform,
      uid: process.getuid?.(),
      gid: process.getgid?.(),
    })
  }
  phase = 'embedded_startup'
  const driver = WorkspaceDriver.make({
    create: () => Effect.die('attach only'),
    connect: ({ workspaceID, binding }) =>
      Effect.suspend(() => {
        if (workspaceID !== attached || binding?.containerID !== containerID)
          return Effect.die('foreign workspace')
        return acquireDriver(
          harborDriver({
            containerID,
            make: EnvironmentDriver.make,
            FileError: Environment,
            brokerSocket:
              diagnostic === 'transport'
                ? '/run/opencode-broker/simulated-outage.sock'
                : '/run/opencode-broker/control.sock',
            onTransportFailure: (detail: any) => {
              if (closing)
                record('cleanup-events.jsonl', {
                  event: 'transport_during_teardown',
                  time: Date.now(),
                  ...detail,
                })
              else fail('execution_transport_failure', detail)
            },
          }),
        )
      }),
    suspendForIdle: () => Effect.void,
    destroy: () => Effect.void,
  })
  const { sdk, host } = yield* EffectSdk.createWithHost(
    {
      fetch: async (input, init) => {
        if (fatal) stop(fatal)
        if (simulated) return simulated(input, init)
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url)
        if (
          authOnly &&
          (url.pathname === '/v1/responses' || url.pathname.startsWith('/backend-api/codex/responses'))
        )
          stop('auth_preflight_inference_blocked')
        if (authOnly)
          record('authentication-network.jsonl', {
            method: init?.method ?? (input instanceof Request ? input.method : 'GET'),
            host: url.host,
            path: url.pathname,
            purpose: 'native non-inference discovery',
            time: Date.now(),
          })
        const provider =
          (url.origin === 'https://chatgpt.com' && url.pathname.startsWith('/backend-api/codex/responses')) ||
          (url.origin === 'https://api.openai.com' && url.pathname === '/v1/responses')
        const response = await fetch(input, provider ? { ...init, redirect: 'error' } : init)
        if (authOnly) {
          record('authentication-network.jsonl', {
            event: 'response',
            host: url.host,
            path: url.pathname,
            status: response.status,
            purpose: 'native non-inference discovery',
            time: Date.now(),
          })
          if (
            url.host === 'api.openai.com' &&
            url.pathname === '/v1/models' &&
            [401, 403].includes(response.status)
          )
            stop('native_account_discovery_rejected')
        }
        return response
      },
      app: { name: 'opencode' },
      database: { path: diagnostic ? ':memory:' : '/native-profile/data/opencode/opencode.db' },
      models: { fetch: false },
      config: {
        directory: '/native-profile/config/opencode',
        project: false,
        ...(diagnostic
          ? {
              content: JSON.stringify({
                providers: { openai: { settings: { transport: 'http' } } },
                agents: {
                  build: { permissions: [{ action: 'shell', resource: permissionProbe, effect: 'ask' }] },
                },
              }),
            }
          : {}),
      },
      plugins: [policy],
      workspaceProviders: { harbor: driver },
    },
    {
      overrides: [
        freshAttemptBoot(record),
        CodeModeApi.node.replace(Layer.succeed(CodeModeApi.Service, CodeModeApi.unavailable)),
        ...(authOnly || diagnostic
          ? [
              webSocketConstructor.replace(
                Layer.succeed(Socket.WebSocketConstructor, () => stop('auth_preflight_inference_blocked')),
              ),
            ]
          : []),
      ],
    },
  )
  trustedHost = host
  if (diagnostic)
    yield* Effect.promise(() =>
      host.runtime.runPromise(
        Credential.Service.use((c) =>
          c.create({
            integrationID: Integration.ID.make('openai'),
            value: Credential.OAuth.make({
              type: 'oauth',
              methodID: Integration.MethodID.make('chatgpt-token-sharing'),
              access: 'synthetic-native-access',
              refresh: 'synthetic-native-refresh',
              expires: Date.now() + 3600000,
              metadata: { clientID: 'synthetic-client' },
            }),
          }),
        ),
      ),
    )
  phase = 'workspace_initialization'
  const workspaceID = yield* sdk.workspace.attach({ provider: 'harbor', binding: { containerID } })
  attached = workspaceID
  const session = yield* sdk.sessions.create({
    title: 'Subscription transport smoke',
    location: Location.Ref.make({ directory: AbsolutePath.make('/app'), workspaceID }),
  })
  root = session.id
  yield* sdk.sessions.switchModel({
    sessionID: session.id,
    model: Model.Ref.make({
      providerID: Provider.ID.make('openai'),
      id: Model.ID.make(selected),
      variant: 'high',
    }),
  })
  const connected = yield* Latch.make(false)
  const ended = yield* Latch.make(false)
  yield* sdk.events.subscribe().pipe(
    Stream.runForEach((event) =>
      Effect.gen(function* () {
        if (event.type === 'server.connected') yield* connected.open
        record('native-events.jsonl', event)
        const data = event.data as any
        const decision = responseFor(event)
        if (decision) {
          pendingInteraction = true
          if (decision.kind === 'unsupported') stop('unresolved_interactive_state')
          const action =
            decision.kind === 'cancel'
              ? sdk.session.form.cancel(decision.input as any)
              : sdk.permission.reply(decision.input as any)
          yield* action.pipe(
            Effect.timeout('5 seconds'),
            Effect.catchCause(() => Effect.sync(() => stop('unresolved_interactive_state'))),
          )
          record('interactions.jsonl', {
            decision: decision.kind,
            time: Date.now(),
            sessionID: decision.input?.sessionID,
          })
          pendingInteraction = false
        }
        if (event.type === 'session.tool.input.started') toolNames.set(data.id, data.name)
        if (data?.sessionID === root) {
          const base = { sessionID: root, timestamp: Date.now() }
          if (event.type === 'session.step.started')
            record('events.jsonl', {
              ...base,
              type: 'step_start',
              part: { messageID: data.assistantMessageID },
            })
          if (event.type === 'session.step.ended')
            record('events.jsonl', {
              ...base,
              type: 'step_finish',
              part: {
                messageID: data.assistantMessageID,
                reason: data.finish,
                cost: data.cost,
                tokens: data.tokens,
              },
            })
          if (event.type === 'session.tool.success' || event.type === 'session.tool.failed')
            record('events.jsonl', {
              ...base,
              type: 'tool_use',
              part: {
                id: data.id,
                tool: toolNames.get(data.id) ?? data.name ?? 'native',
                state: { status: event.type === 'session.tool.success' ? 'completed' : 'error' },
              },
            })
        }
        if (data?.sessionID === root) {
          if (event.type === 'session.execution.failed' || event.type === 'session.step.failed') {
            fail('native_session_failed', {
              event: event.type,
              errorType: String(data.error?.type ?? 'unknown')
                .replace(/[^a-z._-]/gi, '')
                .slice(0, 64),
            })
            yield* ended.open
          }
          if (event.type === 'session.step.ended') {
            final = data.finish
            if (final === 'stop') yield* ended.open
          }
        }
      }),
    ),
    Effect.catchCause(() =>
      Effect.sync(() => {
        if (!closing) fail('session_event_stream_failure')
      }),
    ),
    Effect.forkScoped,
  )
  yield* connected.await
  phase = 'native_auth_policy_activation'
  // Native model catalog activation also activates the enforcement plugin. No inference here.
  yield* Effect.promise(() =>
    host.runtime.runPromise(
      NativePlugin.awaitActivation.pipe(
        Effect.provide(LocationServiceMap.Service.get(session.location)),
        Effect.provideService(Scope.Scope, host.runtime.scope),
      ),
    ),
  )
  if (!fs.existsSync(`${logs}/session-startup.jsonl`)) stop('attempt_startup_unverified')
  if (!fs.existsSync(`${logs}/policy-ready.jsonl`)) stop(fatal ?? 'policy_activation_failed')
  if (authOnly) {
    if (fatal) stop(fatal)
    phase = 'native_model_resolution'
    const resolved = yield* resolveNativeAuthPreflight({ host, sdk, sessionID: session.id, selected, stop })
    if (fatal) stop(fatal)
    record('authentication-preflight.jsonl', {
      status: 'PASS',
      phase: 'complete',
      ...resolved,
      inferenceDispatched: false,
      providerConfirmedSettings: null,
      authenticationEvidence:
        'native credential and resolver; network discovery evidence recorded separately',
    })
    return
  }
  if (!process.env.OPENCODE_TASK_INSTRUCTION?.trim()) stop('missing_task_instruction')
  record('quota.jsonl', {
    source: 'preflight',
    availability: 'not_exposed_by_native_profile',
    time: Date.now(),
  })
  phase = 'task_execution'
  yield* sdk.sessions.prompt({ sessionID: session.id, text: process.env.OPENCODE_TASK_INSTRUCTION })
  yield* ended.await
  yield* sdk.experimental.session.wait({ sessionID: session.id })
  if (fatal) stop(fatal)
  if (pendingInteraction) stop('unresolved_interactive_state')
  if (final !== 'stop') stop('native_session_not_completed')
})
const hasDispatch = () =>
  fs.existsSync(`${logs}/inference.jsonl`) &&
  fs
    .readFileSync(`${logs}/inference.jsonl`, 'utf8')
    .split('\n')
    .filter(Boolean)
    .some((line) => ['http.dispatch', 'ws.dispatch'].includes(JSON.parse(line).event))
let closedAt = 0
const run = Effect.raceFirst(
  execute,
  Effect.promise(() => failed).pipe(
    Effect.flatMap(() => Effect.fail(new Error('infrastructure_interruption'))),
  ),
).pipe(
  Effect.onExit(() =>
    Effect.sync(() => {
      closing = true
      closedAt = performance.now()
    }),
  ),
)
try {
  await Effect.runPromise(controllerBudget(run, activeSeconds))
  if (fatal) throw new Error('infrastructure_interruption')
  record('controller-result.jsonl', {
    status: authOnly ? 'authentication_preflight_completed' : 'completed',
    phase: authOnly ? 'complete' : phase,
    termination: authOnly ? 'inference_not_requested' : final,
    inference_dispatch_observed: hasDispatch(),
    active_seconds: ((closedAt || performance.now()) - started) / 1000,
    controller_seconds: (performance.now() - started) / 1000,
    diagnostic: diagnostic || null,
  })
} catch (error) {
  if (pendingInteraction) fail('unresolved_interactive_state')
  const budget = !fatal && phase === 'task_execution' && (error as any)?._tag === 'TimeoutError'
  record('controller-result.jsonl', {
    status: budget ? 'budget_exhausted' : 'infrastructure_interruption',
    phase,
    termination: budget ? 'execution_budget_exhausted' : (fatal ?? 'controller_timeout_or_native_failure'),
    inference_dispatch_observed: hasDispatch(),
    active_seconds: ((closedAt || performance.now()) - started) / 1000,
    controller_seconds: (performance.now() - started) / 1000,
    diagnostic: diagnostic || null,
  })
  process.exitCode = budget ? 0 : 1
}
