import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  BackfillClaim,
  EntryRow,
  OverviewResult,
  PageResult,
  StagnantQueryForm,
  StagnantQueryResult,
} from '@/data/types'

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
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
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

// ---- 停滞游标补数链路 ----

export async function queryStagnantTasks(form: StagnantQueryForm): Promise<StagnantQueryResult> {
  const response = await request('/api/sync_cursor/stagnant-tasks/query', {
    method: 'POST',
    body: JSON.stringify(form),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({ detail: '停滞任务查询失败' }))
    throw new Error(detail.detail ?? '停滞任务查询失败')
  }
  return await response.json()
}

export async function claimStagnantTask(
  cursorId: number,
  targetCursor: number,
  snapshotId: number | null,
  operator: string,
  remark: string,
): Promise<ActionResult> {
  const query = snapshotId ? `?snapshot_id=${snapshotId}` : ''
  const response = await request(`/api/sync_cursor/${cursorId}/stagnant-claims${query}`, {
    method: 'POST',
    body: JSON.stringify({ target_cursor: targetCursor, operator, remark }),
  })
  return await response.json()
}

export async function listBackfillClaims(
  source = '',
  entity = '',
): Promise<{ items: BackfillClaim[]; total: number }> {
  const params = new URLSearchParams()
  if (source) params.set('源系统', source)
  if (entity) params.set('实体编码', entity)
  const suffix = params.toString() ? `?${params.toString()}` : ''
  const response = await request(`/api/sync_cursor/stagnant-claims${suffix}`)
  if (!response.ok) throw new Error('补数领取记录读取失败')
  return await response.json()
}

export async function startBackfillJob(
  claimId: number,
  operator = '',
): Promise<ActionResult> {
  const response = await request(`/api/record_extract/backfill-claims/${claimId}/start`, {
    method: 'POST',
    body: JSON.stringify({ operator }),
  })
  return await response.json()
}

export async function confirmBackfillJob(
  jobId: number,
  confirmedTo: number,
): Promise<ActionResult> {
  const response = await request(
    `/api/record_extract/${jobId}/backfill-confirm?confirmed_to=${confirmedTo}`,
    { method: 'POST' },
  )
  return await response.json()
}
