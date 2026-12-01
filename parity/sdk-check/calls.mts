// Calls the Service API of a target through sdks/nodejs-client (MIT), the way an integrator would.
// Run by `bin/parity sdk-check`, which prepares the SDK copy and the apps: node calls.mts <config.json>.
// Prints one JSON line per call: {call, ok, status, shape} with ids and timestamps masked, so the
// outputs of Dify and HCC-BE can be compared line by line.
import { readFileSync } from 'node:fs'
import { ChatClient, CompletionClient, WorkflowClient } from './sdk/src/index.ts'

const config = JSON.parse(readFileSync(process.argv[2], 'utf8'))
const user = config.user as string
const results: unknown[] = []

const mask = (value: unknown, key = ''): unknown => {
  if (Array.isArray(value)) return value.map((v) => mask(v))
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b))
      .map(([k, v]) => [k, mask(v, k)]))
  }
  if (typeof value === 'string') {
    if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value)) return '<id>'
    if (key === 'answer' || key === 'text' || key.endsWith('_url') || key === 'url') return '<text>'
    return value
  }
  if (typeof value === 'number' && (key.endsWith('_at') || key.includes('latency') || key.includes('elapsed') || key.endsWith('_time'))) return '<n>'
  return value
}

const shape = (value: unknown): unknown => {
  if (Array.isArray(value)) return value.length ? [shape(value[0])] : []
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b))
      .map(([k, v]) => [k, shape(v)]))
  }
  return value === null ? null : typeof value
}

async function call(name: string, run: () => Promise<any>, keep = false): Promise<any> {
  try {
    const response = await run()
    if (response && typeof response[Symbol.asyncIterator] === 'function') {
      const events: string[] = []
      let last: any = null
      for await (const event of response) {
        const data = (event as any).data
        if (data && typeof data === 'object' && data.event && data.event !== 'ping') {
          events.push(data.event)
          last = data
        }
      }
      results.push({ call: name, ok: true, status: response.status, events })
      return last
    }
    results.push({ call: name, ok: true, status: response.status, shape: keep ? mask(response.data) : shape(response.data) })
    return response.data
  } catch (error: any) {
    results.push({ call: name, ok: false, status: error?.statusCode ?? error?.status ?? null, error: error?.name,
      code: error?.responseBody?.code ?? null, message: error?.responseBody?.message ?? null })
    return null
  }
}

const chat = new ChatClient(config.chat_key, config.base)
const completion = new CompletionClient(config.completion_key, config.base)
const workflow = new WorkflowClient(config.workflow_key, config.base)

await call('getRoot', () => chat.getRoot(), true)
await call('getInfo', () => chat.getInfo(user), true)
await call('getApplicationParameters', () => chat.getApplicationParameters(user), true)
await call('getMeta', () => chat.getMeta(user), true)
await call('getSite', () => chat.getSite(user), true)
const first = await call('createChatMessage blocking', () => chat.createChatMessage({ name: 'An' }, 'Xin chào', user, false, null))
await new Promise((r) => setTimeout(r, 1500))
await call('createChatMessage streaming', () => chat.createChatMessage({ name: 'An' }, 'Bạn tên gì?', user, true, first?.conversation_id))
const conversations = await call('getConversations', () => chat.getConversations(user, null, 20, '-updated_at'))
const conversationId = conversations?.data?.[0]?.id ?? first?.conversation_id
const messages = await call('getConversationMessages', () => chat.getConversationMessages(user, conversationId, null, 20))
const messageId = messages?.data?.[0]?.id ?? first?.message_id
await call('messageFeedback', () => chat.messageFeedback(messageId, 'like', user, 'tốt'), true)
await call('getAppFeedbacks', () => chat.getAppFeedbacks(1, 20))
await call('getSuggested', () => chat.getSuggested(messageId, user), true)
await call('renameConversation', () => chat.renameConversation(conversationId, 'Đổi tên', user, false))
await call('getConversationVariables (chat app)', () => chat.getConversationVariables(conversationId, user))
const form = new FormData()
form.append('file', new Blob(['Ghi chú thử'], { type: 'text/plain' }), 'ghi-chu.txt')
await call('fileUpload', () => chat.fileUpload(form, user))
await call('stopChatMessage', () => chat.stopChatMessage('unknown-task', user), true)
await call('deleteConversation', () => chat.deleteConversation(conversationId, user))
await call('createCompletionMessage blocking', () => completion.createCompletionMessage({ query: 'Xin chào' }, user, false))
await call('createCompletionMessage streaming', () => completion.createCompletionMessage({ query: 'Cảm ơn' }, user, true))
const run = await call('workflow run blocking', () => workflow.run({ name: 'Bảo' }, user, false))
await call('workflow run streaming', () => workflow.run({ name: 'Cúc' }, user, true))
await call('workflow getRun', () => workflow.getRun(run?.workflow_run_id))
await call('workflow getLogs', () => workflow.getLogs({ page: 1, limit: 20 }))
await call('workflow stop', () => workflow.stop('unknown-task', user), true)

for (const line of results) console.log(JSON.stringify(line))
