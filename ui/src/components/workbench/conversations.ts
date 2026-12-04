import { writeSessionHeaders } from './writeSession'

export async function conversationRequest(path: string, signal: AbortSignal,
  body?: Record<string, unknown> & { request_id: string }): Promise<unknown> {
  const csrf = body ? await writeSessionHeaders(signal) : {}
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET', signal, credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: 'application/json', ...csrf, ...(body ? { 'Content-Type': 'application/json', 'Idempotency-Key': body.request_id } : {}) },
    ...(body ? { body: JSON.stringify(body) } : {}),
  })
  if (!response.ok) {
    const message = { 401: '请先在设置中登录。', 403: '当前账号没有操作权限。', 404: '会话不可见或不存在。', 409: '会话或配置已变化，请刷新核对。' }[response.status as 401 | 403 | 404 | 409]
    throw new Error(message ?? '会话请求失败，请刷新核对。')
  }
  return response.json()
}
