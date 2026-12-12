import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'

const { TEMIS_JOINT_UI: url, TEMIS_JOINT_PASSWORD: password,
  TEMIS_JOINT_WORKSPACE: workspace, TEMIS_JOINT_ARTIFACTS: output } = process.env
const framework = process.argv[2]
assert.ok(url && password && workspace && output && framework)
assert.equal(new URL(url).hostname, '127.0.0.1')
await mkdir(output, { recursive: true })
const browser = await chromium.launch()
try {
  const page = await browser.newPage()
  const endpoint = (response, tail, method = 'GET') => response.request().method() === method &&
    new URL(response.url()).pathname.endsWith(tail)
  await page.goto(url)
  await page.getByRole('button', { name: '⚙ 设置' }).click()
  await page.getByLabel('账号', { exact: true }).fill('joint-browser')
  await page.getByLabel('密码', { exact: true }).fill(password)
  const [login] = await Promise.all([
    page.waitForResponse(response => endpoint(response, '/session/login', 'POST')),
    page.getByRole('button', { name: '登录本机账号' }).click(),
  ])
  assert.equal(login.status(), 200)
  await page.getByRole('button', { name: 'Agent 对话', exact: true }).click()
  await page.getByText('新建会话', { exact: true }).click()
  await page.getByLabel('会话名称').fill('隔离会话验收')
  await page.getByLabel('框架', { exact: true }).selectOption(framework)
  await page.getByLabel('工作目录', { exact: true }).selectOption('workspace')
  await page.getByLabel('Skill', { exact: true }).selectOption('0')
  const [created] = await Promise.all([
    page.waitForResponse(response => endpoint(response, '/conversations', 'POST')),
    page.getByRole('button', { name: '创建会话', exact: true }).click(),
  ])
  assert.equal(created.status(), 200)
  const id = (await created.json()).conversation.conversation_id
  const send = async text => {
    await page.getByLabel('发送消息', { exact: true }).fill(text)
    const [response] = await Promise.all([
      page.waitForResponse(value => endpoint(value, '/conversations/' + id + '/rounds', 'POST')),
      page.getByRole('button', { name: '发送', exact: true }).click(),
    ])
    assert.equal(response.status(), 200, await response.text())
    return response.json()
  }
  const first = await send('本机对话验收：写入隔离测试文件')
  const card = page.getByRole('region', { name: '对话内工具审批' })
  const proof = join(workspace, 'browser-sdk-proof.txt')
  await card.getByText('等待审批', { exact: true }).waitFor()
  await assert.rejects(readFile(proof), { code: 'ENOENT' })
  const sizes = [1440, 1024, 390, 320]
  const snapshots = []
  for (const width of sizes) {
    await page.setViewportSize({ width, height: 900 })
    await page.evaluate(() => document.fonts.ready)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true,
      'Conversation overflow at ' + width)
    const tree = await card.ariaSnapshot()
    assert.match(tree, /checkbox "已核对操作范围和参数"/)
    assert.match(tree, /button "批准此工具"/)
    await page.screenshot({ path: join(output, 'conversation-approval-' + width + '.png'),
      fullPage: true, animations: 'disabled' })
    snapshots.push({ width, approval_tree: tree })
  }
  const confirmed = card.getByLabel('已核对操作范围和参数')
  const note = card.getByLabel('审批说明（拒绝必填）')
  const approve = card.getByRole('button', { name: '批准此工具' })
  await confirmed.focus()
  await page.keyboard.press('Space')
  assert.equal(await confirmed.isChecked(), true)
  await page.keyboard.press('Tab')
  assert.equal(await note.evaluate(element => document.activeElement === element), true)
  await page.keyboard.press('Tab')
  assert.equal(await approve.evaluate(element => document.activeElement === element), true)
  const [approved] = await Promise.all([
    page.waitForResponse(response => endpoint(response, '/respond', 'POST')),
    page.keyboard.press('Enter'),
  ])
  assert.equal(approved.status(), 200)
  assert.equal((await approved.json()).run_id, first.run_id)
  await writeFile(join(output, 'conversation-approval-accessibility.json'), JSON.stringify({
    snapshots, keyboard_width: 320, keyboard_approved: true, speech_verified: false,
  }, null, 2) + '\n')
  await page.getByRole('heading', { name: '第 1 轮 · completed' }).waitFor()
  assert.equal(await readFile(proof, 'utf8'), 'local SDK receipt')
  const second = await send('本机对话验收：确认第二条消息已收到')
  await page.getByRole('heading', { name: '第 2 轮 · completed' }).waitFor()
  await page.reload()
  await page.getByText('第二条合成消息已收到。', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: '查看运行账本' }).count(), 2)
  assert.notEqual(first.run_id, second.run_id)
  assert.equal(first.conversation_id, second.conversation_id)
  assert.equal(new URLSearchParams(new URL(page.url()).hash.slice(1)).get('conversation'), id)
  const tested = [first, second]
  const markdownPath = join(workspace, 'worker-chosen-note.md')
  const beforeEdit = '# 原标题\r\n正文不参与之后的提示。\r\n'
  const afterEdit = '# 验收通过\r\n正文不参与之后的提示。\r\n'
  async function approveMarkdown(round) {
    const item = page.locator('article').filter({
      has: page.getByRole('heading', { name: new RegExp('^第 ' + round.ordinal + ' 轮') }),
    })
    const approval = item.getByRole('region', { name: '对话内工具审批' })
    await approval.getByText('等待审批', { exact: true }).waitFor()
    await approval.getByLabel('已核对操作范围和参数').check()
    const [response] = await Promise.all([
      page.waitForResponse(value => endpoint(value, '/respond', 'POST')),
      approval.getByRole('button', { name: '批准此工具' }).click(),
    ])
    assert.equal(response.status(), 200)
    assert.equal((await response.json()).run_id, round.run_id)
    await item.getByRole('heading', { name: '第 ' + round.ordinal + ' 轮 · completed' }).waitFor()
    await item.getByText(/^EXEC_FINISHED/).waitFor()
  }
  const markdown = await send('本机对话验收：创建一份自行命名的说明')
  await approveMarkdown(markdown)
  assert.equal(await readFile(markdownPath, 'utf8'), beforeEdit)
  await page.reload()
  await page.getByRole('heading', { name: '第 ' + markdown.ordinal + ' 轮 · completed' }).waitFor()
  const edit = await send('本机对话验收：把刚才那份说明的标题改成验收通过')
  await page.getByRole('region', { name: '对话内工具审批' })
    .getByText('等待审批', { exact: true }).waitFor()
  assert.equal(await readFile(markdownPath, 'utf8'), beforeEdit)
  await approveMarkdown(edit)
  assert.equal(await readFile(markdownPath, 'utf8'), afterEdit)
  assert.notEqual(markdown.run_id, edit.run_id)
  assert.equal(markdown.conversation_id, edit.conversation_id)
  await writeFile(join(output, 'conversation-markdown-smoke.json'), JSON.stringify({
    framework, model: 'fixed local fixture', runs: [markdown.run_id, edit.run_id],
    reload: true, unchanged_before_approval: true, only_title_changed: true,
  }, null, 2) + '\n')
  const negativeApprovals = []
  for (const mode of ['reject', 'timeout']) {
    const sent = await send('本机对话验收：删除隔离测试文件')
    const row = page.locator('article').filter({
      has: page.getByRole('heading', { name: new RegExp('^第 ' + sent.ordinal + ' 轮') }),
    })
    const approval = row.getByRole('region', { name: '对话内工具审批' })
    await approval.getByText('等待审批', { exact: true }).waitFor()
    if (mode === 'reject') {
      await approval.getByLabel('已核对操作范围和参数').check()
      await approval.getByLabel('审批说明（拒绝必填）').fill('隔离验收：不允许此轮删除')
      const [response] = await Promise.all([
        page.waitForResponse(value => endpoint(value, '/respond', 'POST')),
        approval.getByRole('button', { name: '拒绝此工具' }).click(),
      ])
      assert.equal(response.status(), 200)
      assert.equal((await response.json()).status, 'rejected')
    }
    await row.getByRole('heading', { name: '第 ' + sent.ordinal + ' 轮 · failed' }).waitFor({ timeout: 55000 })
    await approval.getByText(mode === 'reject' ? '已拒绝' : '服务端已超时处置', { exact: true }).waitFor()
    assert.equal(await row.getByText(/^EXEC_FINISHED/).count(), 0)
    assert.equal(await readFile(proof, 'utf8'), 'local SDK receipt')
    negativeApprovals.push({ mode, turn_id: sent.turn_id, file_preserved: true })
    tested.push(sent)
  }
  // Stop an actual pending deletion before approval, then verify the worker
  // acknowledged the stop and the already-written file survived unchanged.
  const stopped = await send('本机对话验收：删除隔离测试文件')
  const stoppedRow = page.locator('article').filter({
    has: page.getByRole('heading', { name: new RegExp('^第 ' + stopped.ordinal + ' 轮') }),
  })
  await stoppedRow.getByRole('region', { name: '对话内工具审批' }).getByText('等待审批', { exact: true }).waitFor()
  const [cancel] = await Promise.all([
    page.waitForResponse(response => endpoint(response, '/cancel', 'POST')),
    stoppedRow.getByRole('button', { name: '停止当前轮' }).click(),
  ])
  assert.equal(cancel.status(), 200)
  assert.equal((await cancel.json()).turn_id, stopped.turn_id)
  await stoppedRow.getByRole('heading', { name: '第 ' + stopped.ordinal + ' 轮 · cancelled' }).waitFor()
  const cancelledCard = stoppedRow.getByRole('region', { name: '对话内工具审批' })
  await cancelledCard.getByText('已随运行取消', { exact: true }).waitFor()
  assert.equal(await cancelledCard.getByRole('button', { name: '批准此工具' }).count(), 0)
  assert.equal(await readFile(proof, 'utf8'), 'local SDK receipt')
  tested.push(stopped)
  const git = (...args) => execFileSync('git', args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim()
  const mirror = process.env.TEMIS_JOINT_GIT_MIRROR
  assert.ok(mirror)
  const expectedCommit = git('-C', workspace, 'rev-parse', 'HEAD')
  const checks = [
    { text: '本机对话验收：删除隔离测试文件', before: async () => assert.equal(await readFile(proof, 'utf8'), 'local SDK receipt'),
      after: () => assert.rejects(readFile(proof), { code: 'ENOENT' }) },
    { text: '本机对话验收：查询 Git 版本', after: async row => row.getByText(/^git version /).first().waitFor() },
    { text: '本机对话验收：发布到隔离裸库', before: () => assert.equal(git('--git-dir', mirror, 'for-each-ref', 'refs/heads/review'), ''),
      after: () => assert.equal(git('--git-dir', mirror, 'rev-parse', 'refs/heads/review'), expectedCommit) },
  ]
  for (const check of checks) {
    const sent = await send(check.text)
    assert.equal(sent.conversation_id, id)
    const row = page.locator('article').filter({ has: page.getByRole('heading', { name: new RegExp('^第 ' + sent.ordinal + ' 轮') }) })
    const approval = row.getByRole('region', { name: '对话内工具审批' })
    await approval.getByText('等待审批', { exact: true }).waitFor()
    await check.before?.()
    await approval.getByLabel('已核对操作范围和参数').check()
    const [response] = await Promise.all([
      page.waitForResponse(value => endpoint(value, '/respond', 'POST')),
      approval.getByRole('button', { name: '批准此工具' }).click(),
    ])
    assert.equal(response.status(), 200)
    assert.equal((await response.json()).run_id, sent.run_id)
    await row.getByRole('heading', { name: '第 ' + sent.ordinal + ' 轮 · completed' }).waitFor()
    await row.getByText(/^EXEC_FINISHED/).waitFor()
    await check.after(row)
    tested.push(sent)
  }
  const evidence = { framework, conversation_id: id, rounds: tested.map(item => item.turn_id),
    runs: tested.map(item => item.run_id), browser_interception: false, model: 'fixed local fixture',
    tools_verified: ['write_file', 'delete_file', 'run_command', 'git_publish'],
    git_destination: 'isolated local bare repository', published_commit: expectedCommit,
    cancelled_tool_turn: stopped.turn_id, file_preserved_after_stop: true, negative_approvals: negativeApprovals }
  await writeFile(join(output, 'conversation-smoke.json'), JSON.stringify(evidence, null, 2) + '\n')
  console.log(JSON.stringify(evidence))
} finally { await browser.close() }
