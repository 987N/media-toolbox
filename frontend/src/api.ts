import { demoEnabled, demoApi } from './demo'
export async function api<T = any>(path: string, method = 'GET', body?: unknown): Promise<T> {
  if (demoEnabled) return await demoApi(path, method, body) as T
  const response = await fetch('/api' + path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body)
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `请求失败 (${response.status})`)
  return data as T
}
export interface Task {
  id: string; title: string; source: string; url: string; status: string
  progress: number; speed: string; eta: string; size: string
  directory?: string; error?: string; filename: string; created_at: string; log: string[]; format: string
}
export interface MediaFile { name: string; size: string; mtime: string; source: string }
export const statusNames: Record<string,string> = {
  queued:'等待中', running:'下载中', processing:'处理中', completed:'已完成', failed:'失败', cancelled:'已取消'
}
