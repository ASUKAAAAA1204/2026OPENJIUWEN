import { writeSessionHeaders } from './writeSession'

export async function outcomeReviewRequest(runId: string, signal: AbortSignal, requestId: string, body?: Record<string, unknown>) {
  const headers = body ? await writeSessionHeaders(signal) : {}
  const response = await fetch(`/api/v27/runs/${encodeURIComponent(runId)}/outcome-review`, {
    signal, method: body ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: 'application/json', ...headers, ...(body ? { 'Content-Type': 'application/json', 'Idempotency-Key': requestId } : {}) },
    ...(body ? { body: JSON.stringify({ ...body, request_id: requestId }) } : {}),
  })
  if (!response.ok) throw new Error(response.status === 409 ? '运行或复核已变化，请重新读取。' : response.status === 403 ? '当前账号无权复核。' : '无法确认复核结果，请重新读取。')
  return response.json()
}
