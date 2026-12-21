import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  assertLiveRoute,
  assertLiveSettings,
  assertNativeOAuth,
  assertProviderStatus,
  assertQuotaObservation,
  nativeAuthFailureCategory,
} from '../native/native-live-policy.mjs'

test('native subscription route only; no paid endpoint or redirect target', () => {
  assertLiveRoute('https://chatgpt.com/backend-api/codex/responses')
  assertLiveRoute('wss://chatgpt.com/backend-api/codex/responses', 'websocket')
  for (const url of [
    'https://api.openai.com/v1/responses',
    'https://chatgpt.com.evil/responses',
    'http://chatgpt.com/backend-api/codex/responses',
    'https://chatgpt.com/backend-api/codex/responses?x=1',
  ])
    assert.throws(() => assertLiveRoute(url))
})
test('primary wire identity and effort enforced; native auxiliaries observed unchanged', () => {
  const evt = {
    model: { providerID: 'openai', id: 'gpt-6-sol', variant: 'high' },
    selected: 'gpt-6-sol',
    kind: 'primary',
    root: 'root',
    sessionID: 'root',
  }
  assert.equal(
    assertLiveSettings({ ...evt, body: { model: 'gpt-6-sol', reasoning: { effort: 'high' } } }).primary,
    true,
  )
  assert.throws(() =>
    assertLiveSettings({ ...evt, body: { model: 'gpt-6.2-sol', reasoning: { effort: 'high' } } }),
  )
  assert.throws(() =>
    assertLiveSettings({ ...evt, body: { model: 'gpt-6-sol', reasoning: { effort: 'low' } } }),
  )
  const body = { model: 'gpt-6-sol', reasoning: { effort: 'low' } }
  assert.equal(
    assertLiveSettings({ ...evt, kind: 'title', model: { ...evt.model, variant: 'low' }, body }).wireEffort,
    'low',
  )
  assert.equal(body.reasoning.effort, 'low')
})
test('native refresh eligibility differs from invalid metadata and provider rejection', () => {
  const oauth = {
    type: 'oauth',
    methodID: 'chatgpt-browser',
    access: 'synthetic',
    expires: Date.now() + 3600000,
  }
  assertNativeOAuth(oauth)
  assert.throws(() => assertNativeOAuth({ ...oauth, type: 'key' }))
  assertNativeOAuth({ ...oauth, expires: Date.now() + 60000 })
  assertNativeOAuth({ ...oauth, expires: 0 })
  assert.throws(() => assertNativeOAuth({ ...oauth, expires: NaN }), /expiration_invalid/)
  for (const status of [301, 401, 403, 429]) assert.throws(() => assertProviderStatus(status))
  assertProviderStatus(200)
})

test('in-band primary effort changes are rejected', () => {
  assert.throws(() =>
    assertLiveSettings({
      model: { providerID: 'openai', id: 'gpt-6-sol', variant: 'high' },
      selected: 'gpt-6-sol',
      kind: 'primary',
      root: 'root',
      sessionID: 'root',
      body: {
        model: 'gpt-6-sol',
        reasoning: { effort: 'high' },
        input: [{ type: 'configuration_update', reasoning: { effort: 'low' } }],
      },
    }),
  )
})

test('reported quota exhaustion or credits fail closed', () => {
  assertQuotaObservation({ rate_limits: { primary: { used_percent: 15 }, secondary: { used_percent: 58 } } })
  assert.throws(() =>
    assertQuotaObservation({
      rate_limits: { primary: { used_percent: 100 }, secondary: { used_percent: 58 } },
    }),
  )
  assert.throws(() => assertQuotaObservation({ credits: { has_credits: true } }))
})

test('token sharing native OAuth uses API Responses without allowing API-key fallback', () => {
  const sharing = {
    type: 'oauth',
    methodID: 'chatgpt-token-sharing',
    access: 'synthetic',
    expires: Date.now() + 3600000,
    metadata: { clientID: 'synthetic-client' },
  }
  assertNativeOAuth(sharing)
  assertLiveRoute('https://api.openai.com/v1/responses', 'http', sharing)
  assert.throws(() =>
    assertLiveRoute('https://api.openai.com/v1/responses', 'http', { methodID: 'chatgpt-browser' }),
  )
  assert.throws(() => assertLiveRoute('https://chatgpt.com/backend-api/codex/responses', 'http', sharing))
  assert.throws(() => assertLiveRoute('https://api.openai.com/v1/responses/compact', 'http', sharing))
  assert.throws(() => assertLiveRoute('wss://api.openai.com/v1/responses', 'websocket', sharing))
  assert.throws(() => assertNativeOAuth({ ...sharing, type: 'key' }))
})

test('native authentication resolution reports reauthentication only for confirmed expiry/revocation', () => {
  assert.equal(
    nativeAuthFailureCategory({
      cause: new Error('This ChatGPT sign-in has expired or was revoked. Connect again.'),
    }),
    'native_auth_reauthentication_required',
  )
  assert.equal(
    nativeAuthFailureCategory(new Error('connection unavailable')),
    'native_auth_resolution_failed',
  )
})
