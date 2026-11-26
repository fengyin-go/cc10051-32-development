/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type StagnantTask = {
  序号: number
  cursor_id: number
  源系统: string
  实体编码: string
  查询时游标值: string
  confirmed_cursor: number
  推进时间: string
  停滞分钟数: number | null
  停滞原因: string
  当前状态: string
}

export type StagnantQueryResult = {
  ok: boolean
  snapshot_id: number
  snapshot_at: string
  query: {
    min_idle_minutes: number
    源系统: string
    实体编码: string
    排序: string
  }
  page: number
  size: number
  total: number
  items: StagnantTask[]
}

export type BackfillClaim = {
  id: number
  cursor_id: number
  snapshot_id: number | null
  源系统: string
  实体编码: string
  queried_cursor: number
  start_cursor: number
  target_cursor: number
  confirmed_cursor_at_claim: number
  cursor_advanced: boolean
  operator: string
  remark: string
  status: string
  job_id: number | null
  actual_start_cursor?: number
  final_cursor?: number
  created_at: string
}

export type StagnantQueryForm = {
  min_idle_minutes: number
  源系统: string
  实体编码: string
  page: number
  size: number
  snapshot_id?: number | null
}
