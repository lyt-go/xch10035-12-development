/** 夜班代办授权接口封装：回执、核验、接办仲裁、交回、措施补交与审计回查。 */
import { request } from './client'

export type Staff = {
  staff_id: string
  name: string
  role: string
  zone_code: string
  authority: 'DIRECT' | 'DELEGATE' | 'DISPATCH' | 'UNKNOWN'
  device_id?: string
  note?: string
}

export type Handler = {
  id?: number
  task_ref: string
  status: string
  handler_id: string
  handler_name: string
  device_id?: string
  auth_mode: string
  auth_label?: string
  receipt_no?: string | null
  request_key?: string
  accepted_at: string
  closed_at?: string | null
  handback?: HandbackInfo | null
}

export type HandbackInfo = {
  at: string
  from_handler_id: string
  from_handler_name: string
  to_actor_id: string
  to_actor_name: string
  note?: string
  device_id?: string
}

export type DelegationTask = {
  task_ref: string
  zone_code: string
  zone_name: string
  tree_code: string
  risk_entry_id: number
  rescue_entry_id: number
  risk_code: string
  rescue_code: string
  title: string
  current_handler?: Handler | null
  active_acceptance?: Handler | null
  acceptances?: Handler[]
  measures?: MeasureRecord[]
  guide?: HandbackGuide
}

export type HandbackGuide = {
  task_ref: string
  zone_name?: string
  current_handler?: Handler | null
  return_endpoint: string
  policy: string
  steps: string[]
  scene_hint: string
}

export type ReceiptEvent = {
  id: number
  at: string
  receipt_no?: string | null
  task_ref?: string | null
  event_type: string
  actor_id?: string | null
  actor_name?: string | null
  device_id?: string | null
  request_key?: string | null
  ok: boolean
  code?: string | null
  message: string
  detail?: unknown
}

export type Receipt = {
  receipt_no: string
  kind: string
  status: 'ISSUED' | 'SIGNED' | 'DISPATCHED' | 'REVOKED' | 'EXPIRED' | string
  shift_code: string
  shift_label: string
  shift_start: string
  shift_end: string
  zone_code: string
  zone_name: string
  risk_refs: string[]
  risk_records: { task_ref: string; risk_code: string; rescue_code: string; tree_code: string; title: string }[]
  delegate_id: string
  delegate_name: string
  delegate_device?: string
  original_id?: string
  original_name?: string
  reason?: string
  scope_note?: string
  created_at: string
  signed_at?: string | null
  signed_by?: string | null
  dispatched_at?: string | null
  dispatched_by?: string | null
  revoked_at?: string | null
  revoked_by?: string | null
  revoke_reason?: string | null
  events?: ReceiptEvent[]
  acceptances?: Handler[]
}

export type MeasureRecord = {
  id?: number
  task_ref: string
  at: string
  actor_id?: string
  actor_name: string
  device_id?: string
  kind: string
  content: string
  role?: string
  request_key?: string
}

export type DelegationMeta = {
  ok: boolean
  scenario_now: string
  scenario_shift_start: string
  scenario_shift_end: string
  server_now: string
  zones: { code: string; name: string }[]
  staff: Staff[]
  tasks: DelegationTask[]
  handover_guide_steps: string[]
  rules: string[]
}

export type DelegationOutcome<T = Record<string, unknown>> = {
  ok: boolean
  code: string
  message: string
  replayed?: boolean
  acceptance?: Handler
  receipt?: Receipt
  task?: DelegationTask
  guide?: HandbackGuide
  current_handler?: Handler
  measure?: MeasureRecord
  rescue_entry?: Record<string, unknown>
  risk_entry?: Record<string, unknown>
  checks?: Record<string, unknown>
  [key: string]: unknown
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}`)
  return (await response.json()) as T
}

export function getDelegationMeta(): Promise<DelegationMeta> {
  return getJson<DelegationMeta>('/api/delegation/meta')
}

export function listReceipts(): Promise<{ ok: boolean; items: Receipt[]; total: number }> {
  return getJson('/api/delegation/receipts')
}

export function getReceipt(no: string): Promise<{ ok: boolean; receipt: Receipt }> {
  return getJson(`/api/delegation/receipts/${encodeURIComponent(no)}`)
}

export function listEvents(params: { task_ref?: string; receipt_no?: string; limit?: number } = {}): Promise<{
  ok: boolean
  items: ReceiptEvent[]
  total: number
}> {
  const query = new URLSearchParams()
  if (params.task_ref) query.set('task_ref', params.task_ref)
  if (params.receipt_no) query.set('receipt_no', params.receipt_no)
  if (params.limit) query.set('limit', String(params.limit))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  return getJson(`/api/delegation/events${suffix}`)
}

export function getTask(taskRef: string): Promise<{ ok: boolean; task: DelegationTask }> {
  return getJson(`/api/delegation/tasks/${encodeURIComponent(taskRef)}`)
}

export function createReceipt(body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson('/api/delegation/receipts', body)
}

export function receiptAction(no: string, action: 'sign' | 'dispatch' | 'revoke', body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson(`/api/delegation/receipts/${encodeURIComponent(no)}/${action}`, body)
}

export function verifyAuthority(body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson('/api/delegation/verify', body)
}

export function acceptRescue(body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson('/api/delegation/accept', body)
}

export function handbackTask(body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson('/api/delegation/handback', body)
}

export function submitMeasure(taskRef: string, body: Record<string, unknown>): Promise<DelegationOutcome> {
  return postJson(`/api/delegation/tasks/${encodeURIComponent(taskRef)}/measures`, body)
}
