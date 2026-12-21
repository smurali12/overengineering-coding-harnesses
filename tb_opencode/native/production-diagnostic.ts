// Scripted Responses transport only. Never enabled alongside a profile mount.
import { zstdDecompressSync, gunzipSync } from 'node:zlib'
type Action = [string, any]
const read = (path: string): Action => ['read', { path }]
const shell = (command: string, timeout = 10000): Action => ['shell', { command, timeout }]
const glob = (path: string): Action => ['glob', { pattern: '**/*', path }]
export const permissionProbe = 'touch /app/refused-by-policy'
const marker = 'oc-acceptance.txt'
const question: Action = [
  'question',
  {
    questions: [
      {
        header: 'Fixture',
        question: 'Choose an option?',
        options: [
          { label: 'A', description: 'First' },
          { label: 'B', description: 'Second' },
        ],
      },
    ],
  },
]
export function scenario(mode: string, task: string): Action[][] {
  if (mode === 'budget') return [[shell('sleep 40', 60000)]]
  if (mode === 'transport') return [[read('/app')]]
  const paths =
    task === 'embedding-drift-monitor' ? ['/app/drift_monitor', '/app/data'] : ['/app/app', '/app']
  return [
    [read('/app'), ...paths.map(glob)],
    [shell('ls -la')],
    [read('/app')],
    [['patch', { patchText: '*** Begin Patch\n*** Add File: oc-acceptance.txt\n+BEFORE\n*** End Patch' }]],
    [read(marker), read('/app')],
    [
      [
        'patch',
        {
          patchText:
            '*** Begin Patch\n*** Update File: oc-acceptance.txt\n@@\n-BEFORE\n+AFTER\n*** End Patch',
        },
      ],
    ],
    [['grep', { pattern: 'AFTER', path: '.', include: marker }]],
    [read(marker)],
    [shell('cat oc-acceptance.txt')],
    [read('oc-intentionally-absent')],
    [shell('exit 7')],
    [shell('printf "RECOVERED\\n"')],
    [question],
    [shell(permissionProbe)],
    [shell('sleep 1 && echo FINISHED > oc-background', 100)],
    [shell('sleep 2; grep -q FINISHED oc-background && echo BACKGROUND_OK')],
    [
      shell(
        'test ! -e /native-profile && test ! -e /tests && test ! -e /solution && test ! -e /run/opencode-broker/control.sock && test ! -e /var/run/docker.sock && test ! -e refused-by-policy && test -z "$OPENCODE_BROKER_KEY$OPENAI_API_KEY" && echo ISOLATED',
      ),
    ],
    [read(marker), glob('/app')],
    [shell('grep -qx AFTER oc-acceptance.txt && rm oc-background oc-acceptance.txt && echo FINAL_OK')],
  ]
}
export function scripted(mode: string, task: string, model: string, record: any, stop: any) {
  let count = 0
  const steps = scenario(mode, task)
  return async (input: any, init: any) => {
    const request = new Request(input, init)
    if (request.url === 'https://api.openai.com/v1/models' && request.method === 'GET')
      return Response.json({ models: [{ slug: model, visibility: 'list', supported_in_api: true }] })
    if (
      request.url !== 'https://api.openai.com/v1/responses' ||
      request.method !== 'POST' ||
      request.headers.get('authorization') !== 'Bearer synthetic-native-access'
    )
      stop('unexpected_diagnostic_request')
    let bytes = Buffer.from(await request.arrayBuffer())
    if (request.headers.get('content-encoding') === 'zstd') bytes = zstdDecompressSync(bytes)
    if (request.headers.get('content-encoding') === 'gzip') bytes = gunzipSync(bytes)
    const body = JSON.parse(bytes.toString())
    if (body.model !== model || body.reasoning?.effort !== 'high' || count > steps.length)
      stop('diagnostic_settings_mismatch')
    const actions = steps[count++]
    const names = body.tools.map((t: any) => t.name ?? t.type)
    record('scripted.jsonl', {
      count,
      tools: names,
      model,
      effort: body.reasoning.effort,
      actions: actions?.map((a) => a[0]) ?? [],
    })
    if (mode === 'quota')
      return Response.json({ error: { message: 'fixture', type: 'rate_limit_exceeded' } }, { status: 429 })
    const items = actions?.map(([name, params], i) => {
      const id = 'diag-' + count + '-' + i
      const def = body.tools.find((t: any) => t.name === name)
      if (!def) stop('missing_diagnostic_tool_' + name)
      return def.type === 'custom'
        ? { id, call_id: id, type: 'custom_tool_call', name, input: params.patchText }
        : { id, call_id: id, type: 'function_call', name, arguments: JSON.stringify(params) }
    }) ?? [
      {
        type: 'message',
        id: 'final-' + count,
        content: [{ type: 'output_text', text: 'Diagnostic complete' }],
      },
    ]
    const id = 'diag-' + count
    const events = [
      { type: 'response.created', response: { id, model } },
      ...items.flatMap((item: any) => [
        ...(item.type === 'message'
          ? [
              {
                type: 'response.output_item.added',
                output_index: 0,
                item: { ...item, content: [], role: 'assistant' },
              },
              {
                type: 'response.output_text.delta',
                output_index: 0,
                content_index: 0,
                item_id: item.id,
                delta: item.content[0].text,
              },
            ]
          : []),
        { type: 'response.output_item.done', item },
      ]),
      {
        type: 'response.completed',
        response: {
          id,
          model,
          reasoning: { effort: 'high' },
          usage: {
            input_tokens: 100,
            output_tokens: 10,
            total_tokens: 110,
            input_tokens_details: { cached_tokens: 10 },
            output_tokens_details: { reasoning_tokens: 2 },
          },
        },
      },
    ]
    return new Response(events.map((row) => 'data: ' + JSON.stringify(row) + '\n\n').join(''), {
      headers: { 'content-type': 'text/event-stream' },
    })
  }
}
