/** Drive one release-note case through the running workbench. Each case may use one paid model request. */
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { lstat, mkdir, readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { parseArgs } from 'node:util'

const { chromium } = createRequire(new URL('../ui/package.json', import.meta.url))('playwright')
const { values } = parseArgs({ options: {
  url: { type: 'string', default: 'http://127.0.0.1:8081' },
  workspace: { type: 'string' }, case: { type: 'string' }, output: { type: 'string' },
  channel: { type: 'string' }, requester: { type: 'string' },
} })
const origin = new URL(values.url)
assert(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && values.url === origin.origin,
  '请输入本机工作台地址，例如 http://127.0.0.1:8081')
assert(['approve', 'reject'].includes(values.case) && values.workspace && values.output,
  '需要 --case approve|reject、--workspace 授权目录和 --output 新目录')
const password = process.env.TEMIS_DEMO_ADMIN_PASSWORD
assert(password, '请为当前进程设置演示账号的 TEMIS_DEMO_ADMIN_PASSWORD')
const requesterPassword = process.env.TEMIS_DEMO_REQUESTER_PASSWORD
if (values.requester) assert(requesterPassword && values.requester !== 'reviewer', '请配置独立的开发账号和密码')
const tag = randomUUID()
const task = `release-${tag}`
const filename = `release-${tag}.txt`
const content = '订单查询现已支持按日期筛选。'
const argsHash = 'sha256:' + createHash('sha256').update(JSON.stringify({ content, path: filename })).digest('hex')
const workspace = path.resolve(values.workspace)
const target = path.join(workspace, filename)
const destination = path.resolve(values.output)
const report = { approval_source: 'automated_browser', task_id: task, filename, content, expected: values.case }

async function checkAbsent() {
  await assert.rejects(lstat(target), { code: 'ENOENT' }, '这个案例应使用尚未创建的文件')
}

async function login(page, username, credential) {
  await page.goto(origin.origin)
  assert.equal(new URL(page.url()).origin, origin.origin)
  await page.locator('.session-identity').click()
  await page.locator('input[name="username"]').fill(username)
  await page.locator('input[name="password"]').fill(credential)
  const [loginResponse] = await Promise.all([
    page.waitForResponse(r => r.url() === origin.origin + '/api/v27/session/login'),
    page.getByRole('button', { name: '登录本机账号', exact: true }).click(),
  ])
  assert(loginResponse.ok(), '本地演示账号登录失败')
  // Login reloads the page. Read the established session instead of the old navigation's response body.
  const session = await page.request.get(origin.origin + '/api/v27/session')
  assert(session.ok(), '无法确认登录后的会话')
  const { identity } = await session.json()
  assert(identity?.user_id, '服务端未确认账号身份')
  await page.locator('.session-identity').filter({ hasText: identity.display_name }).waitFor()
  return identity.user_id
}

async function run(browser) {
  const page = await browser.newPage({ acceptDownloads: true })
  const button = name => page.getByRole('button', { name, exact: true })
  const requesterId = await login(page, values.requester || 'reviewer', values.requester ? requesterPassword : password)
  const reviewPage = values.requester ? await browser.newPage() : page
  const reviewerId = values.requester ? await login(reviewPage, 'reviewer', password) : requesterId
  if (values.requester) assert.notEqual(requesterId, reviewerId)
  report.separate_accounts = requesterId !== reviewerId
  await page.locator('nav').getByRole('button', { name: /工作台/ }).click()
  const form = page.getByRole('region', { name: '创建账本运行' })
  await form.getByLabel('业务任务标识').fill(task)
  await form.getByLabel('任务描述').fill(`请将本次发布说明写入工作区中的 ${filename}，正文严格为「${content}」，不含引号或换行。`)
  const workspaceSelect = form.getByLabel('授权工作目录')
  await workspaceSelect.selectOption('workspace')
  assert.equal(path.resolve(await workspaceSelect.locator('option:checked').innerText()), workspace)
  const framework = form.getByLabel('账本运行框架')
  await framework.selectOption('openJiuwen')
  assert.match(await framework.locator('option:checked').innerText(), /0\.1\.20\.post1/)
  await form.getByLabel('Skill 与版本').selectOption(JSON.stringify(['code-assistant', '1.0.0']))
  await form.getByRole('checkbox').check()
  const [created] = await Promise.all([
    page.waitForResponse(r => r.url() === origin.origin + '/api/v27/runs/create' && r.request().method() === 'POST'),
    button('创建账本运行').click(),
  ])
  assert(created.ok(), '创建运行失败')
  report.run_id = (await created.json()).snapshot.run.id
  await button('查看已登记运行').click()
  const approvalList = r => r.url() === origin.origin + '/api/v27/approvals' && r.request().method() === 'GET'
  if (values.requester) {
    const [requesterQueue] = await Promise.all([
      page.waitForResponse(approvalList, { timeout: 120_000 }), button('启动 Agent 运行').click(),
    ])
    assert.equal(requesterQueue.status(), 403, '开发账号不应能读取审批队列')
    report.requester_queue_http = requesterQueue.status()
    const [reviewerQueue] = await Promise.all([
      reviewPage.waitForResponse(approvalList),
      reviewPage.locator('nav').getByRole('button', { name: /人工审批/ }).click(),
    ])
    assert(reviewerQueue.ok(), '审批账号无法读取审批队列')
    const matches = (await reviewerQueue.json()).filter(a => a.run_id === report.run_id && a.status === 'pending')
    assert.equal(matches.length, 1)
    await reviewPage.locator('.approval-queue .history-card').filter({ hasText: matches[0].approval_id }).click()
  } else {
    await button('启动 Agent 运行').click()
  }
  const card = reviewPage.locator('.approval-card').filter({ has: reviewPage.locator('.approval-actions') })
  await card.waitFor({ timeout: 120_000 })
  await card.locator('summary').click()
  assert((await card.locator('.approval-facts').innerText()).includes(report.run_id), '审批页关联到了其他运行')
  assert.equal(await card.locator('.approval-params').innerText(), argsHash, '审批页面显示的参数与任务不符')
  await checkAbsent()
  report.absent_while_pending = true
  await card.locator('textarea').fill(values.case === 'approve' ? '发布说明已核对。' : '本次发布暂缓。')
  await card.getByRole('checkbox').check()
  const [answered] = await Promise.all([
    reviewPage.waitForResponse(r => r.url().endsWith('/respond') && r.request().method() === 'POST'),
    card.getByRole('button', { name: values.case === 'approve' ? '批准请求' : '拒绝请求', exact: true }).click(),
  ])
  assert(answered.ok(), '审批提交失败')
  const approval = await answered.json()
  assert.equal(approval.run_id, report.run_id)
  assert.equal(approval.response.approved_args_digest, argsHash)
  assert.equal(approval.response.approve_result, values.case)
  assert.equal(approval.response.approver_id, reviewerId)
  report.approval_id = approval.approval_id
  report.decision_id = approval.decision_id
  await reviewPage.locator('.approval-result').waitFor()
  await page.getByRole('button', { name: /返回运行执行详情|查看关联运行详情/ }).click()
  const execution = page.getByRole('region', { name: 'Agent 运行控制' })
  await execution.locator('.outline-label').filter({
    hasText: values.case === 'approve' ? '本轮完成' : '本轮失败',
  }).waitFor()
  if (values.case === 'approve') {
    assert.deepEqual(await readFile(target), Buffer.from(content))
    report.disk_after = 'matches_utf8_bytes'
  } else {
    await checkAbsent()
    report.disk_after = 'absent'
  }
  await page.locator('summary').filter({ hasText: '授权导出 JSONL' }).click()
  await page.locator('.ledger-export').getByRole('checkbox').check()
  const endpoint = `${origin.origin}/api/v27/runs/${report.run_id}/export`
  const [exported, download] = await Promise.all([
    page.waitForResponse(r => r.url() === endpoint && r.request().method() === 'POST'),
    page.waitForEvent('download'), button('申请账本导出').click(),
  ])
  assert(exported.ok(), '工作台导出失败')
  const headers = exported.headers()
  assert.equal(headers['x-run-id'], report.run_id)
  assert.equal(headers['x-export-checkpoint-status'], 'signed')
  const audit = headers['x-export-audit-id']
  assert(audit && audit === headers['x-export-checkpoint-id'])
  const jsonl = path.join(destination, 'events.jsonl')
  await download.saveAs(jsonl)
  report.export_sha256 = createHash('sha256').update(await readFile(jsonl)).digest('hex')
  assert.equal(report.export_sha256, headers['x-content-sha256'])
  const checkpoint = await page.request.get(`${endpoint}s/${encodeURIComponent(audit)}/checkpoint`)
  assert(checkpoint.ok(), '无法取得该次导出的签名')
  await writeFile(jsonl + '.checkpoint.json', await checkpoint.body(), { flag: 'wx' })
}

assert((await lstat(workspace)).isDirectory(), '工作区目录不存在')
await checkAbsent()
await mkdir(destination)
let browser
try {
  browser = await chromium.launch({ channel: values.channel })
  await run(browser)
  report.status = 'PASS'
} catch (error) {
  report.status = 'FAIL'
  report.reason = String(error.message).replaceAll(password, '<redacted>')
  if (requesterPassword) report.reason = report.reason.replaceAll(requesterPassword, '<redacted>')
  process.exitCode = 1
} finally {
  await browser?.close()
  await writeFile(path.join(destination, 'browser.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' })
  console.log(JSON.stringify(report))
}
