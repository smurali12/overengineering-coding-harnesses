// Enforcement only: never mutates native request settings or credentials.
export function assertLiveRoute(
  destination,
  transport = 'http',
  credential = { methodID: 'chatgpt-browser' },
) {
  const url = new URL(destination)
  const sharing = credential.methodID === 'chatgpt-token-sharing'
  if (!['chatgpt-browser', 'chatgpt-headless', 'chatgpt-token-sharing'].includes(credential.methodID))
    throw new Error('subscription_route_rejected')
  const protocol = transport === 'websocket' ? 'wss:' : 'https:'
  const approved = sharing
    ? transport === 'http' && url.host === 'api.openai.com' && url.pathname === '/v1/responses'
    : url.host === 'chatgpt.com' &&
      ['/backend-api/codex/responses', '/backend-api/codex/responses/compact'].includes(url.pathname)
  if (url.protocol !== protocol || !approved || url.username || url.password || url.search || url.hash)
    throw new Error('subscription_route_rejected')
}
export function assertLiveSettings({ model, selected, kind, root, sessionID, body }) {
  if (model.providerID !== 'openai') throw new Error('provider_substitution')
  const primary = kind === 'primary' && sessionID === root
  if (primary && (model.id !== selected || model.variant !== 'high'))
    throw new Error('primary_model_substitution')
  if (body && body.model !== model.id) throw new Error('wire_model_substitution')
  if (primary && body && body.reasoning?.effort !== 'high') throw new Error('primary_effort_substitution')
  if (
    primary &&
    Array.isArray(body?.input) &&
    body.input.some(
      (item) =>
        item?.type === 'configuration_update' && item.reasoning?.effort && item.reasoning.effort !== 'high',
    )
  )
    throw new Error('primary_effort_update_rejected')
  return {
    primary,
    kind,
    model: model.id,
    variant: model.variant ?? null,
    wireEffort: body?.reasoning?.effort ?? null,
  }
}
export function assertNativeOAuth(credential) {
  if (
    credential?.type !== 'oauth' ||
    !['chatgpt-browser', 'chatgpt-headless', 'chatgpt-token-sharing'].includes(credential.methodID) ||
    !credential.access
  )
    throw new Error('subscription_auth_unavailable')
  if (credential.methodID === 'chatgpt-token-sharing' && typeof credential.metadata?.clientID !== 'string')
    throw new Error('subscription_sharing_metadata_invalid')
  // Match OpenCode Credential.expiring: zero means unknown lifetime; otherwise
  // native connection.resolve is responsible for refreshing within five minutes.
  if (credential.expires !== 0 && (!Number.isFinite(credential.expires) || credential.expires < 0))
    throw new Error('subscription_auth_expiration_invalid')
}
export function assertProviderStatus(status) {
  if ([401, 403, 429].includes(status))
    throw new Error(status === 429 ? 'quota_exhausted' : 'subscription_auth_rejected')
  if (status >= 300 && status < 400) throw new Error('provider_redirect_rejected')
}

export function assertQuotaObservation(value) {
  if (!value || typeof value !== 'object') return
  for (const [key, item] of Object.entries(value)) {
    if (
      ['used_percent', 'usedPercent', 'used_percentage'].includes(key) &&
      typeof item === 'number' &&
      item >= 100
    )
      throw new Error('quota_exhausted')
    if (['ordinaryUsageAllowed', 'ordinary_usage_allowed'].includes(key) && item === false)
      throw new Error('ordinary_usage_denied')
    if (['hasCredits', 'has_credits'].includes(key) && item === true) throw new Error('credits_present')
    if (item && typeof item === 'object') assertQuotaObservation(item)
  }
}

export function nativeAuthFailureCategory(error) {
  for (let depth = 0; error && depth < 5; depth++, error = error.cause) {
    const message = String(error.message ?? '')
    if (error.constructor?.name === 'SignInExpired' || /sign-in has expired or was revoked/i.test(message))
      return 'native_auth_reauthentication_required'
    if (error.constructor?.name === 'TimeoutError') return 'native_auth_network_timeout'
  }
  return 'native_auth_resolution_failed'
}
