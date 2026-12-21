import { Database as TestDatabase } from 'bun:sqlite'
import { freshAttemptBoot } from './unattended'
import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { webSocketConstructor } from '@opencode/core/effect/app-node-platform'
import { Socket } from 'effect/socket'
import { Plugin as NativePlugin } from '@opencode/core/plugin'
import { LocationServiceMap } from '@opencode/core/location-service-map'
import { Scope } from 'effect'
// Staged in the pinned SDK test tree, isolated profile and synthetic auth only.
import { expect, test } from 'bun:test'
import { Effect, Stream, Layer, Latch } from 'effect'
import { EffectSdk } from '../../src/internal/effect'
import { Credential } from '@opencode/core/credential'
import { Integration } from '@opencode/core/integration'
import { WorkspaceDriver } from '@opencode/core/workspace/driver'
import { makeMemoryDriver } from '@opencode/core/environment/index'
import { Model } from '@opencode/core/model'
import { Provider } from '@opencode/core/provider'
import { AbsolutePath, Location } from '../../src/effect'
import { Plugin } from '@opencode/plugin/effect'
import { createLivePolicy, resolveNativeAuthPreflight, controllerBudget } from './native-live-plugin'
import { zstdDecompressSync } from 'node:zlib'

const models = ['gpt-6-sol', 'gpt-6.2-sol']
const lifecycleModes = ['two-request-control', 'refresh-active', 'refresh-failure', 'stale-bearer']

// Token sharing supports HTTP only. Browser/WebSocket is a negative/compatibility
// boundary in the policy suite and never a production fallback.
function* scenarios() {
  for (const selected of models) {
    const sharing = { selected, methodID: 'chatgpt-token-sharing', routing: 'http', requestedEffort: 'high' }
    for (const requestedEffort of ['high', 'low']) {
      yield { ...sharing, requestedEffort, mode: 'inference' }
      for (const routing of ['http', 'websocket']) {
        yield { selected, routing, requestedEffort, methodID: 'chatgpt-browser', mode: 'inference' }
      }
    }
    for (const mode of ['auth-only', 'auth-only-denial']) yield { ...sharing, mode }
    if (selected === models[0]) for (const mode of lifecycleModes) yield { ...sharing, mode }
  }
}

for (const { selected, methodID, routing, requestedEffort, mode } of scenarios()) {
  test(`live policy composes with native auth and model resolution: ${selected} / ${routing} / ${requestedEffort} / ${methodID} / ${mode}`, async () => {
    let trustedHost: any
    let root = ''
    const records: any[] = []
    const calls: any[] = []
    let fatal = ''
    let refreshCalls = 0
    let fixtureCredentialID = ''
    const started = Date.now()
    const sessionEvents: any[] = []
    const networkOrder: any[] = []
    let persistedCredential: any
    let intervenedExpiration = 0
    let refreshRequestedAt = 0
    let unexpectedGlobalRequests = 0
    let staleInjections = 0
    let refreshedBearerObserved = false
    let unexpectedSecondTransport = 0
    const lifecycleTest = lifecycleModes.includes(mode)
    const policy = createLivePolicy({
      selected,
      authOnly: mode.startsWith('auth-only'),
      getRoot: () => root,
      record: (file, row) => records.push({ file, row }),
      stop: (reason) => {
        fatal = reason
        throw new Error(reason)
      },
      secrets: new Set(),
      readCredential: async (id) =>
        (await trustedHost.runtime.runPromise(Credential.Service.use((c) => c.get(Credential.ID.make(id)))))
          ?.value,
    })
    const staleInjector = Plugin.define({
      id: 'synthetic-stale-bearer-injector',
      effect: Effect.fn(function* (ctx) {
        yield* ctx.session.hook('http.request', (evt) =>
          Effect.sync(() => {
            if (mode !== 'stale-bearer' || calls.length !== 1) return
            refreshedBearerObserved =
              evt.request.headers.get('authorization') === 'Bearer synthetic-refreshed-access'
            staleInjections++
            evt.request.headers.set('authorization', 'Bearer synthetic-native-access')
          }),
        )
      }),
    })
    const originalFetch = globalThis.fetch
    globalThis.fetch = async (input: any, init?: RequestInit) => {
      const request = new Request(input, init)
      const url = new URL(request.url)
      if (url.href !== 'https://auth.openai.com/api/accounts/oauth/token' || request.method !== 'POST') {
        unexpectedGlobalRequests++
        throw new Error('unexpected_native_network_request')
      }
      const form = new URLSearchParams(await request.clone().text())
      if (
        form.get('grant_type') !== 'refresh_token' ||
        form.get('client_id') !== 'synthetic-client' ||
        form.get('refresh_token') !== 'synthetic-native-refresh' ||
        form.get('resource') !== 'https://api.openai.com/v1'
      )
        throw new Error('native_refresh_request_validation_failed')
      refreshCalls++
      refreshRequestedAt = Date.now()
      networkOrder.push({ type: 'refresh', index: refreshCalls })
      records.push({
        file: 'native-network',
        row: {
          host: url.host,
          path: url.pathname,
          method: request.method,
          grantType: form.get('grant_type'),
          clientID: 'synthetic-client',
          refreshTokenValidated: true,
          resource: form.get('resource'),
        },
      })
      if (mode === 'refresh-failure') return Response.json({ error: 'invalid_grant' }, { status: 400 })
      return Response.json({
        access_token: 'synthetic-refreshed-access',
        refresh_token: 'synthetic-refreshed-refresh',
        expires_in: 3600,
        scope: 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
      })
    }
    try {
      await Effect.runPromise(
        Effect.gen(function* () {
          const driver = WorkspaceDriver.make({
            create: () => Effect.die('attach only'),
            connect: () => Effect.succeed(makeMemoryDriver()),
            suspendForIdle: () => Effect.void,
            destroy: () => Effect.void,
          })
          const socketLayer = Layer.succeed(Socket.WebSocketConstructor, ((url: string, options: any) => {
            expect(url).toBe('wss://chatgpt.com/backend-api/codex/responses')
            expect(new Headers(options?.headers).get('authorization')).toBe('Bearer synthetic-native-access')
            const channel = new EventTarget() as any
            channel.url = url
            channel.readyState = 0
            channel.send = (frame: string) => {
              const body = JSON.parse(frame)
              calls.push(body)
              const responseID = `fixture-${calls.length}`
              const events = [
                { type: 'response.created', response: { id: responseID, model: selected } },
                {
                  type: 'response.output_item.done',
                  item: {
                    type: 'message',
                    id: `final-${calls.length}`,
                    content: [{ type: 'output_text', text: 'Done' }],
                  },
                },
                {
                  type: 'response.completed',
                  response: {
                    id: responseID,
                    model: selected,
                    usage: {
                      input_tokens: 100,
                      output_tokens: 10,
                      total_tokens: 110,
                      input_tokens_details: { cached_tokens: 10, cache_write_tokens: 5 },
                      output_tokens_details: { reasoning_tokens: 2 },
                    },
                  },
                },
              ]

              for (const event of events)
                queueMicrotask(() =>
                  channel.dispatchEvent(new MessageEvent('message', { data: JSON.stringify(event) })),
                )
            }
            channel.close = () => {
              channel.readyState = 3
              channel.dispatchEvent(new CloseEvent('close'))
            }
            queueMicrotask(() => {
              channel.readyState = 1
              channel.dispatchEvent(new Event('open'))
            })
            return channel
          }) as any)
          const { sdk, host } = yield* EffectSdk.createWithHost(
            {
              database: { path: ':memory:' },
              models: { fetch: false },
              config: {
                project: false,
                content: JSON.stringify({
                  providers: { openai: { settings: { transport: routing } } },
                }),
              },
              plugins: mode === 'stale-bearer' ? [staleInjector, policy] : [policy],
              workspaceProviders: { sandbox: driver },
              fetch: async (input, init) => {
                const request = new Request(input, init)
                if (request.url === 'https://api.openai.com/v1/models' && request.method === 'GET')
                  return Response.json({
                    models: ['gpt-6-sol', 'gpt-6.2-sol'].map((slug) => ({
                      slug,
                      visibility: 'list',
                      supported_in_api: true,
                    })),
                  })
                if (mode === 'stale-bearer' && calls.length === 1) {
                  unexpectedSecondTransport++
                  throw new Error('stale_bearer_reached_transport')
                }
                expect(request.url).toBe(
                  methodID === 'chatgpt-token-sharing'
                    ? 'https://api.openai.com/v1/responses'
                    : 'https://chatgpt.com/backend-api/codex/responses',
                )
                expect(request.headers.get('authorization')).toBe(
                  mode === 'refresh-active' && calls.length === 1
                    ? 'Bearer synthetic-refreshed-access'
                    : 'Bearer synthetic-native-access',
                )
                let bytes = Buffer.from(await request.arrayBuffer())
                if (request.headers.get('content-encoding') === 'zstd') bytes = zstdDecompressSync(bytes)
                const body = JSON.parse(bytes.toString())
                calls.push(body)
                networkOrder.push({ type: 'inference', index: calls.length })
                const responseID = `fixture-${calls.length}`
                const messageID = `final-${calls.length}`
                const events = [
                  { type: 'response.created', response: { id: responseID, model: selected } },
                  {
                    type: 'response.output_item.done',
                    item: {
                      type: 'message',
                      id: messageID,
                      content: [{ type: 'output_text', text: 'Done' }],
                    },
                  },
                  {
                    type: 'response.completed',
                    response: {
                      id: responseID,
                      model: selected,
                      usage: {
                        input_tokens: 100,
                        output_tokens: 10,
                        total_tokens: 110,
                        input_tokens_details: { cached_tokens: 10, cache_write_tokens: 5 },
                        output_tokens_details: { reasoning_tokens: 2 },
                      },
                    },
                  },
                ]

                return new Response(events.map((row) => `data: ${JSON.stringify(row)}\n\n`).join(''), {
                  headers: { 'content-type': 'text/event-stream' },
                })
              },
            },
            { overrides: [webSocketConstructor.replace(socketLayer)] },
          )
          trustedHost = host
          yield* Effect.promise(() =>
            host.runtime.runPromise(
              Effect.gen(function* () {
                const credentials = yield* Credential.Service
                const created = yield* credentials.create({
                  integrationID: Integration.ID.make('openai'),
                  value: Credential.OAuth.make({
                    type: 'oauth',
                    methodID: Integration.MethodID.make(methodID),
                    access: 'synthetic-native-access',
                    refresh: 'synthetic-native-refresh',
                    expires: Date.now() + 3600000,
                    metadata:
                      methodID === 'chatgpt-token-sharing'
                        ? { clientID: 'synthetic-client' }
                        : { accountID: 'synthetic-account' },
                  }),
                })
                fixtureCredentialID = created.id
              }),
            ),
          )
          const workspaceID = yield* sdk.workspace.attach({ provider: 'sandbox', binding: {} })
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
              variant: requestedEffort,
            }),
          })
          yield* Effect.promise(() =>
            host.runtime.runPromise(
              NativePlugin.awaitActivation.pipe(
                Effect.provide(LocationServiceMap.Service.get(session.location)),
                Effect.provideService(Scope.Scope, host.runtime.scope),
              ),
            ),
          )
          expect(records.some((r) => r.file === 'policy-ready.jsonl')).toBe(true)
          if (mode.startsWith('auth-only')) {
            const resolved = yield* resolveNativeAuthPreflight({
              host,
              sdk,
              sessionID: session.id,
              selected,
              stop: (reason) => {
                fatal = reason
                throw new Error(reason)
              },
            })
            expect(resolved.model).toBe(selected)
            expect(resolved.variant).toBe('high')
            expect(resolved.baseURL).toBe('https://api.openai.com/v1')
            if (mode === 'auth-only') return
          }
          const ready = yield* Latch.make(false)
          const completions: Latch.Latch<void>[] = []
          yield* sdk.events.subscribe().pipe(
            Stream.runForEach((e) =>
              Effect.gen(function* () {
                if (e.type === 'server.connected') yield* ready.open
                if ((e.data as any)?.sessionID === root) {
                  records.push({ file: 'event', row: e })
                  sessionEvents.push({
                    type: e.type,
                    relativeMs: Date.now() - started,
                    sessionID: (e.data as any)?.sessionID ?? null,
                    stepID: (e.data as any)?.stepID ?? (e.data as any)?.id ?? null,
                  })
                  if (
                    lifecycleTest
                      ? ['session.execution.succeeded', 'session.execution.failed'].includes(e.type)
                      : ['session.step.ended', 'session.execution.failed', 'session.step.failed'].includes(
                          e.type,
                        )
                  ) {
                    const latch = completions.shift()
                    if (latch) yield* latch.open
                  }
                }
              }),
            ),
            Effect.forkScoped,
          )
          yield* ready.await
          const firstDone = yield* Latch.make(false)
          completions.push(firstDone)
          yield* sdk.sessions.prompt({ sessionID: session.id, text: 'Say done without tools.' })
          yield* firstDone.await
          yield* sdk.experimental.session.wait({ sessionID: session.id })
          if (lifecycleTest) {
            if (mode === 'refresh-active' || mode === 'refresh-failure' || mode === 'stale-bearer')
              yield* Effect.promise(() =>
                host.runtime.runPromise(
                  Effect.gen(function* () {
                    const c = yield* Credential.Service
                    const credential = yield* c.get(Credential.ID.make(fixtureCredentialID))
                    if (credential?.value.type !== 'oauth') throw new Error('synthetic credential missing')
                    const expires = Date.now() + 60000
                    intervenedExpiration = expires
                    yield* c.update(credential.id, {
                      value: Credential.OAuth.make({ ...credential.value, expires }),
                    })
                    const saved = yield* c.get(credential.id)
                    if (saved?.value.type !== 'oauth' || saved.value.expires !== expires)
                      throw new Error('persisted expiry update failed')
                  }),
                ),
              )
            const secondDone = yield* Latch.make(false)
            completions.push(secondDone)
            yield* sdk.sessions.prompt({
              sessionID: session.id,
              text: 'Say done without tools, second request.',
            })
            records.push({
              file: 'second-prompt',
              row: { accepted: true, resultType: typeof result },
            })
            yield* secondDone.await
          }
          yield* sdk.experimental.session.wait({ sessionID: session.id })
          if (mode === 'refresh-active' || mode === 'refresh-failure' || mode === 'stale-bearer') {
            persistedCredential = yield* Effect.promise(() =>
              host.runtime.runPromise(
                Credential.Service.use((c) => c.get(Credential.ID.make(fixtureCredentialID))),
              ),
            )
          }
        }).pipe(Effect.scoped, Effect.timeout('15 seconds')),
      )
    } finally {
      globalThis.fetch = originalFetch
    }
    expect(unexpectedGlobalRequests).toBe(0)
    if (mode.startsWith('auth-only')) {
      expect(calls.length).toBe(0)
      expect(fatal).toBe(mode === 'auth-only-denial' ? 'auth_preflight_inference_blocked' : '')
      return
    }
    if (requestedEffort === 'low') {
      expect(fatal).toBe('primary_model_substitution')
      expect(calls.length).toBe(0)
      return
    }
    if (mode === 'stale-bearer') {
      expect(staleInjections).toBe(1)
      expect(refreshedBearerObserved).toBe(true)
      expect(refreshCalls).toBe(1)
      expect(fatal).toBe('outbound_auth_mismatch')
      expect(calls.length).toBe(1)
      expect(unexpectedSecondTransport).toBe(0)
      expect(networkOrder).toEqual([
        { type: 'inference', index: 1 },
        { type: 'refresh', index: 1 },
      ])
      expect(sessionEvents.filter((e) => e.type === 'session.execution.succeeded').length).toBe(1)
      expect(sessionEvents.filter((e) => e.type === 'session.execution.failed').length).toBe(1)
      expect(
        records.filter((r) => r.file === 'inference.jsonl' && r.row.event === 'http.dispatch').length,
      ).toBe(1)
      expect(persistedCredential?.id).toBe(fixtureCredentialID)
      expect(persistedCredential?.value?.type).toBe('oauth')
      expect(persistedCredential?.value?.access === 'synthetic-refreshed-access').toBe(true)
      expect(persistedCredential?.value?.refresh === 'synthetic-refreshed-refresh').toBe(true)
      return
    }
    if (mode === 'refresh-failure') {
      expect(refreshCalls).toBe(1)
      expect(calls.length).toBe(1)
      expect(networkOrder).toEqual([
        { type: 'inference', index: 1 },
        { type: 'refresh', index: 1 },
      ])

      expect(sessionEvents.filter((e) => e.type === 'session.execution.succeeded').length).toBe(1)

      const failures = records.filter((r) => r.file === 'event' && r.row.type === 'session.execution.failed')
      expect(failures.length).toBe(1)

      const error = failures[0].row.data.error ?? failures[0].row.data.cause
      expect(error?.name ?? error?.type).toBe('provider.auth')

      expect(
        records.filter((r) => r.file === 'inference.jsonl' && r.row.event === 'http.dispatch').length,
      ).toBe(1)

      expect(persistedCredential?.id).toBe(fixtureCredentialID)
      expect(persistedCredential?.value?.type).toBe('oauth')
      expect(persistedCredential?.value?.access === 'synthetic-native-access').toBe(true)
      expect(persistedCredential?.value?.refresh === 'synthetic-native-refresh').toBe(true)
      expect(persistedCredential?.value?.expires).toBe(intervenedExpiration)
      return
    }
    expect(fatal).toBe('')
    if (mode === 'refresh-active' || mode === 'two-request-control') {
      expect(
        records.filter((r) => r.file === 'auth-debug.jsonl' && r.row.event === 'model.request.hook').length,
      ).toBe(2)
      expect(calls.length).toBe(2)
      expect(
        new Set(
          records
            .filter((r) => r.file === 'inference.jsonl' && r.row.event === 'http.dispatch')
            .map((r) => r.row.sessionID),
        ).size,
      ).toBe(1)
      expect(
        records.filter((r) => r.file === 'event' && r.row.type === 'session.step.ended').length,
      ).toBeGreaterThanOrEqual(2)
      expect(records.some((r) => r.file === 'second-prompt' && r.row.accepted)).toBe(true)
      expect(sessionEvents.filter((e) => e.type === 'session.execution.succeeded').length).toBe(2)

      expect(
        sessionEvents.filter((e) => ['session.execution.failed', 'session.step.failed'].includes(e.type))
          .length,
      ).toBe(0)

      if (mode === 'refresh-active') {
        expect(refreshCalls).toBe(1)
        expect(networkOrder).toEqual([
          { type: 'inference', index: 1 },
          { type: 'refresh', index: 1 },
          { type: 'inference', index: 2 },
        ])
        expect(persistedCredential?.id).toBe(fixtureCredentialID)
        expect(persistedCredential?.value?.type).toBe('oauth')
        expect(persistedCredential?.value?.access === 'synthetic-refreshed-access').toBe(true)
        expect(persistedCredential?.value?.refresh === 'synthetic-refreshed-refresh').toBe(true)
        expect(persistedCredential?.value?.expires).toBeGreaterThanOrEqual(refreshRequestedAt + 3599000)
        expect(persistedCredential?.value?.expires).toBeLessThanOrEqual(Date.now() + 3600000)
      } else {
        expect(refreshCalls).toBe(0)
        expect(networkOrder).toEqual([
          { type: 'inference', index: 1 },
          { type: 'inference', index: 2 },
        ])
      }
    }
    expect(calls.length).toBe(['refresh-active', 'two-request-control'].includes(mode) ? 2 : 1)
    expect(calls[0].model).toBe(selected)
    expect(calls[0].reasoning.effort).toBe('high')
    const step = records.find((r) => r.file === 'event' && r.row.type === 'session.step.ended').row.data
    expect(step.tokens).toEqual({
      input: 85,
      output: 8,
      reasoning: 2,
      cache: { read: 10, write: 5 },
    })
    expect(records.some((r) => r.file === 'provider-usage.jsonl' && r.row.usage?.output_tokens === 10)).toBe(
      true,
    )
    expect(
      records.filter(
        (r) =>
          r.file === 'inference.jsonl' &&
          r.row.event === (routing === 'http' ? 'http.dispatch' : 'ws.dispatch'),
      ).length,
    ).toBe(['refresh-active', 'two-request-control'].includes(mode) ? 2 : 1)
  }, 20000)
}

test('controller budget interrupts a non-responding operation and finalizes scope', async () => {
  let cleaned = false
  const operation = Effect.gen(function* () {
    yield* Effect.addFinalizer(() =>
      Effect.sync(() => {
        cleaned = true
      }),
    )
    yield* Effect.never
  })
  await expect(Effect.runPromise(controllerBudget(operation, 0.02))).rejects.toMatchObject({
    _tag: 'TimeoutError',
  })
  expect(cleaned).toBe(true)
})

// Same persistent database across two independent embedded hosts. The native
// store claim is the write-ahead state retained when execution loses its host.

for (const selected of ['gpt-6-sol', 'gpt-6.2-sol']) {
  test(
    'stock boot replays the previous primary before any fresh prompt / ' + selected,
    async () => {
      await exerciseRestart(selected, false)
    },
    15000,
  )
  test(
    'fresh attempt isolates a suspended session and resolves high without a request / ' + selected,
    async () => {
      await exerciseRestart(selected, true)
    },
    15000,
  )
}
async function exerciseRestart(selected: string, isolated: boolean) {
  const dir = mkdtempSync(join(tmpdir(), 'embedded-recovery-'))
  const oldFetch = globalThis.fetch
  let forbidden = 0,
    discovery = 0,
    seedCalls = 0,
    seed = true
  const deny = (): never => {
    forbidden++
    throw new Error('unexpected_fixture_network')
  }
  globalThis.fetch = deny as typeof fetch
  const config = {
    database: { path: join(dir, 'test.db') },
    models: { fetch: false },
    config: {
      project: false,
      content: JSON.stringify({ providers: { openai: { settings: { transport: 'http' } } } }),
    },
    workspaceProviders: {
      harbor: WorkspaceDriver.make({
        create: () => Effect.die('attach only'),
        connect: () => Effect.succeed(makeMemoryDriver()),
        suspendForIdle: () => Effect.void,
        destroy: () => Effect.void,
      }),
    },
    fetch: async (input: any, init: any) => {
      const req = new Request(input, init)
      if (
        seed &&
        req.method === 'POST' &&
        req.url === 'https://api.openai.com/v1/responses' &&
        seedCalls === 0
      ) {
        seedCalls++
        const response = { id: 'seed', model: 'gpt-6-sol' }
        const args = {
          questions: [
            {
              header: 'Fixture',
              question: 'Choose?',
              options: [
                { label: 'A', description: 'First' },
                { label: 'B', description: 'Second' },
              ],
            },
          ],
        }
        const events = [
          { type: 'response.created', response },
          {
            type: 'response.output_item.done',
            item: {
              type: 'function_call',
              id: 'q',
              call_id: 'q',
              name: 'question',
              arguments: JSON.stringify(args),
            },
          },
          {
            type: 'response.completed',
            response: { ...response, usage: { input_tokens: 100, output_tokens: 10, total_tokens: 110 } },
          },
        ]
        return new Response(events.map((row) => 'data: ' + JSON.stringify(row) + '\n\n').join(''), {
          headers: { 'content-type': 'text/event-stream' },
        })
      }
      if (req.url !== 'https://api.openai.com/v1/models' || req.method !== 'GET') return deny()
      discovery++
      return Response.json({
        models: ['gpt-6-sol', 'gpt-6.2-sol'].map((slug) => ({
          slug,
          visibility: 'list',
          supported_in_api: true,
        })),
      })
    },
  }
  // Inspect lifecycle metadata in the disposable fixture only.
  function suspended(id: string) {
    const db = new TestDatabase(config.database.path, { readonly: true })
    try {
      const row = db
        .query('SELECT time_suspended IS NOT NULL AS pending FROM session_v2 WHERE id = ?')
        .get(id) as { pending: number }
      return row.pending === 1
    } finally {
      db.close()
    }
  }
  const socket = webSocketConstructor.replace(Layer.succeed(Socket.WebSocketConstructor, deny))
  const createSession = Effect.fn(function* (sdk: any, model: string) {
    const workspaceID = yield* sdk.workspace.attach({ provider: 'harbor', binding: {} })
    const session = yield* sdk.sessions.create({
      title: 'Subscription transport smoke',
      location: Location.Ref.make({ directory: AbsolutePath.make('/app'), workspaceID }),
    })
    yield* sdk.sessions.switchModel({
      sessionID: session.id,
      model: Model.Ref.make({
        providerID: Provider.ID.make('openai'),
        id: Model.ID.make(model),
        variant: 'high',
      }),
    })
    return session
  })
  const records: any[] = [],
    failures: string[] = []
  let trustedHost: any,
    root = ''
  const stop = (reason: string): never => {
    failures.push(reason)
    throw new Error(reason)
  }
  const record = (file: string, row: any) => records.push({ file, row })
  const policy = createLivePolicy({
    selected,
    authOnly: true,
    getRoot: () => root,
    record,
    stop,
    secrets: new Set(),
    readCredential: async (id) =>
      (await trustedHost.runtime.runPromise(Credential.Service.use((c) => c.get(Credential.ID.make(id)))))
        ?.value,
  })
  try {
    const interrupted = await Effect.runPromise(
      Effect.scoped(
        Effect.gen(function* () {
          const { sdk, host } = yield* EffectSdk.createWithHost(config, { overrides: [socket] })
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
          const previous = yield* createSession(sdk, 'gpt-6-sol')
          const ready = yield* Latch.make(false),
            pending = yield* Latch.make(false)
          yield* sdk.events.subscribe().pipe(
            Stream.runForEach((event) =>
              Effect.gen(function* () {
                if (event.type === 'server.connected') yield* ready.open
                if (event.type === 'form.created' && event.data.form.sessionID === previous.id)
                  yield* pending.open
              }),
            ),
            Effect.forkScoped,
          )
          yield* ready.await
          yield* sdk.sessions.prompt({ sessionID: previous.id, text: 'Ask a question.' })
          yield* pending.await
          return previous
        }),
      ).pipe(Effect.timeout('5 seconds')),
    )
    expect(seedCalls).toBe(1)
    expect(suspended(interrupted.id)).toBe(true)
    seed = false
    await Effect.runPromise(
      Effect.gen(function* () {
        const { sdk, host } = yield* EffectSdk.createWithHost(
          { ...config, plugins: [policy] },
          { overrides: [socket, ...(isolated ? [freshAttemptBoot(record)] : [])] },
        )
        trustedHost = host
        const session = yield* createSession(sdk, selected)
        root = session.id
        expect(root).not.toBe(interrupted.id)
        yield* Effect.promise(() =>
          host.runtime.runPromise(
            NativePlugin.awaitActivation.pipe(
              Effect.provide(LocationServiceMap.Service.get(session.location)),
              Effect.provideService(Scope.Scope, host.runtime.scope),
            ),
          ),
        )
        const resolved = yield* resolveNativeAuthPreflight({
          host,
          sdk,
          sessionID: session.id,
          selected,
          stop,
        })
        expect(resolved.model).toBe(selected)
        expect(resolved.variant).toBe('high')
        if (!isolated) {
          while (!failures.length) yield* Effect.sleep('10 millis')
          yield* Effect.promise(() => host.runtime.runPromise(host.sessions.wait(interrupted.id)))
          const history = yield* Effect.promise(() =>
            host.runtime.runPromise(host.sessions.context(interrupted.id)),
          )
          expect(history.some((x: any) => x.type === 'synthetic' && x.metadata?.notice === 'restart')).toBe(
            true,
          )
        }
      }).pipe(Effect.scoped, Effect.timeout('10 seconds')),
    )
    expect(suspended(interrupted.id)).toBe(isolated)
    const hooks = records.filter((x) => x.row.event === 'model.request.hook').map((x) => x.row)
    expect(
      records
        .filter((x) => x.file === 'policy-ready.jsonl')
        .some((x) => x.row.workspaceID === interrupted.location.workspaceID),
    ).toBe(!isolated)
    if (!isolated) {
      expect(hooks[0]).toMatchObject({ sessionID: interrupted.id, kind: 'primary' })
      expect(failures[0]).toBe('auth_preflight_inference_blocked')
    } else {
      expect(records.filter((x) => x.row.event === 'prior_session_recovery_disabled')).toHaveLength(1)
      expect(records.filter((x) => x.file === 'policy-ready.jsonl')).toHaveLength(1)
      expect(hooks).toHaveLength(0)
      expect(failures).toHaveLength(0)
    }
    expect(records.filter((x) => x.file === 'inference.jsonl')).toHaveLength(0)
    expect(forbidden).toBe(0)
    expect(discovery).toBeGreaterThan(0)
  } finally {
    globalThis.fetch = oldFetch
    rmSync(dir, { recursive: true, force: true })
  }
}
