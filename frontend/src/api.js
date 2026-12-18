import { useEffect, useState } from 'react'

export async function request(actor, path, options = {}) {
  const response = await fetch('/api' + path, {
    ...options, headers: { ...options.headers, 'X-Actor': actor }
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail || '请求失败，请稍后重试 (' + response.status + ')')
  }
  return response
}

export function explain(error) {
  return error instanceof TypeError ? '网络连接异常，请检查服务后重试' : error.message
}

// 更新查询或切换租户后，即使旧响应先于 abort 到达，也只显示当前请求的结果。
export function useResource(actor, path, generation = 0) {
  const [revision, setRevision] = useState(0)
  const [state, setState] = useState({})
  const key = JSON.stringify([actor, path, revision, generation])
  useEffect(() => {
    const { signal, abort } = scopedController()
    request(actor, path, { signal })
      .then(response => response.json())
      .then(data => { if (!signal.aborted) setState({ key, data }) })
      .catch(error => { if (!signal.aborted) setState({ key, error: explain(error) }) })
    return abort
  }, [key, actor, path])
  return { ...(key === state.key ? state : {}), reload: () => setRevision(n => n + 1) }
}

function scopedController() {
  const controller = new AbortController()
  return { signal: controller.signal, abort: () => controller.abort() }
}
