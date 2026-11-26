<template>
  <section class="stagnant-panel" data-testid="stagnant-panel">
    <header class="panel-head">
      <h3>停滞任务清单与补数领取</h3>
      <p class="page-desc">
        服务端按真实确认时间（最后一次推进）判定候补资格；同一快照翻页使用同一组条件与排序，不遗漏不重复。
      </p>
    </header>

    <form class="analysis-form" @submit.prevent="search(1, false)">
      <label>
        <span>停滞时长阈值（分钟）</span>
        <input v-model.number="criteria.min_idle_minutes" data-testid="stagnant-min-idle" type="number" min="1" required />
      </label>
      <label>
        <span>来源（源系统）</span>
        <input v-model="criteria.源系统" data-testid="stagnant-source" placeholder="按来源筛选" />
      </label>
      <label>
        <span>实体（实体编码）</span>
        <input v-model="criteria.实体编码" data-testid="stagnant-entity" placeholder="按实体筛选" />
      </label>
      <button class="btn primary" data-testid="stagnant-query" type="submit">按时长查询</button>
      <button class="btn ghost" type="button" @click="resetCriteria">重置条件</button>
    </form>

    <div v-if="result" class="snapshot-banner" data-testid="stagnant-snapshot">
      <span>快照 #{{ result.snapshot_id }}</span>
      <span>阈值 {{ result.query.min_idle_minutes }} 分钟</span>
      <span>来源：{{ result.query.源系统 || '全部' }}</span>
      <span>实体：{{ result.query.实体编码 || '全部' }}</span>
      <span>排序：{{ result.query.排序 }}</span>
      <button class="link" type="button" @click="search(1, false)">按当前条件重新查询</button>
    </div>

    <table class="data-table">
      <thead>
        <tr>
          <th>序号</th>
          <th>源系统</th>
          <th>实体编码</th>
          <th>查询时游标</th>
          <th>当前确认进度</th>
          <th>最后推进时间</th>
          <th>停滞分钟数</th>
          <th>停滞原因</th>
          <th>当前状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="task in result?.items ?? []" :key="task.cursor_id" :data-testid="`stagnant-row-${task.cursor_id}`">
          <td>{{ task.序号 }}</td>
          <td>{{ task.源系统 }}</td>
          <td>{{ task.实体编码 }}</td>
          <td>{{ task.查询时游标值 }}</td>
          <td>{{ task.confirmed_cursor }}</td>
          <td>{{ task.推进时间 ? task.推进时间.slice(0, 19) : '—' }}</td>
          <td>{{ task.停滞分钟数 === null ? '无（从未推进）' : task.停滞分钟数 }}</td>
          <td>
            <span :class="task.停滞原因 === '从未推进' ? 'tag tag-warn' : 'tag'">{{ task.停滞原因 }}</span>
          </td>
          <td>{{ task.当前状态 }}</td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`claim-open-${task.cursor_id}`"
              @click="openClaim(task)"
            >
              领取补数
            </button>
          </td>
        </tr>
        <tr v-if="result && !result.items.length">
          <td colspan="10" class="empty-state">该条件下暂无停滞任务</td>
        </tr>
      </tbody>
    </table>

    <footer v-if="result" class="pager">
      <button class="btn" type="button" :disabled="result.page <= 1" @click="search(result.page - 1, true)">上一页</button>
      <span>第 {{ result.page }} 页 / 共 {{ totalPages }} 页（{{ result.total }} 条）</span>
      <button class="btn" type="button" :disabled="result.page >= totalPages" @click="search(result.page + 1, true)">下一页</button>
    </footer>

    <div v-if="showClaim" class="modal-backdrop" data-testid="claim-modal">
      <form class="modal" @submit.prevent="submitClaim">
        <h3>领取停滞补采范围</h3>
        <dl class="claim-context">
          <dt>源系统 / 实体</dt>
          <dd>{{ claimTarget?.源系统 }} / {{ claimTarget?.实体编码 }}</dd>
          <dt>查询时游标</dt>
          <dd>{{ claimTarget?.查询时游标值 }}</dd>
          <dt>当前确认进度（领用起点）</dt>
          <dd>{{ claimTarget?.confirmed_cursor }}</dd>
        </dl>
        <label class="create-field">
          <span>本次补数目标水位</span>
          <input v-model.number="claimForm.target_cursor" data-testid="claim-target" type="number" min="0" required />
        </label>
        <label class="create-field">
          <span>操作员</span>
          <input v-model="claimForm.operator" data-testid="claim-operator" required />
        </label>
        <label class="create-field">
          <span>备注</span>
          <input v-model="claimForm.remark" data-testid="claim-remark" />
        </label>
        <p v-if="claimMessage" class="error-text">{{ claimMessage }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showClaim = false">取消</button>
          <button class="btn primary" data-testid="claim-submit" type="submit">确认领取</button>
        </div>
      </form>
    </div>

    <section class="claim-list">
      <header class="panel-head">
        <h3>补数领取记录（领用依据可核对）</h3>
        <button class="btn" type="button" @click="loadClaims">刷新记录</button>
      </header>
      <table class="data-table">
        <thead>
          <tr>
            <th>单号</th>
            <th>源系统</th>
            <th>实体编码</th>
            <th>查询时游标</th>
            <th>领用起点</th>
            <th>目标水位</th>
            <th>游标已前移</th>
            <th>状态</th>
            <th>关联作业</th>
            <th>领取时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="claim in claims" :key="claim.id" :data-testid="`claim-row-${claim.id}`">
            <td>{{ claim.id }}</td>
            <td>{{ claim.源系统 }}</td>
            <td>{{ claim.实体编码 }}</td>
            <td>{{ claim.queried_cursor }}</td>
            <td>{{ claim.start_cursor }}</td>
            <td>{{ claim.target_cursor }}</td>
            <td>{{ claim.cursor_advanced ? '是' : '否' }}</td>
            <td>{{ claim.status }}</td>
            <td>{{ claim.job_id ?? '—' }}</td>
            <td>{{ claim.created_at.slice(0, 19) }}</td>
          </tr>
          <tr v-if="!claims.length">
            <td colspan="10" class="empty-state">暂无补数领取记录</td>
          </tr>
        </tbody>
      </table>
    </section>

    <p v-if="message" class="error-text" data-testid="stagnant-message">{{ message }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { claimStagnantTask, listBackfillClaims, queryStagnantTasks } from '@/api/backend-service'
import type { BackfillClaim, StagnantQueryResult, StagnantTask } from '@/data/types'

const criteria = ref({ min_idle_minutes: 60, 源系统: '', 实体编码: '' })
const result = ref<StagnantQueryResult | null>(null)
const message = ref('')
const claims = ref<BackfillClaim[]>([])

const totalPages = computed(() => {
  if (!result.value) return 1
  return Math.max(1, Math.ceil(result.value.total / result.value.size))
})

async function search(page: number, keepSnapshot: boolean) {
  message.value = ''
  try {
    // 同一次分页核对复用同一快照（同一组查询条件和排序），
    // 显式重新查询才生成新快照，保证翻页不遗漏、不重复上页已选项。
    const snapshotId = keepSnapshot && result.value ? result.value.snapshot_id : null
    const payload = {
      min_idle_minutes: criteria.value.min_idle_minutes,
      源系统: criteria.value.源系统.trim(),
      实体编码: criteria.value.实体编码.trim(),
      page,
      size: result.value?.size ?? 10,
      snapshot_id: snapshotId,
    }
    result.value = await queryStagnantTasks(payload)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '停滞任务查询失败'
    result.value = null
  }
}

function resetCriteria() {
  criteria.value = { min_idle_minutes: 60, 源系统: '', 实体编码: '' }
  result.value = null
  message.value = ''
}

const showClaim = ref(false)
const claimTarget = ref<StagnantTask | null>(null)
const claimForm = ref({ target_cursor: 0, operator: '值班操作员', remark: '' })
const claimMessage = ref('')

function openClaim(task: StagnantTask) {
  claimTarget.value = task
  claimForm.value = { target_cursor: task.confirmed_cursor + 50, operator: '值班操作员', remark: '' }
  claimMessage.value = ''
  showClaim.value = true
}

async function submitClaim() {
  if (!claimTarget.value || !result.value) return
  claimMessage.value = ''
  try {
    const resp = await claimStagnantTask(
      claimTarget.value.cursor_id,
      claimForm.value.target_cursor,
      result.value.snapshot_id,
      claimForm.value.operator,
      claimForm.value.remark,
    )
    if (!resp.ok) throw new Error(resp.message)
    showClaim.value = false
    message.value = `领取成功：${resp.message}`
    await loadClaims()
    // 复用当前快照刷新清单，确认进度取服务端最新值，分页成员保持不变。
    if (result.value) await search(result.value.page, true)
  } catch (error) {
    claimMessage.value = error instanceof Error ? error.message : '领取失败'
  }
}

async function loadClaims() {
  try {
    const data = await listBackfillClaims(criteria.value.源系统.trim(), criteria.value.实体编码.trim())
    claims.value = data.items
  } catch (error) {
    message.value = error instanceof Error ? error.message : '领取记录读取失败'
  }
}

onMounted(loadClaims)
</script>
