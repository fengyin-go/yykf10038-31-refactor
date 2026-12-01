import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  context: { check_id?: number; check_revision?: number; operator?: string; remark?: string } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...context }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// --- 跨模块联动 API ---

export async function loadCrossDashboard(): Promise<any> {
  const response = await request('/api/cross/dashboard')
  if (!response.ok) throw new Error('跨模块看板读取失败')
  return await response.json()
}

export async function loadRouteObservations(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/observations`)
  if (!response.ok) throw new Error('路线关联观测加载失败')
  return await response.json()
}

export async function loadRouteIllegalClues(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/illegal-clues`)
  if (!response.ok) throw new Error('路线关联线索加载失败')
  return await response.json()
}

export async function loadReportSummary(reportId: number): Promise<any> {
  const response = await request(`/api/cross/report/${reportId}/summary`)
  if (!response.ok) throw new Error('报告汇总加载失败')
  return await response.json()
}

// --- 关系版本 / 地点补正 / 联动核查 ---

export async function loadRelationVersions(): Promise<any> {
  const response = await request('/api/cross/relations/versions')
  if (!response.ok) throw new Error('关系版本读取失败')
  return await response.json()
}

export async function loadRouteObservationBoard(routeId: number, version?: number): Promise<any> {
  const suffix = version == null ? '' : `?version=${version}`
  const response = await request(`/api/cross/route/${routeId}/observation-board${suffix}`)
  if (!response.ok) throw new Error('路线观测分组加载失败')
  return await response.json()
}

export async function submitLocationCorrection(payload: Record<string, unknown>): Promise<any> {
  const response = await request('/api/cross/corrections', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function confirmLocationCorrection(
  correctionId: number,
  payload: Record<string, unknown> = {},
): Promise<any> {
  const response = await request(`/api/cross/corrections/${correctionId}/confirm`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function openCheck(payload: Record<string, unknown>): Promise<any> {
  const response = await request('/api/cross/checks', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function loadChecks(params: Record<string, string | number> = {}): Promise<any> {
  const query = new URLSearchParams(
    Object.entries(params).map(([key, value]) => [key, String(value)]),
  ).toString()
  const response = await request(`/api/cross/checks?${query}`)
  if (!response.ok) throw new Error('联动核查读取失败')
  return await response.json()
}

export async function runCheckAction(
  checkId: number,
  action: 'interrupt' | 'resume' | 'supplement' | 'audit',
  payload: Record<string, unknown> = {},
): Promise<any> {
  const response = await request(`/api/cross/checks/${checkId}/${action}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}
