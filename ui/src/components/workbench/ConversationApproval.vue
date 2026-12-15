<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useApprovals } from './approvals'

const props = defineProps<{ approvalId: string; runId: string; decisionId: string; turnStatus: string }>()
const { items, loading, submitting, error, stale, expired, load, answer } = useApprovals()
const checked = ref(false), note = ref('')
const item = computed(() => items.value.find(entry => entry.approval_id === props.approvalId &&
  entry.run_id === props.runId && entry.decision_id === props.decisionId))
const label = { pending: '等待审批', approved: '已批准', rejected: '已拒绝', timeout: '服务端已超时处置', cancelled: '已随运行取消' }
watch(() => item.value?.revision, () => { checked.value = false; note.value = '' })
watch(() => props.turnStatus, status => {
  if (['completed', 'failed', 'cancelled', 'unknown', 'review'].includes(status) && !submitting.value) void load()
})
async function resolve(result: 'approve' | 'reject') {
  if (item.value) await answer(item.value, result, note.value, checked.value)
}
</script>

<template>
  <section class="approval-card" aria-label="对话内工具审批">
    <h4>工具审批 · {{ approvalId }}</h4>
    <p v-if="error" role="alert">{{ error }}</p>
    <button type="button" class="secondary" :disabled="loading || submitting" @click="load()">刷新此审批</button>
    <p v-if="loading" role="status">正在核对审批…</p>
    <p v-else-if="!item">当前账号无法读取此审批，或审批不在队列中。</p>
    <template v-else>
      <p role="status">{{ expired(item) ? '已过期，等待服务端处置' : label[item.status] }}</p>
      <p>{{ item.tool_name }} · {{ item.scope }}</p>
      <details><summary>参数摘要与时限</summary><p>{{ item.args_digest }}</p><p>截止 {{ item.expires_at }} · 超时 {{ item.timeout_policy }}</p></details>
      <template v-if="item.status === 'pending' && item.can_respond && !expired(item)">
        <label><input v-model="checked" type="checkbox" :disabled="submitting || stale" /> 已核对操作范围和参数</label>
        <label>审批说明（拒绝必填） <textarea v-model="note" maxlength="2000" :disabled="submitting || stale" /></label>
        <button type="button" class="primary" :disabled="!checked || submitting || stale" @click="resolve('approve')">批准此工具</button>
        <button type="button" class="secondary" :disabled="!checked || !note.trim() || submitting || stale" @click="resolve('reject')">拒绝此工具</button>
      </template>
    </template>
  </section>
</template>
