import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import assert from 'node:assert/strict'

const { TEMIS_JOINT_PASSWORD: password, TEMIS_JOINT_ARTIFACTS: out } = process.env
if (!password || !out) throw new Error('Set TEMIS_JOINT_PASSWORD and TEMIS_JOINT_ARTIFACTS')
const url = process.env.TEMIS_JOINT_UI || 'http://127.0.0.1:18108'
await mkdir(out, { recursive: true })
async function captureWidths(page, name) {
  const original = page.viewportSize()
  const widths = process.env.TEMIS_JOINT_CAPTURE_WIDTHS === '1' ? [1440, 1024, 390, 320] : [320]
  try {
    for (const width of widths) {
      await page.setViewportSize({ width, height: original?.height ?? 900 })
      await page.evaluate(() => document.fonts.ready)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, name + ': overflow at ' + width)
      await page.screenshot({ path: join(out, name + '-' + width + '.png'), fullPage: true, animations: 'disabled' })
    }
  } finally {
    if (original) await page.setViewportSize(original)
  }
}
async function exerciseLocalApproval(page, id, out) {
  const { TEMIS_JOINT_WORKER_ID: worker, TEMIS_JOINT_WORKER_TOKEN: token,
    TEMIS_JOINT_CENTRAL: central, TEMIS_JOINT_WORKSPACE: workspace } = process.env
  assert.ok(worker && token && central && workspace)
  assert.equal(new URL(central).hostname, '127.0.0.1')
  async function call(path, body) {
    const res = await fetch(central + '/internal/v1/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { 'X-Worker-Token': token, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    assert.ok(res.ok, path + ': HTTP ' + res.status)
    return res.json()
  }
  const panel = page.getByRole('region', { name: 'Agent 运行控制' })
  const [execute] = await Promise.all([
    page.waitForRequest(request => request.method() === 'POST' && new URL(request.url()).pathname === '/api/v27/runs/' + id + '/execute'),
    panel.getByRole('button', { name: '启动 Agent 运行' }).click(),
  ])
  const originalRequest = execute.postDataJSON()
  const vueReconnect = process.env.TEMIS_JOINT_CUT_VUE_STREAM === '1'
    ? page.waitForRequest(request => request.url() === execute.url()
        && request.method() === 'POST' && request.headers()['last-event-id'] === '3')
    : null
  const originalHeaders = await execute.allHeaders()
  const executeUrl = execute.url()
  const stream = (after, timeout = 10000) => fetch(executeUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream',
      Origin: new URL(executeUrl).origin, Cookie: originalHeaders.cookie,
      'X-CSRF-Token': originalHeaders['x-csrf-token'],
      'Idempotency-Key': originalRequest.request_id,
      ...(after === undefined ? {} : { 'Last-Event-ID': String(after) }) },
    body: JSON.stringify(originalRequest), signal: AbortSignal.timeout(timeout),
  })
  let turn
  for (let i = 0; i < 40; i++) {
    turn = await call('turns/claim', { worker_id: worker })
    if (turn?.turn_id) break
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  assert.equal(turn.run_id, id)
  await call('turns/' + turn.turn_id + '/events', { client_event_id: 'local-start',
    type: 'turn_started', payload: { turn_id: turn.turn_id, run_id: id, segment: 1 } })
  const decision = 'DEC-BROWSER-APPROVAL'
  const name = 'browser-approval-proof.txt'
  const content = 'isolated browser acceptance'
  const path = join(workspace, name)
  const gate = await call('decisions/intent', { turn_id: turn.turn_id, decision_id: decision,
    decision_class: 'file_write', tool_name: 'write_file', args: { path: name, content },
    side_effect: true, summary: 'Local fixture write after approval' })
  assert.equal(gate.gate, 'ASK')
  assert.equal(gate.execute, false)
  await assert.rejects(readFile(path), { code: 'ENOENT' })
  const streamProbe = process.env.TEMIS_JOINT_SSE_RECONNECT === '1'
  let disconnectCursor
  if (streamProbe) {
    const response = await stream()
    assert.equal(response.status, 200)
    assert.equal(response.headers.get('x-turn-id'), turn.turn_id)
    const reader = response.body.getReader()
    try {
      const decoder = new TextDecoder()
      let captured = ''
      while (disconnectCursor === undefined) {
        const result = await reader.read()
        assert.equal(result.done, false)
        captured += decoder.decode(result.value, { stream: true })
        const event = captured.match(/^id: (\d+)\r?$/m)
        if (event) disconnectCursor = Number(event[1])
      }
    } finally {
      await reader.cancel()
    }
    assert.equal(disconnectCursor, 1)
  }
  if (vueReconnect) {
    const resumed = await vueReconnect
    assert.equal(resumed.postDataJSON().request_id, originalRequest.request_id)
    assert.equal(resumed.headers()['idempotency-key'], originalRequest.request_id)
  }
  const approval = page.locator('.approval-card').filter({ hasText: gate.approval_id })
  const scenario = process.env.TEMIS_JOINT_APPROVAL || 'approve'
  assert.ok(['approve', 'reject', 'timeout'].includes(scenario))
  if (scenario !== 'timeout') {
    await approval.getByLabel('我已核对目标、参数和操作范围').check()
    if (scenario === 'reject') await approval.locator('#approval-note').fill('本机验收：拒绝合成文件写入')
    await approval.getByRole('button', { name: scenario === 'reject' ? '拒绝请求' : '批准请求', exact: true }).click()
    await approval.locator('.approval-result').getByText(scenario === 'reject' ? '已拒绝' : '已批准', { exact: false }).first().waitFor()
  }
  let permission = await call('approvals/' + gate.approval_id + '/wait?timeout=2')
  if (scenario === 'timeout') {
    for (let i = 0; permission.status === 'pending' && i < 16; i++) {
      await call('workers/' + worker + '/heartbeat', { worker_id: worker })
      permission = await call('approvals/' + gate.approval_id + '/wait?timeout=2')
    }
  }
  if (scenario !== 'approve') {
    assert.equal(permission.status, scenario === 'reject' ? 'rejected' : 'timeout')
    assert.equal(permission.execute, false)
    await assert.rejects(readFile(path), { code: 'ENOENT' })
    await call('turns/' + turn.turn_id + '/finish', { outcome: 'failed', run_state: 'open' })
    return { run_id: id, turn_id: turn.turn_id, approval_id: gate.approval_id,
      decision_id: decision, scenario, status: permission.status, side_effect_created: false }
  }
  assert.equal(permission.execute, true)
  const reviewNoEffect = process.env.TEMIS_JOINT_REVIEW_NO_EFFECT === '1'
  if (!reviewNoEffect) await writeFile(path, content, { flag: 'wx' })
  else assert.equal(process.env.TEMIS_JOINT_WORKER_LOSS, '1')
  if (process.env.TEMIS_JOINT_WORKER_LOSS === '1') {
    // Deliberately never report a result or heartbeat after the authorized write.
    const began = performance.now()
    const recovery = await stream(undefined, 65000)
    assert.equal(recovery.status, 200)
    assert.equal(recovery.headers.get('x-turn-id'), turn.turn_id)
    const events = (await recovery.text()).split(/\r?\n/).filter(line => line.startsWith('data: '))
      .map(line => JSON.parse(line.slice(6)))
    const terminal = events.at(-1)
    assert.equal(terminal.type, 'turn_failed')
    assert.equal(terminal.outcome, 'unknown')
    assert.equal(terminal.turn_id, turn.turn_id)
    const detectionSeconds = (performance.now() - began) / 1000
    assert.ok(detectionSeconds <= 60, 'worker loss was not reported within 60 seconds')
    await page.getByRole('button', { name: '查看关联运行详情' }).click()
    await panel.getByRole('status').filter({ hasText: '结果待核对' }).waitFor()
    if (reviewNoEffect) await assert.rejects(readFile(path), { code: 'ENOENT' })
    else assert.equal(await readFile(path, 'utf8'), content)
    assert.equal(await panel.getByRole('button', { name: '启动 Agent 运行' }).count(), 0)
    await captureWidths(page, 'unknown-outcome')
    let review
    if (reviewNoEffect) {
      const card = panel.getByRole('region', { name: '未知结果人工复核' })
      await card.getByRole('button', { name: '读取待复核记录' }).click()
      const controls = [
        card.getByLabel('复核结论'),
        card.getByLabel('证据编号或位置'),
        card.getByLabel('复核说明'),
        card.getByLabel('已确认原执行进程停止'),
        card.getByLabel('已核对该轮全部外部副作用'),
        card.getByRole('button', { name: '提交人工复核' }),
      ]
      await controls[0].waitFor()
      await card.getByRole('button', { name: '读取待复核记录' }).focus()
      const focusOrder = []
      for (const control of controls) {
        await page.keyboard.press('Tab')
        assert.equal(await control.evaluate(element => document.activeElement === element), true)
        focusOrder.push(await control.ariaSnapshot())
      }
      const a11yTree = await card.ariaSnapshot()
      assert.match(a11yTree, /region "未知结果人工复核"/)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
      await writeFile(join(out, 'outcome-review-keyboard.json'), JSON.stringify({
        viewport_width: 320, focus_order: focusOrder, aria_snapshot: a11yTree, speech_verified: false,
      }, null, 2))
      await captureWidths(page, 'outcome-review-keyboard')
      await card.getByLabel('复核结论').selectOption('confirmed_no_effect')
      await card.getByLabel('证据编号或位置').fill('browser-fixture-empty-workspace')
      await card.getByLabel('复核说明').fill('本轮本地协议测试端已停止执行，核对工作区无写入。')
      await card.getByLabel('已确认原执行进程停止').check()
      await card.getByLabel('已核对该轮全部外部副作用').check()
      const [reviewed] = await Promise.all([
        page.waitForResponse(item => item.request().method() === 'POST' && item.url().endsWith('/outcome-review')),
        card.getByRole('button', { name: '提交人工复核' }).click(),
      ])
      assert.equal(reviewed.status(), 200)
      const receipt = await reviewed.json()
      assert.equal(receipt.turn_id, turn.turn_id)
      assert.equal(receipt.snapshot.can_resume, true)
      assert.equal(receipt.snapshot.run.segment, 1)
      await card.getByRole('status').filter({ hasText: '复核已记账' }).waitFor()
      const lifecycle = page.locator('.run-lifecycle-panel')
      await lifecycle.getByText('运行生命周期与操作', { exact: true }).click()
      await lifecycle.getByRole('button', { name: '重新读取生命周期' }).click()
      await lifecycle.getByLabel('生命周期操作原因').fill('授权复核确认没有副作用')
      await lifecycle.getByLabel('我已核对当前运行、段号和操作影响').check()
      const [resumed] = await Promise.all([
        page.waitForResponse(item => item.request().method() === 'POST' && item.url().endsWith('/resume')),
        lifecycle.getByRole('button', { name: '恢复运行段' }).click(),
      ])
      assert.equal(resumed.status(), 200)
      const resumedRun = (await resumed.json()).snapshot.run
      assert.equal(resumedRun.id, id)
      assert.equal(resumedRun.segment, 2)
      await assert.rejects(readFile(path), { code: 'ENOENT' })
      review = { audit_id: receipt.audit_id, finding: receipt.finding, resumed_segment: resumedRun.segment }
    }
    return { run_id: id, turn_id: turn.turn_id, approval_id: gate.approval_id,
      decision_id: decision, attempt_id: gate.attempt_id, status: 'UNKNOWN_OUTCOME',
      detection_seconds: detectionSeconds, side_effect_created: !reviewNoEffect, repeat_enabled: false, review }
  }
  const digest = 'sha256:' + createHash('sha256').update(content).digest('hex')
  await call('decisions/' + decision + '/result', { attempt_id: gate.attempt_id,
    status: 'EXEC_FINISHED', summary: 'Local fixture completed',
    evidence: { input_digest: digest, output_digest: digest, model_id: 'local-test-driver',
      model_params: 'no external model', verdict: 'completed' }, output: { ok: true } })
  if (process.env.TEMIS_JOINT_DEBT_SAMPLE === '1') {
    // Create missing-evidence decisions via actual Gate denial; no tool is called.
    for (const index of [1, 2]) {
      const denied = await call('decisions/intent', { turn_id: turn.turn_id, decision_id: 'DEC-DEBT-' + index,
        decision_class: 'policy_decision', tool_name: 'set_policy', args: {},
        side_effect: true, summary: 'Isolated debt coverage: denied policy action' })
      assert.equal(denied.gate, 'DENY')
      assert.equal(denied.execute, false)
    }
  }
  await call('turns/' + turn.turn_id + '/finish', { outcome: 'completed', run_state: 'open' })
  const reconnect = {}
  if (streamProbe) {
    const response = await stream(disconnectCursor)
    assert.equal(response.status, 200)
    assert.equal(response.headers.get('x-turn-id'), turn.turn_id)
    const tail = [...(await response.text()).matchAll(/^id: (\d+)\r?$/gm)].map(item => Number(item[1]))
    assert.deepEqual(tail, [2, 3, 4, 5])
    reconnect.resumed_after = disconnectCursor
    reconnect.received = tail
    reconnect.same_turn = true
  }
  await page.getByRole('button', { name: '查看关联运行详情' }).click()
  await panel.getByText('本轮完成', { exact: true }).waitFor()
  await captureWidths(page, 'approved-turn')
  return { run_id: id, turn_id: turn.turn_id, approval_id: gate.approval_id, decision_id: decision,
    worker: 'local protocol fixture; no SDK or external model', reconnect, vue_reconnected_after: vueReconnect ? 3 : null }
}

async function exerciseSdkApproval(page, id, framework) {
  const panel = page.getByRole('region', { name: 'Agent 运行控制' })
  await panel.getByRole('button', { name: '启动 Agent 运行' }).click()
  const approval = page.locator('.approval-card')
  await approval.getByLabel('我已核对目标、参数和操作范围').waitFor({ timeout: 20000 })
  const path = join(process.env.TEMIS_JOINT_WORKSPACE, 'browser-sdk-proof.txt')
  await assert.rejects(readFile(path), { code: 'ENOENT' })
  await approval.getByLabel('我已核对目标、参数和操作范围').check()
  await approval.getByRole('button', { name: '批准请求', exact: true }).click()
  await approval.locator('.approval-result').getByText('已批准', { exact: false }).first().waitFor()
  await page.getByRole('button', { name: '查看关联运行详情' }).click()
  await panel.getByText('本轮完成', { exact: true }).waitFor()
  assert.equal(await readFile(path, 'utf8'), 'local SDK receipt')
  await captureWidths(page, 'sdk-approved')
  return { run_id: id, framework: framework.name, version: framework.version,
    model: 'local-fixed-sdk-test', status: 'completed', file_present_after_approval: true }
}

const browser = await chromium.launch()
const evidence = { mode: 'Vue through Vite to real central HTTP; no request interception', responses: [], viewports: [] }
try {
  const page = await browser.newPage()
  const api = (response, path, method = 'GET') =>
    new URL(response.url()).pathname === '/api/v27/' + path && response.request().method() === method
  await page.goto(url)
  await page.getByRole('button', { name: '⚙ 设置' }).click()
  const panel = page.locator('.session-panel')
  await panel.getByLabel('账号', { exact: true }).fill('joint-browser')
  await panel.getByLabel('密码', { exact: true }).fill(password)
  const [login] = await Promise.all([
    page.waitForResponse(response => api(response, 'session/login', 'POST')),
    page.waitForEvent('load'),
    panel.getByRole('button', { name: '登录本机账号' }).click(),
  ])
  assert.equal(login.status(), 200)
  evidence.responses.push({ operation: 'POST session/login', status: login.status() })
  await panel.getByText('联调管理员', { exact: false }).first().waitFor()
  const [context] = await Promise.all([
    page.waitForResponse(response => api(response, 'run-context')),
    page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '工作台', exact: true }).click(),
  ])
  assert.equal(context.status(), 200)
  const data = await context.json()
  assert.ok(data.workspaces.length && data.skills.length)
  evidence.responses.push({ operation: 'GET run-context', status: context.status() })
  const avail = data.frameworks.some(item => item.available)
  evidence.frameworkAvailable = avail
  if (!avail) {
    await page.getByText('三个框架均不可用', { exact: false }).waitFor()
    assert.ok(await page.getByRole('button', { name: '创建账本运行', exact: true }).isDisabled())
  }
  for (const width of [1440, 1024, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await page.screenshot({ path: join(out, 'run-context-' + width + '.png'), fullPage: true, animations: 'disabled' })
    evidence.viewports.push(width)
  }
  if (process.argv.includes('--create-run')) {
    assert.ok(avail, 'no worker available for the create-run check')
    const framework = data.frameworks.find(item => item.available)
    const workspace = data.workspaces[0]
    const skill = data.skills[0]
    const taskId = 'browser-joint-' + Date.now()
    await page.getByLabel('业务任务标识', { exact: true }).fill(taskId)
    await page.getByLabel('任务描述', { exact: true }).fill('本机联调：登记测试任务，不启动模型或工具')
    await page.getByLabel('授权工作目录', { exact: true }).selectOption(workspace.id)
    await page.getByLabel('账本运行框架', { exact: true }).selectOption(framework.name)
    await page.getByLabel('Skill 与版本', { exact: true }).selectOption(JSON.stringify([skill.id, skill.version]))
    await page.getByLabel('我已核对任务标识、授权目录、框架和 Skill 版本').check()
    const [created] = await Promise.all([
      page.waitForResponse(response => api(response, 'runs/create', 'POST')),
      page.getByRole('button', { name: '创建账本运行', exact: true }).click(),
    ])
    assert.ok(created.ok(), 'create status: ' + created.status())
    const receipt = await created.json()
    assert.equal(receipt.snapshot.task_id, taskId)
    assert.equal(receipt.snapshot.run.segment, 1)
    const id = receipt.snapshot.run.id
    const [audit] = await Promise.all([
      page.waitForResponse(response => api(response, 'runs/' + id + '/audit')),
      page.getByRole('button', { name: '查看已登记运行' }).click(),
    ])
    assert.equal(audit.status(), 200)
    const result = await audit.json()
    assert.equal(result.run_id, id)
    assert.equal(result.chain.status, 'verified')
    assert.deepEqual(result.decisions, [])
    await page.getByRole('heading', { name: '运行详情', exact: true }).waitFor()
    await captureWidths(page, 'run-registered')
    evidence.responses.push({ operation: 'POST runs/create', status: created.status() },
      { operation: 'GET run audit', status: audit.status() })
    evidence.registration = { run_id: id, segment: 1, decisions: 0 }
    if (process.argv.includes('--approve-local')) evidence.approval = await exerciseLocalApproval(page, id, out)
    if (process.argv.includes('--approve-sdk')) evidence.sdk = await exerciseSdkApproval(page, id, framework)
    if (process.argv.includes('--close-run') && (!process.env.TEMIS_JOINT_APPROVAL || process.env.TEMIS_JOINT_APPROVAL === 'approve')) {
      const lifecycle = page.locator('.run-lifecycle-panel')
      await lifecycle.getByText('运行生命周期与操作', { exact: true }).click()
      await Promise.all([
        page.waitForResponse(response => api(response, 'runs/' + id + '/lifecycle')),
        lifecycle.getByRole('button', { name: '重新读取生命周期' }).click(),
      ])
      await lifecycle.getByLabel('生命周期操作原因').fill('本机联调：完成合成任务后关账')
      await lifecycle.getByLabel('我已核对当前运行、段号和操作影响').check()
      const [closed] = await Promise.all([
        page.waitForResponse(response => api(response, 'runs/' + id + '/close', 'POST')),
        lifecycle.getByRole('button', { name: '关闭运行', exact: true }).click(),
      ])
      assert.equal(closed.status(), 200)
      const closedReceipt = await closed.json()
      assert.equal(closedReceipt.snapshot.run.id, id)
      assert.equal(closedReceipt.snapshot.run.state, 'closed')
      assert.equal(closedReceipt.snapshot.can_resume, false)
      const closedStatus = lifecycle.getByText('此运行已关闭', { exact: false })
      await closedStatus.waitFor({ state: 'attached' })
      if (!(await lifecycle.evaluate(element => element.open))) {
        await lifecycle.getByText('运行生命周期与操作', { exact: true }).click()
      }
      await closedStatus.waitFor()
      await captureWidths(page, 'run-closed')
      evidence.responses.push({ operation: 'POST run close', status: closed.status() })
    }
    const returnToRun = page.getByRole('button', { name: /返回运行执行详情|查看关联运行详情/ })
    if (await returnToRun.isVisible()) await returnToRun.click()
    if (process.env.TEMIS_JOINT_RESUME_KNOWN === '1') {
      assert.equal(evidence.approval.status, 'rejected')
      const lifecycle = page.locator('.run-lifecycle-panel')
      await lifecycle.getByText('运行生命周期与操作', { exact: true }).click()
      await Promise.all([
        page.waitForResponse(response => api(response, 'runs/' + id + '/lifecycle')),
        lifecycle.getByRole('button', { name: '重新读取生命周期' }).click(),
      ])
      await lifecycle.getByLabel('生命周期操作原因').fill('隔离验收：已确认拒绝且未发生副作用')
      await lifecycle.getByLabel('我已核对当前运行、段号和操作影响').check()
      const [resumed] = await Promise.all([
        page.waitForResponse(response => api(response, 'runs/' + id + '/resume', 'POST')),
        lifecycle.getByRole('button', { name: '恢复运行段', exact: true }).click(),
      ])
      assert.equal(resumed.status(), 200)
      const receipt = await resumed.json()
      assert.equal(receipt.snapshot.run.id, id)
      assert.equal(receipt.snapshot.run.segment, 2)
      assert.equal(receipt.snapshot.can_resume, false)
      const req = resumed.request()
      const sent = req.postDataJSON()
      const headers = await req.allHeaders()
      const repeated = await page.request.post(req.url(), {
        headers: { Origin: new URL(url).origin, 'X-CSRF-Token': headers['x-csrf-token'],
          'Idempotency-Key': sent.request_id }, data: sent,
      })
      assert.equal(repeated.status(), 200)
      assert.deepEqual(await repeated.json(), receipt)
      const state = await page.request.get(new URL('/api/v27/runs/' + id + '/execution-state?segment=2', url).href)
      assert.equal(state.status(), 200)
      assert.equal((await state.json()).status, 'idle')
      await assert.rejects(readFile(join(process.env.TEMIS_JOINT_WORKSPACE, 'browser-approval-proof.txt')), { code: 'ENOENT' })
      evidence.resume = { run_id: id, from_segment: 1, to_segment: 2, audit_id: receipt.audit_id,
        idempotent_receipt: true, next_segment_idle: true, side_effect_created: false }
      await page.screenshot({ path: join(out, 'same-run-resumed-320.png'), fullPage: true, animations: 'disabled' })
    }
    await page.getByText('授权导出 JSONL', { exact: true }).click()
    await page.getByLabel('我已确认此运行的导出范围和文件保存位置').check()
    const [exported, download] = await Promise.all([
      page.waitForResponse(response => api(response, 'runs/' + id + '/export', 'POST')),
      page.waitForEvent('download'),
      page.getByRole('button', { name: '申请账本导出' }).click(),
    ])
    assert.equal(exported.status(), 200)
    const artifact = join(out, 'central-download.jsonl')
    await download.saveAs(artifact)
    const headers = exported.headers()
    assert.equal(headers['x-run-id'], id)
    assert.ok(headers['x-export-audit-id'])
    const receiptHash = headers['x-content-sha256']
    assert.equal(createHash('sha256').update(await readFile(artifact)).digest('hex'), receiptHash)
    evidence.responses.push({ operation: 'POST run export', status: exported.status() })
    evidence.export = { run_id: id, audit_id: headers['x-export-audit-id'], sha256: receiptHash,
      artifact: 'central-download.jsonl' }
    if (process.env.TEMIS_JOINT_GOVERNANCE === '1') {
      await page.getByRole('button', { name: '回放', exact: true }).click()
      const replay = page.getByRole('region', { name: '服务端规则回放' })
      await replay.getByLabel('我已核对运行与证据快照，同意发起只读回放').check()
      const [replayResponse] = await Promise.all([
        page.waitForResponse(response => api(response, 'runs/' + id + '/replay', 'POST')),
        replay.getByRole('button', { name: '发起服务端回放' }).click(),
      ])
      assert.equal(replayResponse.status(), 200)
      const replayData = await replayResponse.json()
      assert.equal(replayData.tool_execution, false)
      const debtSample = process.env.TEMIS_JOINT_DEBT_SAMPLE === '1'
      assert.equal(replayData.items.length, debtSample ? 3 : 1)
      await replay.getByRole('heading', { name: /回放完成/ }).waitFor()
      evidence.responses.push({ operation: 'POST rule replay', status: replayResponse.status() })
      const nav = page.getByRole('navigation', { name: '主导航' })
      const [evaluation, management] = await Promise.all([
        page.waitForResponse(response => api(response, 'evaluations')),
        page.waitForResponse(response => api(response, 'management')),
        nav.getByRole('button', { name: '版本评估', exact: true }).click(),
      ])
      assert.equal(evaluation.status(), 200)
      assert.equal(management.status(), 200)
      await page.getByLabel('读数范围').selectOption(id)
      await page.getByRole('heading', { name: '运行读数', exact: true }).waitFor()
      await page.getByText(/服务端配置修订/).waitFor()
      await captureWidths(page, 'closed-run-readings')
      evidence.responses.push({ operation: 'GET evaluations', status: evaluation.status() },
        { operation: 'GET management', status: management.status() })
      if (process.env.TEMIS_JOINT_MANAGEMENT_WRITE === '1') {
        const auditIds = []
        for (const [label, enabled] of [['启用版本对比', true], ['停用版本对比', false]]) {
          await page.getByLabel('变更原因').fill('隔离验收：' + label)
          await page.getByLabel('我已核对版本、策略与变更影响。').check()
          const [configured] = await Promise.all([
            page.waitForResponse(response => api(response, 'management/configure', 'POST')),
            page.getByRole('button', { name: label, exact: true }).click(),
          ])
          assert.equal(configured.status(), 200)
          const snapshot = await configured.json()
          assert.equal(snapshot.capabilities.version_comparison.enabled, enabled)
          assert.ok(snapshot.last_change.audit_id)
          auditIds.push(snapshot.last_change.audit_id)
          await page.getByRole('button', { name: enabled ? '停用版本对比' : '启用版本对比', exact: true }).waitFor()
        }
        assert.notEqual(auditIds[0], auditIds[1])
        evidence.management_write = { audit_ids: auditIds, version_comparison_restored: true }
      }
      if (process.env.TEMIS_JOINT_MANAGEMENT_ASSESS === '1') {
        const auditIds = []
        async function configure(label, key, enabled) {
          await page.getByLabel('变更原因').fill('隔离验收：' + label)
          await page.getByLabel('我已核对版本、策略与变更影响。').check()
          const [response] = await Promise.all([
            page.waitForResponse(value => api(value, 'management/configure', 'POST')),
            page.getByRole('button', { name: label, exact: true }).click(),
          ])
          assert.equal(response.status(), 200)
          const next = await response.json()
          assert.equal(next.capabilities[key].enabled, enabled)
          assert.ok(next.last_change.audit_id)
          auditIds.push(next.last_change.audit_id)
        }
        await configure('启用发布闸', 'release_gate', true)
        await configure('启用整改报价', 'remediation_quote', true)
        await page.getByLabel('我已核对所选版本、策略和当前评估快照。').check()
        const [assessed] = await Promise.all([
          page.waitForResponse(response => api(response, 'management/assess-release', 'POST')),
          page.getByRole('button', { name: '重新核验发布条件' }).click(),
        ])
        assert.equal(assessed.status(), 200)
        assert.equal((await assessed.json()).verdict, 'BLOCK')
        await page.getByRole('heading', { name: '发布评估：阻断' }).waitFor()
        await page.getByLabel('我已核对所选版本、策略和当前评估快照。').check()
        const [quoted] = await Promise.all([
          page.waitForResponse(response => api(response, 'management/quote', 'POST')),
          page.getByRole('button', { name: '获取逐条整改报价' }).click(),
        ])
        assert.equal(quoted.status(), 200)
        const quote = await quoted.json()
        assert.equal(quote.items.length, debtSample ? 2 : 0)
        assert.equal(quote.total_minor, quote.items.reduce((sum, item) => sum + item.amount_minor, 0))
        assert.equal(quote.total_minor, debtSample ? 40000 : 0)
        await captureWidths(page, 'management-assessment')
        await configure('停用整改报价', 'remediation_quote', false)
        await configure('停用发布闸', 'release_gate', false)
        evidence.management_assessment = { verdict: 'BLOCK', quote_total_minor: quote.total_minor,
          quote_items: quote.items.length, configuration_audits: auditIds }
      }
      const [debts] = await Promise.all([
        page.waitForResponse(response => api(response, 'debts')),
        nav.getByRole('button', { name: '证据与债务', exact: true }).click(),
      ])
      assert.equal(debts.status(), 200)
      const debtData = await debts.json()
      assert.ok(Array.isArray(debtData.items))
      if (debtSample) {
        assert.equal(debtData.items.filter(item => item.run_id === id && item.mark_type === 'NO_EVIDENCE').length, 2)
        await page.getByRole('heading', { name: '证据与债务', exact: true }).waitFor()
        await page.getByRole('button', { name: /缺少证据/ }).first().waitFor()
        await captureWidths(page, 'central-open-debts')
        if (process.env.TEMIS_JOINT_RESOLVE_DEBT === '1') {
          const item = debtData.items.find(entry => entry.run_id === id && entry.mark_type === 'NO_EVIDENCE')
          const proof = JSON.parse(execFileSync(process.env.TEMIS_JOINT_PYTHON,
            ['tests/platform/seed_ui_debt_evidence.py', process.env.TEMIS_JOINT_DATABASE, item.decision_id],
            { encoding: 'utf8' }))
          await page.getByLabel('证据标识', { exact: true }).fill(proof.evidence_id)
          await page.getByLabel('内容指纹 SHA-256', { exact: true }).fill(proof.content_hash)
          await page.getByLabel('我已核对消解方法与证据范围').check()
          const [resolved] = await Promise.all([
            page.waitForResponse(response => api(response, 'debts/' + encodeURIComponent(item.debt_id) + '/resolve', 'POST')),
            page.getByRole('button', { name: '提交消解核验' }).click(),
          ])
          assert.equal(resolved.status(), 200)
          const receipt = await resolved.json()
          assert.equal(receipt.status, 'resolved')
          assert.equal(receipt.weight, item.weight)
          assert.equal(receipt.opened_seq, item.opened_seq)
          await page.getByText('服务端已返回消解记录，原始条目继续保留。').waitFor()
          const latest = await (await page.request.get(new URL('/api/v27/debts', url).href)).json()
          const beforeReading = debtData.runs.find(run => run.run_id === id).final_reading
          assert.deepEqual(latest.runs.find(run => run.run_id === id).final_reading, beforeReading)
          assert.equal(latest.items.filter(entry => entry.run_id === id && entry.status === 'open').length, 1)
          evidence.debt_resolution = { resolved: true, debt_id: item.debt_id, original_weight: item.weight,
            final_reading_unchanged: true, evidence_source: 'typed synthetic local fixture' }
          await captureWidths(page, 'central-resolved-debt')
        }

      }
      evidence.responses.push({ operation: 'GET debts', status: debts.status() })
      evidence.governance = { replay: replayData.items[0].result, sample: id, debts: debtData.items.length }
    }
  }
  const [runs] = await Promise.all([
    page.waitForResponse(response => api(response, 'runs')),
    page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '运行记录', exact: true }).click(),
  ])
  assert.equal(runs.status(), 200)
  evidence.responses.push({ operation: 'GET runs', status: runs.status() })
  await page.getByRole('button', { name: '⚙ 设置' }).click()
  await panel.getByLabel('确认退出并清除当前页面的账号数据').check()
  const [logout] = await Promise.all([
    page.waitForResponse(response => api(response, 'session/logout', 'POST')),
    page.waitForEvent('load'),
    panel.getByRole('button', { name: '退出本机账号' }).click(),
  ])
  assert.equal(logout.status(), 200)
  await panel.getByLabel('账号', { exact: true }).waitFor()
  const anonymousRuns = await page.request.get(new URL('/api/v27/runs', url).href)
  assert.equal(anonymousRuns.status(), 401)
  evidence.responses.push({ operation: 'POST session/logout', status: logout.status() })
  evidence.responses.push({ operation: 'GET runs after logout', status: anonymousRuns.status() })
  if (evidence.registration && process.env.TEMIS_JOINT_DEVELOPER_PASSWORD) {
    const isolated = await browser.newContext()
    try {
      const other = await isolated.newPage()
      const otherPanel = other.locator('.session-panel')
      await other.goto(url)
      await other.getByRole('button', { name: '⚙ 设置' }).click()
      await otherPanel.getByLabel('账号', { exact: true }).fill('joint-developer')
      await otherPanel.getByLabel('密码', { exact: true }).fill(process.env.TEMIS_JOINT_DEVELOPER_PASSWORD)
      const [otherLogin] = await Promise.all([
        other.waitForResponse(response => api(response, 'session/login', 'POST')),
        other.waitForEvent('load'),
        otherPanel.getByRole('button', { name: '登录本机账号' }).click(),
      ])
      assert.equal(otherLogin.status(), 200)
      await otherPanel.getByText('联调开发者', { exact: false }).first().waitFor()
      const id = evidence.registration.run_id
      const list = await other.request.get(new URL('/api/v27/runs', url).href)
      assert.equal(list.status(), 200)
      assert.ok(!(await list.json()).items.some(item => item.id === id))
      const [blocked] = await Promise.all([
        other.waitForResponse(response => api(response, 'runs/' + id + '/audit')),
        other.goto(new URL('/#run=' + encodeURIComponent(id) + '&framework=openJiuwen', url).href),
      ])
      assert.equal(blocked.status(), 403)
      await other.getByRole('alert').filter({ hasText: /无权|权限/ }).first().waitFor()
      const sessionResponse = await other.request.get(new URL('/api/v27/session', url).href)
      const csrf = (await sessionResponse.json()).csrf_token
      const requestId = 'isolated-export-' + Date.now()
      const denied = await other.request.post(new URL('/api/v27/runs/' + id + '/export', url).href, {
        headers: { Origin: new URL(url).origin, 'X-CSRF-Token': csrf, 'Idempotency-Key': requestId },
        data: { request_id: requestId, format: 'jsonl' },
      })
      assert.equal(denied.status(), 403)
      await other.screenshot({ path: join(out, 'other-user-forbidden.png'), fullPage: true, animations: 'disabled' })
      evidence.cross_account = { listed: false, audit_status: blocked.status(), export_status: denied.status() }
    } finally {
      await isolated.close()
    }
  }
  await writeFile(join(out, 'browser-smoke.json'), JSON.stringify(evidence, null, 2) + '\n')
  console.log(JSON.stringify(evidence))
} finally {
  await browser.close()
}
