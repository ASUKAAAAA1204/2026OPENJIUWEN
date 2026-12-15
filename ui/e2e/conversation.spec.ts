import { expect, test } from '@playwright/test'
import { createApprovalDemo } from '../src/components/workbench/approvals'
import { runContextFixture } from '../tests/fixtures/lifecycle'
import { authenticatedSession, testSession } from './helpers/authenticatedSession'

test('对话内审批、续发与刷新历史保持同一会话', async ({ page }) => {
  await authenticatedSession(page)
  const conversation = { conversation_id: 'CONV-TEST', title: '工作对话', framework: 'openJiuwen' }
  const approval = createApprovalDemo(Date.now() + 120000)[0]
  const request = { seq: 2, type: 'approval_requested', turn_id: 'TURN-1',
    approval_id: approval.approval_id, decision_id: approval.decision_id, expires_at: approval.expires_at }
  const first = { ordinal: 1, user_text: '写一份说明。', run_id: approval.run_id,
    turn_id: 'TURN-1', status: 'awaiting_approval', events_truncated: false,
    execution_request_id: 'EXEC-1', segment: 1, expected_revision: '1', events: [request] }
  const reply = { seq: 2, type: 'assistant_delta', turn_id: 'TURN-2', text: '已收到追问。' }
  const terminal = { seq: 3, type: 'turn_completed', turn_id: 'TURN-2', run_state: 'open' }
  let approved = false, submitted = false, finished = false
  const resolved = () => ({ ...approval, status: 'approved', revision: 'v2', response: {
    approver_id: 'test-user', approve_ts: new Date().toISOString(), approved_args_digest: approval.args_digest,
    approve_result: 'approve', content_hash: null, note: '',
  } })
  await page.route('**/api/v27/run-context', route => route.fulfill({ json: runContextFixture() }))
  const other = { ...conversation, conversation_id: 'CONV-OTHER', title: '另一会话' }
  await page.route('**/api/v27/conversations', route => route.fulfill({
    json: { source: 'ledger', items: finished ? [other, conversation] : [conversation, other] },
  }))
  await page.route('**/api/v27/conversations/CONV-TEST', route => route.fulfill({ json: {
    source: 'ledger', conversation, rounds: [
      ...(finished ? [] : [{ ...first, status: approved ? 'completed' : first.status }]),
      ...(submitted ? [{ ordinal: 2, user_text: '把标题改一下。', run_id: 'RUN-2', turn_id: 'TURN-2',
        status: finished ? 'completed' : 'starting', events_truncated: false, execution_request_id: 'EXEC-2',
        segment: 1, expected_revision: '1', events: finished ? [reply, terminal] : [] }] : []),
    ], next_before: finished ? 2 : null, can_send: approved && (!submitted || finished),
  } }))
  await page.route('**/api/v27/conversations/CONV-TEST?before=2', route => route.fulfill({ json: {
    source: 'ledger', conversation, rounds: [{ ...first, status: 'completed' }], next_before: null, can_send: true,
  } }))
  await page.route('**/api/v27/approvals', route => route.fulfill({ json: [approved ? resolved() : approval] }))
  await page.route('**/api/v27/approvals/*/respond', async route => {
    const req = route.request(), body = req.postDataJSON()
    expect(req.headers()['x-csrf-token']).toBe(testSession.csrf_token)
    expect(req.headers()['idempotency-key']).toBe(body.request_id)
    expect(body.approved_args_digest).toBe(approval.args_digest)
    expect(body.expected_revision).toBe(approval.revision)
    approved = true
    await route.fulfill({ json: resolved() })
  })
  await page.route('**/api/v27/conversations/CONV-TEST/rounds', async route => {
    const req = route.request(), body = req.postDataJSON()
    expect(req.headers()['idempotency-key']).toBe(body.request_id)
    expect(body.text).toBe('把标题改一下。')
    submitted = true
    await route.fulfill({ json: { conversation_id: conversation.conversation_id, turn_id: 'TURN-2' } })
  })
  await page.route('**/api/v27/runs/RUN-2/execute', async route => {
    expect(route.request().postDataJSON().request_id).toBe('EXEC-2')
    const started = { seq: 1, type: 'turn_started', turn_id: 'TURN-2', run_id: 'RUN-2', segment: 1 }
    finished = true
    await route.fulfill({ headers: { 'content-type': 'text/event-stream', 'x-turn-id': 'TURN-2' },
      body: [started, reply, terminal].map(item => `id: ${item.seq}\nevent: run_event\ndata: ${JSON.stringify(item)}\n\n`).join('') })
  })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Agent 对话', exact: true })).toBeVisible()
  const card = page.getByRole('region', { name: '对话内工具审批' })
  await card.getByLabel('已核对操作范围和参数').check()
  await card.getByRole('button', { name: '批准此工具' }).click()
  await expect(card.getByText('已批准', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '刷新当前会话' }).click()
  await page.getByLabel('发送消息').fill('把标题改一下。')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.getByText('已收到追问。')).toBeVisible()
  await page.reload()
  await expect(page.getByRole('button', { name: '工作对话', exact: true })).toHaveAttribute('aria-current', 'true')
  await page.getByRole('button', { name: '加载更早消息' }).click()
  await expect(page.getByText('写一份说明。')).toBeVisible()
  await expect(page.getByText('已收到追问。')).toBeVisible()
  await expect(page.getByRole('button', { name: '查看运行账本' })).toHaveCount(2)
})
