<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 应急救护「开始救护」夜班代办核验入口：任务单必须核验回执/原班权限与经办人 -->
    <div v-if="rescueDialog" class="modal-backdrop" data-testid="rescue-auth-modal">
      <form class="modal rescue-auth-modal" @submit.prevent="submitRescueStart">
        <h3>开始救护 · 代班权限核验</h3>
        <p class="rescue-auth-desc">
          {{ rescueDialog.row['救护编号'] }}（任务 {{ rescueDialog.row['任务编号'] }} · {{ rescueDialog.row['场区'] }}）：
          请用临时代班回执核实现场经办人，或由东区/西区原值班员凭本职权限受理。同一任务只有一个有效经办人。
        </p>
        <label class="create-field">
          <span>核验方式</span>
          <select v-model="rescueForm.auth_mode" data-testid="rescue-auth-mode">
            <option value="receipt">凭临时代班回执</option>
            <option value="direct">原班直接办理权</option>
          </select>
        </label>
        <label v-if="rescueForm.auth_mode === 'receipt'" class="create-field">
          <span>临时代班回执号</span>
          <input v-model="rescueForm.receipt_no" data-testid="rescue-auth-receipt" placeholder="如 DL-EAST-E3-20261207-2100" />
        </label>
        <div class="rescue-auth-grid">
          <label class="create-field"><span>经办人工号</span><input v-model="rescueForm.actor_id" data-testid="rescue-auth-actor-id" /></label>
          <label class="create-field"><span>经办人姓名</span><input v-model="rescueForm.actor_name" data-testid="rescue-auth-actor-name" /></label>
          <label class="create-field"><span>手机设备号</span><input v-model="rescueForm.device_id" data-testid="rescue-auth-device" /></label>
          <label class="create-field"><span>场景时间</span><input v-model="rescueForm.now" type="datetime-local" data-testid="rescue-auth-now" /></label>
        </div>
        <label class="create-field">
          <span>幂等请求键（断线重发须保持一致）</span>
          <input v-model="rescueForm.request_key" data-testid="rescue-auth-key" />
        </label>
        <p v-if="rescueError" class="error-text rescue-auth-error" data-testid="rescue-auth-error">{{ rescueError }}</p>
        <p class="rescue-auth-links">
          完整代办控制台（回执签发/撤回/交回/审计）：<RouterLink to="/night-delegation">夜班代办</RouterLink>
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="closeRescueDialog">取消</button>
          <button class="btn primary" data-testid="rescue-auth-submit" type="submit" :disabled="rescueBusy">
            {{ rescueBusy ? '核验受理中…' : '核验并开始救护' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { acceptRescue } from '@/api/delegation'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 应急救护任务单的「开始救护」代办核验弹窗
const rescueDialog = ref<{ row: EntryRow } | null>(null)
const rescueBusy = ref(false)
const rescueError = ref('')
const rescueForm = reactive({
  auth_mode: 'receipt',
  receipt_no: '',
  actor_id: '',
  actor_name: '',
  device_id: '',
  now: '2026-12-07T21:30',
  request_key: '',
})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function newRescueKey(row: EntryRow): string {
  return `ui-rescue-${String(row['任务编号'] ?? row.id)}-${Date.now().toString(36)}`
}

function openRescueDialog(action: string, row: EntryRow) {
  rescueError.value = ''
  rescueForm.auth_mode = row['代班回执号'] ? 'receipt' : 'direct'
  rescueForm.receipt_no = String(row['代班回执号'] ?? '')
  rescueForm.actor_id = ''
  rescueForm.actor_name = String(row['实际接办人'] ?? '')
  rescueForm.device_id = ''
  rescueForm.now = '2026-12-07T21:30'
  rescueForm.request_key = newRescueKey(row)
  rescueDialog.value = { row }
}

function closeRescueDialog() {
  if (rescueBusy.value) return
  rescueDialog.value = null
  rescueError.value = ''
}

async function submitRescueStart() {
  const dialog = rescueDialog.value
  if (!dialog) return
  const taskRef = String(dialog.row['任务编号'] ?? '')
  rescueBusy.value = true
  rescueError.value = ''
  try {
    const outcome = await acceptRescue({
      task_ref: taskRef,
      auth_mode: rescueForm.auth_mode,
      receipt_no: rescueForm.auth_mode === 'receipt' ? rescueForm.receipt_no : null,
      actor_id: rescueForm.actor_id || undefined,
      actor_name: rescueForm.actor_name || undefined,
      device_id: rescueForm.device_id || undefined,
      request_key: rescueForm.request_key,
      now: rescueForm.now || undefined,
    })
    if (!outcome.ok) {
      rescueError.value = outcome.message + (outcome.code ? `（${outcome.code}）` : '')
      return
    }
    rescueDialog.value = null
    errorMessage.value = ''
    await reload()
  } catch (error) {
    rescueError.value = error instanceof Error ? error.message : '核验受理失败'
  } finally {
    rescueBusy.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  // 夜班高风险任务单的「开始救护」走代办权限核验入口，而不是无鉴权的通用动作。
  if (meta.key === 'emergency_rescue' && action === '开始救护' && row['任务编号']) {
    openRescueDialog(action, row)
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.rescue-auth-modal { width: min(620px, 100%); }
.rescue-auth-desc { font-size: 13px; line-height: 1.7; color: #3f574c; background: #f6f8f5; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin: 0 0 12px; }
.create-field select { width: 100%; box-sizing: border-box; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; background: #fff; }
.rescue-auth-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 12px; }
.rescue-auth-error { margin: 6px 0; font-size: 13px; line-height: 1.6; }
.rescue-auth-links { font-size: 12px; color: var(--muted); margin: 4px 0 10px; }
.rescue-auth-links a { color: var(--brand); }
@media (max-width: 560px) { .rescue-auth-grid { grid-template-columns: 1fr; } }
</style>
