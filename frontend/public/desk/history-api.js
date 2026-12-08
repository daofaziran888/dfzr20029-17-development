/** 旧号定位接口封装：把「查无记录(404)」「服务尚未答复(中断/不可达)」「重复签出(409)」分开。 */

export class HistoryNotFoundError extends Error {
  constructor(message, feedbackNo, code = 'FEEDBACK_NOT_FOUND') {
    super(message)
    this.name = 'HistoryNotFoundError'
    this.kind = 'not_found'
    this.code = code
    this.feedbackNo = feedbackNo
  }
}

export class ServiceUnansweredError extends Error {
  constructor(message, cause) {
    super(message)
    this.name = 'ServiceUnansweredError'
    this.kind = 'unanswered'
    this.cause = cause
  }
}

export class HistoryConflictError extends Error {
  constructor(message, payload) {
    super(message)
    this.name = 'HistoryConflictError'
    this.kind = 'conflict'
    this.payload = payload || {}
  }
}

export class HistoryApiError extends Error {
  constructor(message, status, payload) {
    super(message)
    this.name = 'HistoryApiError'
    this.kind = 'api'
    this.status = status
    this.payload = payload || {}
  }
}

async function requestJson(path, options = {}, timeoutMs = 20000) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let response
  try {
    response = await fetch(path, {
      ...options,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    })
  } catch (error) {
    // 请求未送达、连接被重置、Playwright 路由中断或超时中止：服务尚未答复。
    if (error instanceof HistoryNotFoundError) throw error
    throw new ServiceUnansweredError(
      '服务尚未答复：查询中断或没有响应，可重试同一编号',
      error,
    )
  } finally {
    clearTimeout(timer)
  }

  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const code = body?.code || ''
    const message = body?.message || body?.detail || `请求失败（HTTP ${response.status}）`
    if (response.status === 404 && code === 'FEEDBACK_NOT_FOUND') {
      throw new HistoryNotFoundError(message, body?.feedback_no || '', code)
    }
    if (response.status === 409 || code === 'DUPLICATE_SIGNBACK') {
      throw new HistoryConflictError(message, body)
    }
    if (response.status === 403 && code === 'QUALIFICATION_INVALID') {
      throw new HistoryApiError(message, 403, body)
    }
    throw new HistoryApiError(message, response.status, body || {})
  }
  return body
}

export function fetchMaterial(feedbackNo) {
  return requestJson(`/api/history/feedback/${encodeURIComponent(feedbackNo)}/material`)
}

export function signBack(feedbackNo, payload) {
  return requestJson(`/api/history/feedback/${encodeURIComponent(feedbackNo)}/sign`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function receivePackage(feedbackNo, payload) {
  return requestJson(`/api/history/feedback/${encodeURIComponent(feedbackNo)}/receive`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateSupplement(feedbackNo, payload) {
  return requestJson(`/api/history/feedback/${encodeURIComponent(feedbackNo)}/supplement`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function makeRequestId(prefix = 'UI') {
  const rand = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
  return `${prefix}-${rand}`
}
