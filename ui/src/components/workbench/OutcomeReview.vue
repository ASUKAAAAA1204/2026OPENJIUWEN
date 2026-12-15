<script setup lang="ts">
import { onScopeDispose, ref } from 'vue'
import { outcomeReviewRequest } from './outcomeReview'

const props = defineProps<{ runId: string; segment: number; locked?: boolean }>()
type Review = { revision: string; state: 'open' | 'degraded'; reviewId: string; turnId: string }
const review = ref<Review | null>(null)
const message = ref(''), error = ref(''), busy = ref(false), finding = ref('')
const evidence = ref(''), reason = ref(''), checked = ref(false), stopped = ref(false)
let active: AbortController | undefined
onScopeDispose(() => active?.abort())

async function operate(submit: boolean) {
  if (busy.value || props.locked) return
  const current = review.value
  if (submit && (!current || !evidence.value.trim() || !reason.value.trim() ||
    !['confirmed_no_effect', 'effect_present'].includes(finding.value) || !checked.value || !stopped.value)) return
  const controller = new AbortController()
  active = controller
  const signal = controller.signal, timeout = setTimeout(() => controller.abort(), 12000)
  const requestId = crypto.randomUUID()
  busy.value = true; error.value = ''; message.value = ''; review.value = null
  try {
    const data = await outcomeReviewRequest(props.runId, signal, requestId, submit && current ? {
      expected_revision: current.revision, expected_segment: props.segment, expected_state: current.state,
      review_id: current.reviewId, turn_id: current.turnId, finding: finding.value,
      evidence_ref: evidence.value.trim(), reason: reason.value.trim(),
      confirmed_all_effects_checked: checked.value, confirmed_original_worker_stopped: stopped.value,
    } : undefined)
    if (submit) {
      if (data?.source !== 'ledger' || data.request_id !== requestId || !data.audit_id ||
        data.turn_id !== current?.turnId || data.finding !== finding.value ||
        data.snapshot?.run?.id !== props.runId || data.snapshot?.run?.segment !== props.segment) throw new Error('复核回执无法确认，请重新读取。')
      message.value = data.finding === 'confirmed_no_effect'
        ? '复核已记账。若有恢复权限，可在生命周期区重新读取后恢复到新段。'
        : '复核已记账：存在副作用，不允许恢复执行。'
      return
    }
    if (data?.source !== 'ledger' || data.run_id !== props.runId || data.segment !== props.segment ||
      typeof data.revision !== 'string' || !data.revision || typeof data.can_review !== 'boolean') throw new Error('复核状态与当前运行不匹配。')
    if (!data.can_review) { message.value = data.review ? '当前不能提交复核，请由授权人员处理。' : '当前没有待处理的未知结果复核。'; return }
    if (!['open', 'degraded'].includes(data.state) || typeof data.review?.review_id !== 'string' ||
      !data.review.review_id || typeof data.review.turn_id !== 'string' || !data.review.turn_id) throw new Error('复核状态缺少当前轮次绑定。')
    checked.value = false; stopped.value = false
    review.value = { revision: data.revision, state: data.state, reviewId: data.review.review_id, turnId: data.review.turn_id }
  } catch (cause) {
    error.value = signal.aborted ? '复核请求未得到确认，请重新读取。' : cause instanceof Error ? cause.message : '无法确认复核结果。'
  } finally { clearTimeout(timeout); busy.value = false }
}
</script>

<template>
  <section class="execution-handoff" aria-label="未知结果人工复核">
    <h3>未知结果人工复核</h3>
    <button type="button" class="secondary" :disabled="busy || locked" @click="operate(false)">读取待复核记录</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <form v-if="review" @submit.prevent="operate(true)">
      <p class="muted">{{ review.reviewId }} · {{ review.turnId }}。复核不会启动执行；无法确认时请保持待核对。</p>
      <p><label>复核结论 <select v-model="finding" required>
        <option value="">请选择</option>
        <option value="confirmed_no_effect">确认无副作用</option>
        <option value="effect_present">确认已产生副作用</option>
      </select></label></p>
      <p><label>证据编号或位置 <input v-model.trim="evidence" required maxlength="512" /></label></p>
      <p><label>复核说明 <textarea v-model.trim="reason" required maxlength="2000" /></label></p>
      <p><label><input v-model="stopped" type="checkbox" required /> 已确认原执行进程停止</label></p>
      <p><label><input v-model="checked" type="checkbox" required /> 已核对该轮全部外部副作用</label></p>
      <button type="submit" class="primary" :disabled="busy || locked">提交人工复核</button>
    </form>
  </section>
</template>
