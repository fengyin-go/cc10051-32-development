<template>
  <section class="stagnant-panel" data-testid="backfill-panel">
    <header class="panel-head">
      <h3>停滞补数作业（从领取记录接续实际确认进度）</h3>
      <p class="page-desc">
        启动时服务端再次核对最新确认进度，只领用尚未完成的一段；已完成区间不会按旧停滞结果重新写入。
      </p>
      <div class="page-actions">
        <button class="btn" type="button" @click="load">刷新领取记录</button>
      </div>
    </header>

    <table class="data-table">
      <thead>
        <tr>
          <th>领取单号</th>
          <th>源系统</th>
          <th>实体编码</th>
          <th>查询时游标</th>
          <th>领用起点</th>
          <th>目标水位</th>
          <th>游标已前移</th>
          <th>领取状态</th>
          <th>关联作业</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="claim in claims" :key="claim.id" :data-testid="`backfill-claim-${claim.id}`">
          <td>{{ claim.id }}</td>
          <td>{{ claim.源系统 }}</td>
          <td>{{ claim.实体编码 }}</td>
          <td>{{ claim.queried_cursor }}</td>
          <td>{{ claim.start_cursor }}</td>
          <td>{{ claim.target_cursor }}</td>
          <td>{{ claim.cursor_advanced ? '是' : '否' }}</td>
          <td>{{ claim.status }}</td>
          <td>{{ claim.job_id ?? '—' }}</td>
          <td class="row-actions">
            <button
              v-if="claim.status === '待补采'"
              class="link"
              type="button"
              :data-testid="`backfill-start-${claim.id}`"
              @click="startJob(claim.id)"
            >
              启动补采
            </button>
            <button
              v-if="claim.status === '补采中' && claim.job_id !== null"
              class="link"
              type="button"
              :data-testid="`backfill-confirm-open-${claim.id}`"
              @click="openConfirm(claim)"
            >
              确认进度
            </button>
            <span v-else-if="claim.status === '已闭环'" class="muted-text">已闭环 @ {{ claim.final_cursor ?? '—' }}</span>
          </td>
        </tr>
        <tr v-if="!claims.length">
          <td colspan="10" class="empty-state">暂无停滞补数领取记录，请先在同步游标页领取停滞任务</td>
        </tr>
      </tbody>
    </table>

    <div v-if="confirmTarget" class="modal-backdrop" data-testid="backfill-confirm-modal">
      <form class="modal" @submit.prevent="submitConfirm">
        <h3>确认补采实际进度</h3>
        <dl class="claim-context">
          <dt>补采范围</dt>
          <dd>{{ confirmTarget.actual_start_cursor ?? confirmTarget.start_cursor }} - {{ confirmTarget.target_cursor }}</dd>
          <dt>作业编号</dt>
          <dd>{{ confirmTarget.job_id }}</dd>
        </dl>
        <label class="create-field">
          <span>本次实际确认到的水位</span>
          <input v-model.number="confirmTo" data-testid="backfill-confirm-to" type="number" min="0" required />
        </label>
        <p v-if="message" class="error-text">{{ message }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="confirmTarget = null">取消</button>
          <button class="btn primary" data-testid="backfill-confirm-submit" type="submit">提交确认</button>
        </div>
      </form>
    </div>

    <p v-if="message && !confirmTarget" class="error-text" data-testid="backfill-message">{{ message }}</p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  confirmBackfillJob,
  listBackfillClaims,
  startBackfillJob,
} from '@/api/backend-service'
import type { BackfillClaim } from '@/data/types'

const claims = ref<BackfillClaim[]>([])
const message = ref('')
const confirmTarget = ref<BackfillClaim | null>(null)
const confirmTo = ref(0)

async function load() {
  message.value = ''
  try {
    const data = await listBackfillClaims()
    claims.value = data.items
  } catch (error) {
    message.value = error instanceof Error ? error.message : '领取记录读取失败'
  }
}

async function startJob(claimId: number) {
  message.value = ''
  try {
    const resp = await startBackfillJob(claimId)
    if (!resp.ok) throw new Error(resp.message)
    message.value = resp.message
    await load()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '补采启动失败'
  }
}

function openConfirm(claim: BackfillClaim) {
  confirmTarget.value = claim
  confirmTo.value = claim.target_cursor
  message.value = ''
}

async function submitConfirm() {
  if (!confirmTarget.value || confirmTarget.value.job_id === null) return
  try {
    const resp = await confirmBackfillJob(confirmTarget.value.job_id, confirmTo.value)
    if (!resp.ok) throw new Error(resp.message)
    message.value = resp.message
    confirmTarget.value = null
    await load()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '进度确认失败'
  }
}

onMounted(load)
</script>
