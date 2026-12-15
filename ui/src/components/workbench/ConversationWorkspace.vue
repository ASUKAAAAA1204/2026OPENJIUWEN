<script setup lang="ts">
import { onMounted, onScopeDispose, ref } from 'vue'
import ConversationApproval from './ConversationApproval.vue'
import { conversationRequest } from './conversations'
import { parseExecutionState, streamRunExecution, type ExecutionEvent } from './execution'
import { parseRunContext, type RunContext } from './lifecycle'
import type { Framework, RunPreview } from './model'
import { relatedRun } from './runs'

const emit = defineEmits<{ inspect: [run: RunPreview] }>()
type Conversation = { conversation_id: string; title: string; framework: Framework }
type Round = { ordinal: number; user_text: string; run_id: string; turn_id: string; status: string; events: ExecutionEvent[]; events_truncated: boolean; execution_request_id: string; segment: number; expected_revision: string }
const items = ref<Conversation[]>([]), current = ref<Conversation>(), rounds = ref<Round[]>([])
const nextOffset = ref<number | null>(null), nextBefore = ref<number | null>(null)
const context = ref<RunContext>(), title = ref(''), framework = ref(''), workspace = ref(''), skill = ref(-1)
const draft = ref(''), error = ref(''), busy = ref(false), streaming = ref(false), streamLabel = ref('')
const stopping = ref(false), stopNotice = ref('')
const api = '/api/v27/conversations'
const active = new AbortController()
onScopeDispose(() => active.abort())
const canSend = ref(false)
function detailPath(id: string) { return `${api}/${encodeURIComponent(id)}` }

async function perform(operation: () => Promise<void>) {
  if (busy.value || streaming.value) return
  busy.value = true; error.value = ''
  try { await operation() } catch (cause) {
    if (!active.signal.aborted) error.value = cause instanceof Error ? cause.message : '会话操作未得到确认。'
  } finally { busy.value = false }
}
async function read(id: string, before?: number) {
  const data = await conversationRequest(detailPath(id) + (before === undefined ? '' : '?before=' + before), active.signal) as {
    source: string; conversation: Conversation; rounds: Round[]; next_before?: number | null; can_send: boolean
  }
  if (data.source !== 'ledger' || data.conversation?.conversation_id !== id || !Array.isArray(data.rounds) ||
    typeof data.can_send !== 'boolean') throw new Error('会话响应与当前选择不符。')
  if (before !== undefined && (current.value?.conversation_id !== id ||
    data.rounds.some(round => round.ordinal >= before))) throw new Error('历史分页与当前会话不符。')
  if (data.next_before != null && (!Number.isSafeInteger(data.next_before) || data.next_before < 1 ||
    (before !== undefined && data.next_before >= before))) throw new Error('历史分页游标无效。')
  current.value = data.conversation
  canSend.value = data.can_send
  rounds.value = before === undefined ? data.rounds : [...data.rounds, ...rounds.value]
  nextBefore.value = data.next_before ?? null
  if (before !== undefined) return
  const params = new URLSearchParams(location.hash.slice(1))
  params.set('section', 'Agent 对话')
  params.set('conversation', id)
  window.history.replaceState(null, '', `${location.pathname}${location.search}#${params}`)
}
async function list(offset?: number) {
  const data = await conversationRequest(api + (offset === undefined ? '' : '?offset=' + offset), active.signal) as {
    source: string; items: Conversation[]; next_offset?: number | null
  }
  if (data.source !== 'ledger' || !Array.isArray(data.items)) throw new Error('无法核对会话列表。')
  if (data.next_offset != null && (!Number.isSafeInteger(data.next_offset) || data.next_offset <= (offset ?? 0))) throw new Error('会话分页偏移无效。')
  items.value = offset === undefined ? data.items :
    [...new Map([...items.value, ...data.items].map(item => [item.conversation_id, item])).values()]
  nextOffset.value = data.next_offset ?? null
}
async function initialize() {
  await list()
  context.value = parseRunContext(await conversationRequest('/api/v27/run-context', active.signal))
  if (!current.value) {
    const selected = new URLSearchParams(location.hash.slice(1)).get('conversation')
    // A link to a conversation outside the current list page still goes through owner authorization.
    const id = selected ?? items.value[0]?.conversation_id
    if (id) await read(id)
  }
}
async function create() {
  const selectedSkill = context.value?.skills[skill.value]
  if (!context.value?.can_create || !selectedSkill || !title.value.trim() || !framework.value || !workspace.value) return
  await perform(async () => {
    const data = await conversationRequest(api, active.signal, { request_id: crypto.randomUUID(), title: title.value.trim(),
      framework: framework.value, workspace_id: workspace.value, skill_id: selectedSkill.id,
      skill_version: selectedSkill.version, expected_context_revision: context.value!.revision }) as { conversation: Conversation }
    await read(data.conversation.conversation_id)
    items.value = [data.conversation, ...items.value]
    title.value = ''
  })
}
async function connect(round: Round) {
  streaming.value = true; streamLabel.value = '正在接收回复…'
  try {
    await streamRunExecution({ runId: round.run_id, task: round.user_text, segment: round.segment,
      requestId: round.execution_request_id, expectedExecutionRevision: round.expected_revision }, active.signal,
    event => {
      const target = rounds.value.find(item => item.turn_id === round.turn_id)
      if (target && !target.events.some(item => item.seq === event.seq)) {
        target.events.push(event); target.events.sort((a, b) => a.seq - b.seq)
      }
    }, () => { streamLabel.value = '连接中断，正在尝试续读…' }, 0, round.turn_id)
  } finally { streaming.value = false; streamLabel.value = '' }
}
const pendingSend = ref<{ id: string; text: string; request_id: string }>()
async function send() {
  const id = current.value?.conversation_id, text = draft.value.trim()
  if (!id || !text || !canSend.value) return
  await perform(async () => {
    const saved = pendingSend.value
    const request_id = saved?.id === id && saved.text === text ? saved.request_id : crypto.randomUUID()
    pendingSend.value = { id, text, request_id }
    const data = await conversationRequest(detailPath(id) + '/rounds', active.signal, { request_id, text }) as { conversation_id: string; turn_id: string }
    if (data.conversation_id !== id) throw new Error('发送回执与当前会话不符。')
    draft.value = ''; pendingSend.value = undefined
    await read(id)
    const round = rounds.value.find(item => item.turn_id === data.turn_id)
    if (!round) throw new Error('未找到已登记轮次，请刷新核对。')
    try { await connect(round) } finally { if (!active.signal.aborted) await read(id) }
  })
}
function resume(round: Round) {
  const id = current.value?.conversation_id
  if (!id) return
  void perform(async () => { try { await connect(round) } finally { if (!active.signal.aborted) await read(id) } })
}
async function stop(round: Round) {
  if (stopping.value) return
  stopping.value = true; error.value = ''; stopNotice.value = ''
  const id = current.value?.conversation_id
  const base = '/api/v27/runs/' + encodeURIComponent(round.run_id)
  try {
    const state = parseExecutionState(await conversationRequest(
      base + '/execution-state?segment=' + round.segment, active.signal), round.run_id, round.segment)
    if (state.status !== 'active' || state.request_id !== round.execution_request_id)
      throw new Error('当前轮已变化，未提交停止。请刷新核对。')
    const request_id = crypto.randomUUID()
    const result = await conversationRequest(base + '/cancel', active.signal, {
      request_id, expected_segment: round.segment, expected_execution_revision: state.revision,
      reason: '用户从对话停止本轮',
    }) as { request_id: string; run_id: string; turn_id: string; status: string }
    if (result.request_id !== request_id || result.run_id !== round.run_id || result.turn_id !== round.turn_id ||
      !['cancelling', 'cancelled'].includes(result.status)) throw new Error('停止回执未能核对，请刷新。')
    stopNotice.value = '已登记停止请求；已完成的操作不会撤销。'
    if (!streaming.value && id) await read(id)
  } catch (cause) {
    if (!active.signal.aborted) error.value = cause instanceof Error ? cause.message : '停止结果未知，请刷新核对。'
  } finally { stopping.value = false }
}
onMounted(() => void perform(initialize))
</script>

<template>
  <main class="task-workspace" aria-label="Agent 对话">
    <h1>Agent 对话</h1>
    <p>历史按会话保存；已完成的轮次会作为前文交给模型，失败轮次不进入上下文。</p>
    <button type="button" class="secondary" :disabled="busy" @click="perform(initialize)">刷新会话列表</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="streamLabel" role="status">{{ streamLabel }}</p>
    <p v-if="stopNotice" role="status">{{ stopNotice }}</p>
    <nav aria-label="我的会话">
      <button v-for="item in items" :key="item.conversation_id" type="button" class="secondary" :disabled="busy"
        :aria-current="item.conversation_id === current?.conversation_id ? 'true' : undefined"
        @click="perform(() => read(item.conversation_id))">{{ item.title }}</button>
    </nav>
    <button v-if="nextOffset !== null" type="button" class="secondary" :disabled="busy"
      @click="perform(() => list(nextOffset!))">加载更多会话</button>
    <details v-if="context?.can_create">
      <summary>新建会话</summary>
      <form @submit.prevent="create">
        <label>会话名称 <input v-model="title" maxlength="160" required /></label>
        <label for="conversation-framework">框架</label><select id="conversation-framework" v-model="framework" required><option value="">请选择</option><option v-for="entry in context.frameworks" :key="entry.name" :disabled="!entry.available" :value="entry.name">{{ entry.name }}</option></select>
        <label for="conversation-workspace">工作目录</label><select id="conversation-workspace" v-model="workspace" required><option value="">请选择</option><option v-for="entry in context.workspaces" :key="entry.id" :value="entry.id">{{ entry.id }}</option></select>
        <label for="conversation-skill">Skill</label><select id="conversation-skill" v-model="skill"><option :value="-1">请选择</option><option v-for="(entry, index) in context.skills" :key="entry.id + ':' + entry.version" :value="index">{{ entry.id }} · {{ entry.version }}</option></select>
        <button type="submit" class="primary" :disabled="busy || skill < 0">创建会话</button>
      </form>
    </details>
    <section v-if="current" :aria-label="current.title">
      <h2>{{ current.title }}</h2>
      <button type="button" class="secondary" :disabled="busy" @click="perform(() => read(current!.conversation_id))">刷新当前会话</button>
      <button v-if="nextBefore !== null" type="button" class="secondary" :disabled="busy"
        @click="perform(() => read(current!.conversation_id, nextBefore!))">加载更早消息</button>
      <article v-for="round in rounds" :key="round.turn_id" class="detail-panel">
        <h3>第 {{ round.ordinal }} 轮 · {{ round.status }}</h3>
        <p>{{ round.user_text }}</p>
        <p v-if="round.events_truncated">此处只显示近期事件，完整记录请查看运行账本。</p>
        <template v-for="event in round.events" :key="event.seq">
          <p v-if="event.type === 'assistant_delta'" style="white-space: pre-wrap; overflow-wrap: anywhere">{{ event.text }}</p>
          <p v-else-if="event.type === 'tool_intent'">{{ event.tool_name }} · {{ event.gate }} · {{ event.summary }}</p>
          <ConversationApproval v-else-if="event.type === 'approval_requested'" :approval-id="event.approval_id"
            :run-id="round.run_id" :decision-id="event.decision_id" :turn-status="round.status" />
          <p v-else-if="event.type === 'tool_result'">{{ event.status }} · {{ event.summary }}</p>
          <p v-else-if="event.type === 'turn_cancel_requested'">已请求停止 · {{ event.reason }}</p>
          <p v-else-if="event.type === 'turn_failed'">{{ event.message }}</p>
        </template>
        <button v-if="['starting','active','awaiting_approval'].includes(round.status)" type="button" class="secondary" :disabled="busy" @click="resume(round)">续读此轮</button>
        <button v-if="['starting','active','awaiting_approval'].includes(round.status)" type="button" class="secondary"
          :disabled="stopping || (busy && !streaming)" @click="stop(round)">停止当前轮</button>
        <button type="button" class="secondary" @click="emit('inspect', relatedRun(round.run_id, current.framework))">查看运行账本</button>
      </article>
      <form @submit.prevent="send">
        <label>发送消息 <textarea v-model="draft" maxlength="2000" rows="3" required /></label>
        <button type="submit" class="primary" :disabled="busy || !canSend || !draft.trim()">发送</button>
      </form>
    </section>
  </main>
</template>
