<template>
  <section class="page delegation-page" data-testid="delegation-page">
    <header class="page-head">
      <div>
        <h2>夜班代办授权 · 高风险记录</h2>
        <p class="page-desc">
          临时代班回执限定<strong>班次、场区、明确风险记录</strong>；应急救护「开始救护」时核验现场经办人，
          受理后把实际接办人关联到应急救护与风险评估记录。撤回与接办并发时，同一任务只有一个有效经办人。
          可从这里分别用两部手机发起第一项正式处置，并回查回执与审计事件。
        </p>
      </div>
      <div class="page-actions clock-box">
        <label class="clock-field">
          <span>场景时间（用于班次核验/演练）</span>
          <input v-model="clock" type="datetime-local" data-testid="clock-input" />
        </label>
        <button class="btn" type="button" data-testid="refresh" @click="refresh">刷新态势</button>
        <RouterLink class="btn" to="/emergency_rescue">查看应急救护</RouterLink>
        <RouterLink class="btn" to="/risk_assess">查看风险评估</RouterLink>
      </div>
    </header>

    <p v-if="loading" class="status-legend" role="status">正在读取夜班代办态势…</p>

    <div v-if="banner" class="result-banner" :class="banner.ok ? 'ok' : 'fail'" data-testid="result-banner" :data-ok="String(banner.ok)">
      <div class="banner-head">
        <strong>{{ banner.ok ? '✓ 受理成功' : '✕ 已拒绝 / 冲突' }}</strong>
        <span v-if="banner.code" class="code-chip" data-testid="result-code">{{ banner.code }}</span>
        <span v-if="banner.replayed" class="replay-chip">断线重发 · 保留首次结果</span>
        <button class="link banner-close" type="button" @click="banner = null">关闭</button>
      </div>
      <p class="banner-message" data-testid="result-message">{{ banner.message }}</p>
      <p v-if="banner.acceptance" class="banner-meta">
        有效经办人：<strong>{{ banner.acceptance.handler_name }}</strong>
        （{{ banner.acceptance.auth_label || banner.acceptance.auth_mode }}）
        <template v-if="banner.acceptance.receipt_no"> · 回执 {{ banner.acceptance.receipt_no }}</template>
        · 受理时间 {{ banner.acceptance.accepted_at }}
      </p>
      <div v-if="banner.guide" class="banner-guide" data-testid="banner-guide">
        <p><strong>如何交回责任：</strong>{{ banner.guide.scene_hint }}</p>
        <ol>
          <li v-for="(step, i) in banner.guide.steps" :key="i">{{ step }}</li>
        </ol>
        <button class="btn primary" type="button" data-testid="goto-handback" @click="goHandback(banner.task?.task_ref || acceptForm.task_ref)">
          前往交回责任
        </button>
      </div>
    </div>

    <!-- 任务态势卡片 -->
    <div class="task-grid" data-testid="task-board">
      <article v-for="task in meta?.tasks ?? []" :key="task.task_ref" class="task-card" :data-testid="`task-card-${task.task_ref}`">
        <div class="task-card-head">
          <span class="task-ref">{{ task.task_ref }}</span>
          <span class="zone-chip" :class="task.zone_code.toLowerCase()">{{ task.zone_name }} · {{ task.zone_code }}</span>
        </div>
        <p class="task-title">{{ task.title }}</p>
        <p class="task-links">
          {{ task.rescue_code }} / {{ task.risk_code }} / {{ task.tree_code }}
        </p>
        <p class="handler-line" :data-testid="`handler-${task.task_ref}`">
          <template v-if="task.current_handler">
            当前可现场控制：<strong>{{ task.current_handler.handler_name }}</strong>
            <span class="auth-tag">{{ task.current_handler.auth_label || task.current_handler.auth_mode }}</span>
          </template>
          <template v-else>
            <span class="muted">暂无有效经办人（第一项正式处置尚未受理）</span>
          </template>
        </p>
      </article>
    </div>

    <!-- 两部手机发起第一项正式处置 -->
    <section class="panel" data-testid="accept-panel">
      <h3>① 应急救护「开始救护」核验入口 · 两部手机分别发起</h3>
      <div class="phone-grid">
        <article class="phone-card" data-testid="phone-card-ning">
          <header><strong>手机① 夜班代办员 · 宁代班</strong><span class="phone-id">PHONE-NING-01</span></header>
          <p>东区夜班，只替东区接收高风险任务；凭临时代班回执 <code>DL-EAST-E3-20261207-2100</code> 核验 E3。</p>
          <label class="field-line"><span>任务</span>
            <select v-model="phone1Task" data-testid="phone1-task">
              <option v-for="t in eastTasks" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}（{{ t.zone_name }}）</option>
            </select>
          </label>
          <label class="field-line"><span>幂等请求键</span>
            <input v-model="phone1Key" data-testid="phone1-key" />
            <button class="btn ghost mini" type="button" @click="phone1Key = newKey('ui-ning')">换键</button>
          </label>
          <div class="btn-row">
            <button class="btn primary" type="button" data-testid="phone-1-accept" :disabled="busy === 'phone1'" @click="phoneAccept('ning')">
              {{ busy === 'phone1' ? '提交中…' : '手机①发起第一项正式处置' }}
            </button>
            <button class="btn" type="button" data-testid="phone-1-retry" @click="retryLast('ning')">断线重发同一请求</button>
          </div>
        </article>

        <article class="phone-card" data-testid="phone-card-he">
          <header><strong>手机② 原值班员 · 贺守东</strong><span class="phone-id">PHONE-HE-02</span></header>
          <p>原班回岗，持有东区直接办理权，无需回执；与代班受理形成并发冲突时由事务仲裁唯一经办人。</p>
          <label class="field-line"><span>任务</span>
            <select v-model="phone2Task" data-testid="phone2-task">
              <option v-for="t in meta?.tasks ?? []" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}（{{ t.zone_name }}）</option>
            </select>
          </label>
          <label class="field-line"><span>幂等请求键</span>
            <input v-model="phone2Key" data-testid="phone2-key" />
            <button class="btn ghost mini" type="button" @click="phone2Key = newKey('ui-he')">换键</button>
          </label>
          <div class="btn-row">
            <button class="btn primary" type="button" data-testid="phone-2-accept" :disabled="busy === 'phone2'" @click="phoneAccept('he')">
              {{ busy === 'phone2' ? '提交中…' : '手机②发起第一项正式处置' }}
            </button>
            <button class="btn" type="button" data-testid="phone-2-retry" @click="retryLast('he')">断线重发同一请求</button>
          </div>
        </article>
      </div>

      <details class="advanced">
        <summary>自定义核验请求（回执号 / 经办人 / 设备 / 幂等键）</summary>
        <div class="analysis-form">
          <label><span>任务编号</span>
            <select v-model="acceptForm.task_ref" data-testid="accept-task">
              <option v-for="t in meta?.tasks ?? []" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}（{{ t.zone_name }}）</option>
            </select>
          </label>
          <label><span>核验方式</span>
            <select v-model="acceptForm.auth_mode" data-testid="accept-mode">
              <option value="receipt">凭临时代班回执</option>
              <option value="direct">原班直接权限</option>
            </select>
          </label>
          <label v-if="acceptForm.auth_mode === 'receipt'"><span>回执号</span>
            <input v-model="acceptForm.receipt_no" data-testid="accept-receipt" placeholder="DL-…" />
          </label>
          <label><span>经办人工号</span><input v-model="acceptForm.actor_id" data-testid="accept-actor-id" /></label>
          <label><span>经办人姓名</span><input v-model="acceptForm.actor_name" data-testid="accept-actor-name" /></label>
          <label><span>手机设备号</span><input v-model="acceptForm.device_id" data-testid="accept-device" /></label>
          <label><span>幂等键</span><input v-model="acceptForm.request_key" data-testid="accept-key" /></label>
          <button class="btn primary" type="button" data-testid="accept-submit" :disabled="busy === 'custom'" @click="submitCustomAccept">
            {{ busy === 'custom' ? '提交中…' : '提交开始救护核验' }}
          </button>
        </div>
      </details>

      <div class="scope-checks" data-testid="scope-checks">
        <p><strong>跨区 / 旧权限核对（均应被拒绝并留痕）：</strong></p>
        <div class="btn-row wrap">
          <button class="btn" type="button" data-testid="scope-east-to-west" :disabled="busy === 'scope1'" @click="scopeAttempt('east-to-west')">
            东区 E3 回执 → 领西区 W3
          </button>
          <button class="btn" type="button" data-testid="scope-old-west" :disabled="busy === 'scope2'" @click="scopeAttempt('old-west')">
            旧西区过期回执 → W3
          </button>
          <button class="btn" type="button" data-testid="scope-direct-west" :disabled="busy === 'scope3'" @click="scopeAttempt('direct-west')">
            东区原班直办 → 西区 W3
          </button>
          <button class="btn" type="button" data-testid="scope-e3-to-e4" :disabled="busy === 'scope4'" @click="scopeAttempt('e3-to-e4')">
            E3 回执 → 清单外 E4
          </button>
        </div>
      </div>
    </section>

    <!-- 回执台账 -->
    <section class="panel">
      <div class="panel-head">
        <h3>② 临时代班回执台账（可回查）</h3>
        <button class="btn primary" type="button" data-testid="open-create-receipt" @click="openCreate">21:00 代班申请 · 签发新回执</button>
      </div>
      <div class="receipt-grid">
        <article v-for="r in receipts" :key="r.receipt_no" class="receipt-card" :data-testid="`receipt-card-${r.receipt_no}`">
          <div class="receipt-head">
            <code class="receipt-no" data-testid="receipt-no">{{ r.receipt_no }}</code>
            <span class="status-badge" :class="statusClass(r.status)" :data-testid="`receipt-status-${r.receipt_no}`">{{ statusLabel(r.status) }}</span>
          </div>
          <dl class="receipt-meta">
            <dt>班次</dt><dd>{{ r.shift_label }}</dd>
            <dt>场区</dt><dd>{{ r.zone_name }}（{{ r.zone_code }}）</dd>
            <dt>授权风险记录</dt>
            <dd class="chip-row">
              <span v-for="ref in r.risk_refs" :key="ref" class="risk-chip">{{ ref }}</span>
            </dd>
            <dt>代办员</dt><dd>{{ r.delegate_name }}（{{ r.delegate_id }}）</dd>
            <dt>原值班员</dt><dd>{{ r.original_name || '—' }}</dd>
            <dt>撤回</dt><dd>{{ r.revoke_reason ? `${r.revoked_at} · ${r.revoke_reason}` : '未撤回' }}</dd>
          </dl>
          <p class="scope-note">{{ r.scope_note }}</p>
          <div class="btn-row wrap">
            <button class="btn mini" type="button" :data-testid="`receipt-detail-${r.receipt_no}`" @click="toggleDetail(r)">回查事件</button>
            <button v-if="r.status === 'ISSUED'" class="btn mini primary" type="button"
              :data-testid="`receipt-sign-${r.receipt_no}`" @click="receiptAction(r, 'sign')">代办签收</button>
            <button v-if="r.status === 'SIGNED'" class="btn mini primary" type="button"
              :data-testid="`receipt-dispatch-${r.receipt_no}`" @click="receiptAction(r, 'dispatch')">正式派出</button>
            <button v-if="['SIGNED','DISPATCHED'].includes(r.status)" class="btn mini danger" type="button"
              :data-testid="`receipt-revoke-toggle-${r.receipt_no}`" @click="toggleRevoke(r)">原班回岗撤回</button>
          </div>
          <div v-if="revokeOpenNo === r.receipt_no" class="revoke-box">
            <input v-model="revokeReason" data-testid="revoke-reason" placeholder="撤回原因（原班回岗）" />
            <button class="btn mini danger" type="button" :data-testid="`receipt-revoke-${r.receipt_no}`"
              :disabled="busy === `revoke-${r.receipt_no}`" @click="confirmRevoke(r)">确认撤回</button>
          </div>
          <div v-if="detailNo === r.receipt_no && detailReceipt" class="detail-timeline" data-testid="receipt-detail">
            <p class="muted">回执生命周期事件（{{ detailReceipt.events?.length ?? 0 }} 条）</p>
            <ul class="event-mini-list">
              <li v-for="e in detailReceipt.events" :key="e.id" :class="{ bad: !e.ok }">
                <span class="ev-at">{{ e.at }}</span>
                <span class="ev-type">{{ e.event_type }}</span>
                <span class="ev-msg">{{ e.message }}</span>
              </li>
            </ul>
          </div>
        </article>
      </div>
    </section>

    <!-- 交回责任 -->
    <section class="panel" ref="handbackSection" data-testid="handback-panel">
      <h3>③ 交回责任（仍在现场的人可查、可办）</h3>
      <div class="handback-layout">
        <div class="handback-guide" data-testid="handback-guide">
          <label><span>任务</span>
            <select v-model="hbTask" @change="syncHandbackActor">
              <option v-for="t in meta?.tasks ?? []" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}（{{ t.zone_name }}）</option>
            </select>
          </label>
          <p v-if="hbGuide" class="guide-hint">{{ hbGuide.scene_hint }}</p>
          <ol v-if="hbGuide">
            <li v-for="(step, i) in hbGuide.steps" :key="i">{{ step }}</li>
          </ol>
          <p class="muted">接口：<code>{{ hbGuide?.return_endpoint || 'POST /api/delegation/handback' }}</code></p>
        </div>
        <form class="handback-form" @submit.prevent="submitHandback">
          <label><span>交回人工号</span><input v-model="hbActorId" data-testid="hb-actor-id" /></label>
          <label><span>交回人姓名</span><input v-model="hbActorName" data-testid="hb-actor-name" /></label>
          <label><span>交回对象</span><input v-model="hbToName" data-testid="hb-to-name" /></label>
          <label><span>现场情况/交回说明</span><textarea v-model="hbNote" rows="3" data-testid="hb-note"></textarea></label>
          <button class="btn primary" type="submit" data-testid="handback-submit" :disabled="busy === 'handback'">
            {{ busy === 'handback' ? '登记中…' : '确认交回责任' }}
          </button>
        </form>
      </div>
    </section>

    <!-- 措施补交 -->
    <section class="panel">
      <h3>④ 第一项措施 / 现场准备补交（关联风险处置记录）</h3>
      <form class="analysis-form" @submit.prevent="submitMeasure">
        <label><span>任务</span>
          <select v-model="mTask" data-testid="measure-task">
            <option v-for="t in meta?.tasks ?? []" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}</option>
          </select>
        </label>
        <label><span>类型</span>
          <select v-model="mKind" data-testid="measure-kind">
            <option>现场准备</option><option>第一项措施</option><option>处置措施</option><option>巡检记录</option>
          </select>
        </label>
        <label><span>提交人工号</span><input v-model="mActorId" data-testid="measure-actor-id" /></label>
        <label><span>提交人姓名</span><input v-model="mActorName" data-testid="measure-actor-name" /></label>
        <label class="grow"><span>内容</span><input v-model="mContent" data-testid="measure-content" placeholder="如：补交警戒布设、支撑物料就位；第一项正式处置措施…" /></label>
        <button class="btn primary" type="submit" data-testid="measure-submit" :disabled="busy === 'measure'">
          {{ busy === 'measure' ? '提交中…' : '提交记录' }}
        </button>
      </form>
    </section>

    <!-- 审计事件流 -->
    <section class="panel">
      <div class="panel-head">
        <h3>⑤ 可回查审计事件流</h3>
        <label class="event-filter"><span>按任务过滤</span>
          <select v-model="eventTask" data-testid="event-filter-task">
            <option value="">全部</option>
            <option v-for="t in meta?.tasks ?? []" :key="t.task_ref" :value="t.task_ref">{{ t.task_ref }}</option>
          </select>
        </label>
      </div>
      <div class="table-scroll">
        <table class="data-table" data-testid="events-table">
          <thead>
            <tr><th>时间</th><th>事件</th><th>任务</th><th>回执</th><th>行为人/设备</th><th>结果</th><th>说明</th></tr>
          </thead>
          <tbody>
            <tr v-for="e in filteredEvents" :key="e.id" :data-testid="`event-${e.id}`">
              <td class="nowrap">{{ e.at }}</td>
              <td>{{ e.event_type }}</td>
              <td>{{ e.task_ref || '—' }}</td>
              <td class="nowrap">{{ e.receipt_no || '—' }}</td>
              <td>{{ e.actor_name || e.actor_id || '—' }}<br /><span class="muted small">{{ e.device_id || '' }}</span></td>
              <td><span :class="e.ok ? 'ok-text' : 'bad-text'">{{ e.ok ? '成功' : (e.code || '拒绝') }}</span></td>
              <td class="event-message">{{ e.message }}</td>
            </tr>
            <tr v-if="!filteredEvents.length"><td colspan="7" class="empty-state">暂无事件</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 签发新回执弹窗 -->
    <div v-if="showCreate" class="modal-backdrop" data-testid="create-receipt-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>签发夜班临时代班回执</h3>
        <label class="create-field"><span>代办员姓名</span><input v-model="createForm.delegate_name" data-testid="create-delegate-name" required /></label>
        <label class="create-field"><span>代办员工号（可留空自动匹配）</span><input v-model="createForm.delegate_id" data-testid="create-delegate-id" /></label>
        <label class="create-field"><span>场区</span>
          <select v-model="createForm.zone_code" data-testid="create-zone">
            <option value="EAST">东区 EAST</option>
            <option value="WEST">西区 WEST</option>
          </select>
        </label>
        <fieldset class="scope-picker">
          <legend>明确授权的高风险记录（可多选）</legend>
          <label v-for="t in zoneTasks" :key="t.task_ref" class="check-line">
            <input type="checkbox" :value="t.task_ref" v-model="createForm.risk_refs" data-testid="create-risk-ref" />
            {{ t.task_ref }} · {{ t.title }}
          </label>
        </fieldset>
        <div class="two-col">
          <label class="create-field"><span>班次开始</span><input type="datetime-local" v-model="createForm.shift_start" data-testid="create-shift-start" required /></label>
          <label class="create-field"><span>班次结束</span><input type="datetime-local" v-model="createForm.shift_end" data-testid="create-shift-end" required /></label>
        </div>
        <label class="create-field"><span>交接原因</span><input v-model="createForm.reason" data-testid="create-reason" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" type="submit" data-testid="create-receipt-submit" :disabled="busy === 'create'">
            {{ busy === 'create' ? '签发中…' : '签发回执（待签收）' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  acceptRescue,
  createReceipt,
  getDelegationMeta,
  getReceipt,
  handbackTask,
  listEvents,
  listReceipts,
  receiptAction as apiReceiptAction,
  submitMeasure as submitMeasureApi,
  type DelegationMeta,
  type DelegationOutcome,
  type HandbackGuide,
  type Receipt,
  type ReceiptEvent,
} from '@/api/delegation'

const EAST_E3 = 'DL-EAST-E3-20261207-2100'
const WEST_OLD = 'DL-WEST-W3-20261206-2100'

const meta = ref<DelegationMeta | null>(null)
const receipts = ref<Receipt[]>([])
const events = ref<ReceiptEvent[]>([])
const loading = ref(true)
const busy = ref('')
const banner = ref<DelegationOutcome | null>(null)
const clock = ref('2026-12-07T21:30')

const phone1Task = ref('E3')
const phone1Key = ref(newKey('ui-ning'))
const phone2Task = ref('E3')
const phone2Key = ref(newKey('ui-he'))
const lastPayloads = reactive<Record<string, Record<string, unknown>>>({})

const acceptForm = reactive({
  task_ref: 'E3',
  auth_mode: 'receipt',
  receipt_no: EAST_E3,
  actor_id: 'NING-DAIBAN',
  actor_name: '宁代班',
  device_id: 'PHONE-NING-01',
  request_key: newKey('custom'),
})

const showCreate = ref(false)
const createForm = reactive({
  delegate_name: '宁代班',
  delegate_id: 'NING-DAIBAN',
  zone_code: 'EAST',
  risk_refs: ['E3'] as string[],
  shift_start: '2026-12-07T21:00',
  shift_end: '2026-12-08T08:00',
  reason: '东区夜班高风险任务代办申请',
})

const detailNo = ref<string | null>(null)
const detailReceipt = ref<Receipt | null>(null)
const revokeOpenNo = ref<string | null>(null)
const revokeReason = ref('原值班员回岗，撤回夜班代办')

const hbTask = ref('E3')
const hbActorId = ref('NING-DAIBAN')
const hbActorName = ref('宁代班')
const hbToName = ref('贺守东')
const hbNote = ref('现场警戒与临时支护已就位，申请交回责任')
const handbackSection = ref<HTMLElement | null>(null)

const mTask = ref('E3')
const mKind = ref('现场准备')
const mActorId = ref('NING-DAIBAN')
const mActorName = ref('宁代班')
const mContent = ref('')

const eventTask = ref('')

const eastTasks = computed(() => (meta.value?.tasks ?? []).filter((t) => t.zone_code === 'EAST'))
const zoneTasks = computed(() => (meta.value?.tasks ?? []).filter((t) => t.zone_code === createForm.zone_code))
const hbGuide = computed<HandbackGuide | null>(
  () => meta.value?.tasks.find((t) => t.task_ref === hbTask.value)?.guide ?? null,
)
const filteredEvents = computed(() =>
  eventTask.value ? events.value.filter((e) => e.task_ref === eventTask.value) : events.value,
)

function newKey(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

function nowParam(): string | undefined {
  return clock.value ? clock.value.replace('T', 'T') : undefined
}

function showBanner(outcome: DelegationOutcome) {
  banner.value = outcome
}

async function refresh() {
  loading.value = true
  try {
    const [m, r, e] = await Promise.all([
      getDelegationMeta(),
      listReceipts(),
      listEvents({ limit: 300 }),
    ])
    meta.value = m
    receipts.value = r.items
    events.value = e.items
    syncHandbackActor()
  } catch (error) {
    banner.value = { ok: false, code: 'LOAD_FAILED', message: error instanceof Error ? error.message : '态势读取失败' }
  } finally {
    loading.value = false
  }
}

async function runAction(key: string, payload: Record<string, unknown>): Promise<DelegationOutcome | null> {
  busy.value = key
  try {
    const outcome = await acceptRescue(payload)
    showBanner(outcome)
    await refresh()
    return outcome
  } catch (error) {
    const outcome: DelegationOutcome = {
      ok: false, code: 'NETWORK_ERROR',
      message: error instanceof Error ? error.message : '请求失败（应用断线？请用同一幂等键重发）',
    }
    showBanner(outcome)
    return outcome
  } finally {
    busy.value = ''
  }
}

function phonePayload(which: 'ning' | 'he'): Record<string, unknown> {
  if (which === 'ning') {
    return {
      task_ref: phone1Task.value,
      receipt_no: EAST_E3,
      actor_id: 'NING-DAIBAN',
      actor_name: '宁代班',
      device_id: 'PHONE-NING-01',
      request_key: phone1Key.value,
      now: nowParam(),
    }
  }
  const east = phone2Task.value !== 'W3'
  return {
    task_ref: phone2Task.value,
    auth_mode: 'direct',
    receipt_no: null,
    actor_id: east ? 'HE-SHOUDONG' : 'HE-SHOUDONG',
    actor_name: '贺守东',
    device_id: 'PHONE-HE-02',
    request_key: phone2Key.value,
    now: nowParam(),
  }
}

async function phoneAccept(which: 'ning' | 'he') {
  const payload = phonePayload(which)
  lastPayloads[which] = payload
  await runAction(which === 'ning' ? 'phone1' : 'phone2', payload)
}

async function retryLast(which: 'ning' | 'he') {
  const payload = lastPayloads[which] ?? phonePayload(which)
  // 重发必须沿用原请求键，服务端据此保留首次实际接办结果。
  await runAction(which === 'ning' ? 'phone1' : 'phone2', { ...payload, now: nowParam() })
}

async function submitCustomAccept() {
  const payload: Record<string, unknown> = {
    task_ref: acceptForm.task_ref,
    auth_mode: acceptForm.auth_mode,
    receipt_no: acceptForm.auth_mode === 'receipt' ? acceptForm.receipt_no : null,
    actor_id: acceptForm.actor_id,
    actor_name: acceptForm.actor_name,
    device_id: acceptForm.device_id,
    request_key: acceptForm.request_key,
    now: nowParam(),
  }
  lastPayloads.custom = payload
  await runAction('custom', payload)
}

async function scopeAttempt(kind: 'east-to-west' | 'old-west' | 'direct-west' | 'e3-to-e4') {
  const base = { now: nowParam() }
  const presets: Record<typeof kind, Record<string, unknown>> = {
    'east-to-west': {
      ...base, task_ref: 'W3', receipt_no: EAST_E3,
      actor_id: 'NING-DAIBAN', actor_name: '宁代班', device_id: 'PHONE-NING-01',
      request_key: `ui-scope-east-w3-${Date.now().toString(36)}`,
    },
    'old-west': {
      ...base, task_ref: 'W3', receipt_no: WEST_OLD,
      actor_id: 'QI-XI', actor_name: '祁西', device_id: 'PHONE-QI-03',
      request_key: `ui-scope-old-w3-${Date.now().toString(36)}`,
    },
    'direct-west': {
      ...base, task_ref: 'W3', auth_mode: 'direct', receipt_no: null,
      actor_id: 'HE-SHOUDONG', actor_name: '贺守东', device_id: 'PHONE-HE-02',
      request_key: `ui-scope-he-w3-${Date.now().toString(36)}`,
    },
    'e3-to-e4': {
      ...base, task_ref: 'E4', receipt_no: EAST_E3,
      actor_id: 'NING-DAIBAN', actor_name: '宁代班', device_id: 'PHONE-NING-01',
      request_key: `ui-scope-e3-e4-${Date.now().toString(36)}`,
    },
  }
  await runAction(`scope-${kind}`, presets[kind])
}

function openCreate() {
  createForm.risk_refs = createForm.zone_code === 'EAST' ? ['E3'] : ['W3']
  showCreate.value = true
}

async function submitCreate() {
  if (!createForm.risk_refs.length) {
    banner.value = { ok: false, code: 'MISSING_RISK_SCOPE', message: '请至少勾选一个明确授权的高风险记录' }
    return
  }
  busy.value = 'create'
  try {
    const outcome = await createReceipt({
      delegate_name: createForm.delegate_name,
      delegate_id: createForm.delegate_id || undefined,
      zone_code: createForm.zone_code,
      risk_refs: createForm.risk_refs,
      shift_start: createForm.shift_start ? `${createForm.shift_start.replace('T', 'T')}:00` : undefined,
      shift_end: createForm.shift_end ? `${createForm.shift_end.replace('T', 'T')}:00` : undefined,
      reason: createForm.reason,
      actor_id: createForm.delegate_id,
      actor_name: createForm.delegate_name,
      now: nowParam(),
    })
    banner.value = outcome
    if (outcome.ok) showCreate.value = false
    await refresh()
  } catch (error) {
    banner.value = { ok: false, code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '签发失败' }
  } finally {
    busy.value = ''
  }
}

async function toggleDetail(r: Receipt) {
  if (detailNo.value === r.receipt_no) {
    detailNo.value = null
    detailReceipt.value = null
    return
  }
  detailNo.value = r.receipt_no
  try {
    const resp = await getReceipt(r.receipt_no)
    detailReceipt.value = resp.receipt
  } catch (error) {
    banner.value = { ok: false, code: 'LOAD_FAILED', message: error instanceof Error ? error.message : '回执回查失败' }
  }
}

function toggleRevoke(r: Receipt) {
  revokeOpenNo.value = revokeOpenNo.value === r.receipt_no ? null : r.receipt_no
  revokeReason.value = '原值班员回岗，撤回夜班代办'
}

async function receiptAction(r: Receipt, action: 'sign' | 'dispatch') {
  const actor = action === 'sign'
    ? { actor_id: r.delegate_id, actor_name: r.delegate_name, device_id: r.delegate_device }
    : { actor_id: 'WU-DIAODU', actor_name: '吴调度', device_id: 'PHONE-WU-00' }
  busy.value = action === 'sign' ? `sign-${r.receipt_no}` : `dispatch-${r.receipt_no}`
  try {
    const outcome = await apiReceiptAction(r.receipt_no, action, { ...actor, now: nowParam() })
    banner.value = outcome
    await refresh()
  } catch (error) {
    banner.value = { ok: false, code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '操作失败' }
  } finally {
    busy.value = ''
  }
}

async function confirmRevoke(r: Receipt) {
  busy.value = `revoke-${r.receipt_no}`
  try {
    const outcome = await apiReceiptAction(r.receipt_no, 'revoke', {
      actor_id: r.original_id || 'HE-SHOUDONG',
      actor_name: r.original_name || '贺守东',
      reason: revokeReason.value || '原值班员回岗，撤回夜班代办',
      now: nowParam(),
    })
    banner.value = outcome
    revokeOpenNo.value = null
    await refresh()
  } catch (error) {
    banner.value = { ok: false, code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '撤回失败' }
  } finally {
    busy.value = ''
  }
}

function syncHandbackActor() {
  const task = meta.value?.tasks.find((t) => t.task_ref === hbTask.value)
  const handler = task?.current_handler || task?.active_acceptance
  if (handler) {
    hbActorId.value = handler.handler_id
    hbActorName.value = handler.handler_name
  } else if (hbTask.value === 'W3') {
    hbActorId.value = 'QI-XI'
    hbActorName.value = '祁西'
  } else {
    hbActorId.value = 'NING-DAIBAN'
    hbActorName.value = '宁代班'
  }
  hbToName.value = hbTask.value === 'W3' ? '纪西值' : '贺守东'
}

async function submitHandback() {
  busy.value = 'handback'
  try {
    const outcome = await handbackTask({
      task_ref: hbTask.value,
      actor_id: hbActorId.value,
      actor_name: hbActorName.value,
      to_actor_name: hbToName.value,
      note: hbNote.value,
      now: nowParam(),
      request_key: newKey('hb'),
    })
    banner.value = outcome
    await refresh()
  } catch (error) {
    banner.value = { ok: false, code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '交回失败' }
  } finally {
    busy.value = ''
  }
}

async function submitMeasure() {
  if (!mContent.value.trim()) {
    banner.value = { ok: false, code: 'MEASURE_CONTENT_REQUIRED', message: '请填写措施/准备内容' }
    return
  }
  busy.value = 'measure'
  try {
    const outcome = await submitMeasureApi(mTask.value, {
      actor_id: mActorId.value,
      actor_name: mActorName.value,
      kind: mKind.value,
      content: mContent.value,
      now: nowParam(),
      request_key: newKey('m'),
    })
    banner.value = outcome
    if (outcome.ok) mContent.value = ''
    await refresh()
  } catch (error) {
    banner.value = { ok: false, code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '措施提交失败' }
  } finally {
    busy.value = ''
  }
}

function goHandback(taskRef?: string) {
  if (taskRef) hbTask.value = taskRef
  syncHandbackActor()
  handbackSection.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function statusClass(status: string): string {
  if (status === 'DISPATCHED') return 'st-dispatched'
  if (status === 'SIGNED') return 'st-signed'
  if (status === 'ISSUED') return 'st-issued'
  if (status === 'REVOKED') return 'st-revoked'
  if (status === 'EXPIRED') return 'st-expired'
  return ''
}

function statusLabel(status: string): string {
  return { ISSUED: '已签发待签收', SIGNED: '已签收', DISPATCHED: '已正式派出', REVOKED: '已撤回', EXPIRED: '已过期' }[status] || status
}

onMounted(refresh)
</script>

<style scoped>
.clock-box { align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.clock-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.clock-field input { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit; }
.result-banner { border-radius: 10px; padding: 14px 16px; margin: 12px 0 18px; border: 1px solid; background: #fff; }
.result-banner.ok { border-color: #86c99a; background: #f0f9f2; }
.result-banner.fail { border-color: #e3a0a0; background: #fdf3f2; }
.banner-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.banner-message { margin: 8px 0 4px; line-height: 1.7; }
.banner-meta { margin: 4px 0; font-size: 13px; color: #344e40; }
.code-chip { font-family: monospace; font-size: 12px; background: #173c32; color: #e7f3ec; padding: 2px 8px; border-radius: 999px; }
.replay-chip { font-size: 12px; background: #fff3cd; color: #8a6d1d; padding: 2px 8px; border-radius: 999px; }
.banner-close { margin-left: auto; }
.banner-guide { margin-top: 10px; padding: 10px 12px; background: #fff; border: 1px dashed var(--border); border-radius: 8px; font-size: 13px; }
.banner-guide ol { margin: 6px 0 10px; padding-left: 20px; line-height: 1.8; }
.task-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; margin: 14px 0 22px; }
.task-card { background: #fff; border: 1px solid var(--border); border-top: 3px solid #175849; border-radius: 10px; padding: 14px 16px; }
.task-card-head { display: flex; justify-content: space-between; align-items: center; }
.task-ref { font: 700 20px 'IBM Plex Mono', monospace; color: #173c32; }
.zone-chip { font-size: 12px; padding: 2px 10px; border-radius: 999px; background: #e6ede7; color: #344e40; }
.zone-chip.east { background: #e3f0ff; color: #1557b0; }
.zone-chip.west { background: #f3e8ff; color: #6b21a8; }
.task-title { margin: 8px 0 4px; font-size: 14px; font-weight: 600; }
.task-links { margin: 0 0 8px; font-size: 12px; color: var(--muted); font-family: monospace; }
.handler-line { margin: 0; font-size: 13px; line-height: 1.7; }
.auth-tag { display: inline-block; margin-left: 6px; font-size: 11px; background: #e6ede7; border-radius: 4px; padding: 1px 6px; color: #344e40; }
.muted { color: var(--muted); }
.small { font-size: 11px; }
.panel { background: transparent; margin-bottom: 22px; }
.panel h3 { font-size: 17px; margin: 0 0 12px; color: #192e27; }
.panel-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.phone-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; }
.phone-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
.phone-card header { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; margin-bottom: 6px; }
.phone-id { font-family: monospace; font-size: 11px; color: var(--muted); }
.phone-card p { font-size: 13px; line-height: 1.7; color: #3f574c; margin: 6px 0 10px; }
.field-line { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 12px; color: var(--muted); }
.field-line span { width: 72px; flex-shrink: 0; }
.field-line input, .field-line select { flex: 1; min-width: 0; border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit; }
.btn-row { display: flex; gap: 8px; margin-top: 8px; }
.btn-row.wrap { flex-wrap: wrap; }
.btn.mini { min-height: 32px; padding: 4px 10px; font-size: 12px; }
.btn.danger { border-color: #d98c8c; color: #b42318; background: #fff7f6; }
.btn.ghost.mini { background: transparent; }
.advanced { margin-top: 12px; background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; }
.advanced summary { cursor: pointer; font-size: 13px; font-weight: 600; color: #344e40; }
.scope-checks { margin-top: 12px; background: #fff; border: 1px dashed #b9c7bf; border-radius: 10px; padding: 12px 14px; }
.scope-checks p { margin: 0 0 8px; font-size: 13px; }
.receipt-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }
.receipt-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.receipt-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
.receipt-no { font-size: 13px; color: #175849; word-break: break-all; }
.status-badge { font-size: 12px; padding: 2px 10px; border-radius: 999px; white-space: nowrap; }
.st-issued { background: #eef2f7; color: #475569; }
.st-signed { background: #e3f0ff; color: #1557b0; }
.st-dispatched { background: #e3f6e8; color: #1d6b34; }
.st-revoked { background: #fdeaea; color: #b42318; }
.st-expired { background: #f1f1f1; color: #666; }
.receipt-meta { display: grid; grid-template-columns: 84px 1fr; gap: 4px 10px; margin: 0; font-size: 12.5px; }
.receipt-meta dt { color: var(--muted); }
.receipt-meta dd { margin: 0; }
.chip-row { display: flex; gap: 4px; flex-wrap: wrap; }
.risk-chip { background: #fff1e6; color: #9a4b12; border: 1px solid #f0c9a8; border-radius: 4px; padding: 0 6px; font-family: monospace; font-size: 12px; }
.scope-note { font-size: 12px; color: #50665e; background: #f6f8f5; border-radius: 6px; padding: 8px; line-height: 1.6; margin: 8px 0; }
.revoke-box { display: flex; gap: 8px; margin-top: 8px; }
.revoke-box input { flex: 1; min-width: 0; border: 1px solid #d98c8c; border-radius: 6px; padding: 6px 9px; font: inherit; font-size: 12px; }
.detail-timeline { margin-top: 10px; border-top: 1px solid var(--border); padding-top: 8px; max-height: 260px; overflow-y: auto; }
.event-mini-list { list-style: none; margin: 0; padding: 0; }
.event-mini-list li { display: grid; grid-template-columns: 130px 130px 1fr; gap: 8px; font-size: 12px; padding: 4px 0; border-bottom: 1px dashed #eef1ee; align-items: baseline; }
.event-mini-list li.bad .ev-type, .event-mini-list li.bad .ev-msg { color: #b42318; }
.ev-at { font-family: monospace; color: var(--muted); }
.ev-type { font-family: monospace; font-weight: 600; }
.handback-layout { display: grid; grid-template-columns: 1.2fr 1fr; gap: 16px; }
.handback-guide, .handback-form { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
.handback-guide label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); margin-bottom: 10px; }
.handback-guide select { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit; }
.guide-hint { font-size: 13px; font-weight: 600; line-height: 1.7; }
.handback-guide ol { padding-left: 20px; line-height: 1.85; font-size: 13px; }
.handback-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); margin-bottom: 10px; }
.handback-form input, .handback-form textarea { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px 10px; font: inherit; }
.event-filter { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }
.event-filter select { border: 1px solid #9eafa4; border-radius: 6px; padding: 6px 9px; font: inherit; }
.ok-text { color: #1d6b34; font-weight: 600; }
.bad-text { color: #b42318; font-weight: 600; }
.event-message { min-width: 260px; font-size: 12.5px; line-height: 1.6; }
.nowrap { white-space: nowrap; }
.scope-picker { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin: 6px 0 12px; }
.scope-picker legend { font-size: 12px; color: var(--muted); padding: 0 6px; }
.check-line { display: flex; gap: 8px; align-items: center; font-size: 13px; padding: 3px 0; }
.two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
@media (max-width: 900px) { .handback-layout { grid-template-columns: 1fr; } }
</style>
