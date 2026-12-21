import { Model } from '@opencode/core/model'
import { Provider } from '@opencode/core/provider'
import { Integration } from '@opencode/core/integration'
import { Agent } from '@opencode/core/agent'
import { SessionRunnerModel } from '@opencode/core/session/runner/model'
import { LocationServiceMap } from '@opencode/core/location-service-map'
import { Scope } from 'effect'
import { Plugin } from '@opencode/plugin/effect'
import { Credential } from '@opencode/core/credential'
import { Effect, Cause, Clock } from 'effect'
import { createHash } from 'node:crypto'
import { gunzipSync, zstdDecompressSync } from 'node:zlib'
import {
  assertNativeOAuth,
  assertLiveRoute,
  assertLiveSettings,
  assertProviderStatus,
  assertQuotaObservation,
  nativeAuthFailureCategory,
} from './native-live-policy.mjs'

export function createLivePolicy({
  selected,
  getRoot,
  record,
  stop,
  secrets,
  readCredential,
  authOnly = false,
}: {
  authOnly?: boolean
  readCredential: (id: string) => Promise<Credential.Value | undefined>
  selected: string
  getRoot: () => string
  record: (file: string, value: unknown) => void
  stop: (reason: string) => never
  secrets: Set<string>
}) {
  let fatal: string | undefined
  let dispatchSequence = 0
  const httpIDs = new WeakMap<Request, number>()
  const wsIDs = new Map<string, number>()
  const abort = stop
  stop = (reason: string): never => {
    fatal = reason
    return abort(reason)
  }
  return Plugin.define({
    id: 'subscription-smoke-policy',
    effect: Effect.fn(function* (ctx) {
      const requireAuth = Effect.fn(function* () {
        const active = yield* ctx.integration.connection.active('openai')
        record('authentication.jsonl', {
          phase: 'native_active_connection',
          connectionType: active?.type ?? 'missing',
        })
        if (active?.type !== 'credential') return stop('subscription_auth_unavailable')
        let value = yield* Effect.promise(() => readCredential(active.id))
        const clockNow = yield* Clock.currentTimeMillis
        if (value?.type === 'oauth') {
          record('authentication.jsonl', {
            phase: 'native_connection_resolution',
            networkPurpose: 'native OAuth refresh if required; not inference',
          })
          const previousAccess = value.access
          const refreshEligibleBeforeResolution = Credential.expiring(value, clockNow)
          const resolved = yield* ctx.integration.connection
            .resolve(active)
            .pipe(
              Effect.catchCause((cause) =>
                Effect.sync(() => stop(nativeAuthFailureCategory(Cause.squash(cause)))),
              ),
            )
          const persisted = yield* Effect.promise(() => readCredential(active.id))
          value = resolved?.type === 'oauth' ? resolved : persisted
          const changed = value?.type === 'oauth' && value.access !== previousAccess
          const expires = value?.type === 'oauth' ? value.expires : undefined
          const finite = typeof expires === 'number' && Number.isFinite(expires)
          record('authentication.jsonl', {
            phase: 'native_connection_resolved',
            resolutionAttempted: true,
            resolutionSucceeded: true,
            refreshEligibleBeforeResolution,
            refreshNetworkAttemptObserved: null,
            credentialChanged: changed,
            expirationFinite: finite,
            unknownLifetime: expires === 0,
            remainingLifetimeSeconds:
              finite && expires !== 0 ? Math.round((expires - Date.now()) / 1000) : null,
            nativeRefreshThresholdSeconds: 300,
          })
        }
        const entry = { value }
        record('authentication.jsonl', {
          phase: 'stored_native_credential',
          type: value?.type ?? null,
          methodID: value?.type === 'oauth' ? value.methodID : null,
          connectionPresent: true,
        })
        try {
          assertNativeOAuth(entry?.value)
        } catch (e) {
          return stop((e as Error).message)
        }
        if (entry?.value.type === 'oauth') {
          secrets.add(entry.value.access)
          secrets.add(entry.value.refresh)
          for (const key of ['clientID', 'email'])
            if (typeof entry.value.metadata?.[key] === 'string')
              secrets.add(entry.value.metadata[key] as string)
          if (typeof entry.value.metadata?.accountID === 'string') secrets.add(entry.value.metadata.accountID)
        }
        return entry!.value as Credential.OAuth
      })
      yield* requireAuth()
      const settings = (evt: any, body?: any) => {
        if (fatal) stop(fatal)
        try {
          return assertLiveSettings({
            model: evt.model,
            selected,
            kind: evt.kind,
            root: getRoot(),
            sessionID: evt.sessionID,
            body,
          })
        } catch (e) {
          return stop((e as Error).message)
        }
      }
      yield* ctx.session.hook('model.request', (evt) =>
        Effect.gen(function* () {
          record('auth-debug.jsonl', {
            event: 'model.request.hook',
            sessionID: evt.sessionID,
            kind: evt.kind,
            time: Date.now(),
          })
          if (authOnly) stop('auth_preflight_inference_blocked')
          const credential = yield* requireAuth()
          settings(evt)
          try {
            assertLiveRoute(evt.baseURL?.replace(/\/$/, '') + '/responses', 'http', credential)
          } catch {
            stop('subscription_route_rejected')
          }
          record('inference.jsonl', { event: 'model.request', ...settings(evt), time: Date.now() })
        }),
      )
      const authHeaders = (headers: Headers, credential: Credential.OAuth) => {
        if (headers.get('authorization') !== `Bearer ${credential.access}`) stop('outbound_auth_mismatch')
      }
      yield* ctx.session.hook('http.request', (evt) =>
        Effect.gen(function* () {
          if (authOnly) stop('auth_preflight_inference_blocked')
          const credential = yield* requireAuth()
          try {
            assertLiveRoute(evt.request.url, 'http', credential)
          } catch {
            stop('subscription_route_rejected')
          }
          if (evt.request.method !== 'POST') stop('provider_method_rejected')
          authHeaders(evt.request.headers, credential)
          let bytes = Buffer.from(yield* Effect.promise(() => evt.request.clone().arrayBuffer()))
          const encoding = evt.request.headers.get('content-encoding')
          if (encoding === 'zstd') bytes = zstdDecompressSync(bytes)
          else if (encoding === 'gzip') bytes = gunzipSync(bytes)
          else if (encoding && encoding !== 'identity') stop('uninspectable_provider_body')
          const body = JSON.parse(bytes.toString())
          const dispatchID = ++dispatchSequence
          httpIDs.set(evt.request, dispatchID)
          record('inference.jsonl', {
            event: 'http.dispatch',
            dispatchID,
            ...settings(evt, body),
            path: new URL(evt.request.url).pathname,
            toolNames: Array.isArray(body.tools)
              ? body.tools.map((tool: any) => tool.name ?? tool.type)
              : null,
            tools_sha256: Array.isArray(body.tools)
              ? createHash('sha256').update(JSON.stringify(body.tools)).digest('hex')
              : null,
            body_sha256: createHash('sha256').update(bytes).digest('hex'),
            time: Date.now(),
          })
        }),
      )
      yield* ctx.session.hook('http.response', (evt) =>
        Effect.sync(() => {
          const quota = Object.fromEntries(
            [...evt.response.headers].filter(([key]) => /^x-(?:codex|ratelimit)-/.test(key)),
          )
          record('quota.jsonl', {
            source: 'native_provider_headers',
            quota,
            status: evt.response.status,
            time: Date.now(),
          })
          try {
            assertProviderStatus(evt.response.status)
          } catch (e) {
            stop((e as Error).message)
          }
          for (const [key, value] of Object.entries(quota))
            if (/used-percent$/.test(key) && Number(value) >= 100) stop('quota_exhausted')
          if (evt.response.body && evt.response.headers.get('content-type')?.includes('text/event-stream')) {
            const decoder = new TextDecoder()
            let pending = ''
            const stream = evt.response.body.pipeThrough(
              new TransformStream({
                transform(chunk, controller) {
                  controller.enqueue(chunk)
                  pending += decoder.decode(chunk, { stream: true })
                  const lines = pending.split('\n')
                  pending = lines.pop() ?? ''
                  for (const line of lines)
                    if (line.startsWith('data:')) {
                      try {
                        const event = JSON.parse(line.slice(5).trim())
                        if (
                          ['response.completed', 'response.incomplete', 'response.failed'].includes(
                            event.type,
                          )
                        )
                          record('provider-usage.jsonl', {
                            dispatchID: httpIDs.get(evt.request),
                            sessionID: evt.sessionID,
                            kind: evt.kind,
                            event: event.type,
                            model: event.response?.model ?? null,
                            reasoning: event.response?.reasoning ?? null,
                            usage: event.response?.usage ?? null,
                            time: Date.now(),
                          })
                      } catch {
                        /* Non-JSON data is left unchanged for the native decoder. */
                      }
                    }
                  if (pending.length > 16 * 1024 * 1024) {
                    record('provider-usage.jsonl', {
                      event: 'observer_overflow',
                      dispatchID: httpIDs.get(evt.request),
                    })
                    pending = ''
                  }
                },
              }),
            )
            evt.response = new Response(stream, {
              status: evt.response.status,
              statusText: evt.response.statusText,
              headers: evt.response.headers,
            })
          }
        }),
      )
      yield* ctx.session.hook('experimental.ws.handshake', (evt) =>
        Effect.gen(function* () {
          if (authOnly) stop('auth_preflight_inference_blocked')
          const credential = yield* requireAuth()
          settings(evt)
          try {
            assertLiveRoute(evt.url, 'websocket', credential)
          } catch {
            stop('subscription_route_rejected')
          }
          authHeaders(new Headers(evt.headers), credential)
          record('inference.jsonl', { event: 'ws.handshake', ...settings(evt), time: Date.now() })
        }),
      )
      yield* ctx.session.hook('experimental.ws.send', (evt) =>
        Effect.gen(function* () {
          yield* requireAuth()
          const body = JSON.parse(evt.frame)
          if (body.type !== 'response.create') stop('unexpected_provider_frame')
          const dispatchID = ++dispatchSequence
          wsIDs.set(evt.sessionID, dispatchID)
          record('inference.jsonl', {
            event: 'ws.dispatch',
            dispatchID,
            ...settings(evt, body),
            time: Date.now(),
            body_sha256: createHash('sha256').update(evt.frame).digest('hex'),
          })
        }),
      )
      yield* ctx.session.hook('experimental.ws.receive', (evt) =>
        Effect.sync(() => {
          const body = JSON.parse(evt.frame)
          if (body.type === 'error' || body.type === 'response.failed') stop('provider_inference_error')
          if (body.type === 'codex.rate_limits') {
            record('quota.jsonl', { source: 'native_provider_frame', data: body, time: Date.now() })
            try {
              assertQuotaObservation(body)
            } catch (e) {
              stop((e as Error).message)
            }
          }
          if (body.response?.usage)
            record('provider-usage.jsonl', {
              dispatchID: wsIDs.get(evt.sessionID),
              event: body.type,
              kind: evt.kind,
              sessionID: evt.sessionID,
              model: body.response.model ?? null,
              reasoning: body.response.reasoning ?? null,
              usage: body.response.usage,
              time: Date.now(),
            })
        }),
      )
      yield* ctx.session.hook('retry', (evt) =>
        Effect.sync(() => {
          record('inference.jsonl', {
            event: 'retry',
            attempt: evt.attempt,
            sessionID: evt.sessionID,
            model: evt.model,
            time: Date.now(),
          })
          if (
            /subscription_sharing_(?:usage_limit_exceeded|workplace_individual_usage_limit_exceeded)/.test(
              evt.error.response?.body ?? '',
            )
          )
            stop('quota_exhausted')
          if (fatal) stop(fatal)
        }),
      )
      record('policy-ready.jsonl', {
        location: ctx.location.directory,
        workspaceID: ctx.location.workspaceID,
        time: Date.now(),
      })
    }),
  })
}

export const resolveNativeAuthPreflight = Effect.fn(function* ({
  host,
  sdk,
  sessionID,
  selected,
  stop,
}: any) {
  const current = yield* sdk.sessions.get({ sessionID: sessionID })
  const resolved = yield* Effect.promise(() =>
    host.runtime.runPromise(
      Effect.gen(function* () {
        const catalog = yield* Model.Service
        const info = yield* catalog.get(Provider.ID.make('openai'), Model.ID.make(selected))
        if (!info) stop('requested_model_unavailable')
        if (!info.variants.some((v) => v.id === 'high')) stop('high_variant_unavailable')
        const resolver = yield* SessionRunnerModel.Service
        const model = yield* resolver.resolve(current, () => catalog.available(), {
          kind: 'primary',
          agent: Agent.ID.make('build'),
        })
        assertLiveSettings({ model: model.ref, selected, kind: 'primary', root: sessionID, sessionID })
        const providers = yield* Provider.Service
        const provider = yield* providers.get(Provider.ID.make('openai'))
        const connections = yield* Integration.Service
        const active = yield* connections.connection.active(Integration.ID.make('openai'))
        if (active?.type !== 'credential') stop('subscription_auth_unavailable')
        const credential = yield* Credential.Service.use((c) => c.get(Credential.ID.make(active.id)))
        const base = provider?.settings?.baseURL
        assertLiveRoute(String(base).replace(/\/$/, '') + '/responses', 'http', credential?.value)
        return {
          provider: 'openai',
          model: model.ref.id,
          variant: model.ref.variant,
          method: credential?.value.type === 'oauth' ? credential.value.methodID : null,
          baseURL: base,
          transport: provider?.settings?.transport,
          highAvailable: true,
        }
      }).pipe(
        Effect.provide(LocationServiceMap.Service.get(current.location)),
        Effect.provideService(Scope.Scope, host.runtime.scope),
      ),
    ),
  )
  return resolved
})

export const controllerBudget = (effect: any, seconds: number) =>
  effect.pipe(Effect.scoped, Effect.timeout(`${seconds} seconds`))
