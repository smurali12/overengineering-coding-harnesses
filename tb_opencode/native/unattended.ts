import { SessionRestart } from '@opencode/core/session/execution/restart'
import { Effect, Layer } from 'effect'

// Each controller owns a fresh attempt. Never drain the profile's old sessions
// or jobs during ServerFetch.serve. Keep their claims intact for their owner.
export const freshAttemptBoot = (record: (name: string, row: unknown) => void) =>
  SessionRestart.node.replace(
    Layer.succeed(SessionRestart.Service, {
      resumeSuspendedSessions: Effect.sync(() =>
        record('session-startup.jsonl', {
          event: 'prior_session_recovery_disabled',
          time: Date.now(),
        }),
      ),
    }),
  )

// Same feedback and decisions as packages/cli/src/run/noninteractive.ts (auto=false).
// The process owns exactly one fresh server, including its child sessions.
export function responseFor(event: any) {
  const data = event.data
  if (event.type === 'permission.asked')
    return {
      kind: 'reject',
      input: {
        sessionID: data.sessionID,
        requestID: data.id,
        decision: 'reject',
        message:
          'This non-interactive run cannot ask the user for permission, so the request was rejected. Continue without this action.',
      },
    }
  if (event.type !== 'form.created') return
  const form = data.form
  if (form.sessionID === 'global' || form.metadata?.kind !== 'question') return { kind: 'unsupported' }
  return {
    kind: 'cancel',
    input: {
      sessionID: form.sessionID,
      formID: form.id,
      message:
        'This non-interactive run cannot ask the user questions, so the question was cancelled. Continue without an answer; make reasonable assumptions and state them.',
    },
  }
}
