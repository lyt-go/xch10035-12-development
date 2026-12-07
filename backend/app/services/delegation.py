"""夜班代办授权领域服务。

业务规则（对应高风险记录夜班代办场景）：

1. 代办权限由「临时代班回执」承载，严格限定 *班次*（起止时间）、*场区*（东区/西区）
   和 *明确的风险记录*（如 E3）；持东区 E3 回执不能领取西区 W3，也不能领取
   清单外的 E4。
2. 应急救护「开始救护」时用回执核验现场经办人；受理成功后把实际接办人写回
   应急救护记录与风险评估记录，供风险评估交班。
3. 撤回与接办并发时，由 SQLite 立即写事务 + 任务级部分唯一索引仲裁：
   同一任务任一时刻只有一个 ``ACCEPTED`` 有效经办人；后到的合法请求得到冲突结果，
   并可查询交回责任指引。
4. 每个受理请求带 ``request_key``：断线后用同一键重试，原样返回首次实际接办结果，
   不会因回执已撤回/班次已过期而第二次授权。
5. 撤回只终止回执的 *未来* 授权（不能再用旧权限开任何单），不抹除已经原子受理的
   现场结果；在现场经办人通过 ``handback`` 交回责任后，原班可凭东区直接办理权接办。

所有状态保存在与业务模块同一个 SQLite 库的 ``dl_*`` 表中，受理事务会在同一连接内
更新 ``modules`` 表里的 emergency_rescue / risk_assess JSON 行，保证跨表原子。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from app.store import store

SCHEMA_VERSION = "night-delegation-v1"

# 场景基准时间：2026-12-07 东区夜班 21:00 接班（环境日期同为 2026-12-07）。
SCENARIO_SHIFT_START = datetime(2026, 12, 7, 21, 0, 0)
SCENARIO_SHIFT_END = datetime(2026, 12, 8, 8, 0, 0)
SCENARIO_NOW = datetime(2026, 12, 7, 21, 30, 0)
OLD_WEST_SHIFT_START = datetime(2026, 12, 6, 21, 0, 0)
OLD_WEST_SHIFT_END = datetime(2026, 12, 7, 8, 0, 0)

ZONES: dict[str, dict[str, str]] = {
    "EAST": {"code": "EAST", "name": "东区"},
    "WEST": {"code": "WEST", "name": "西区"},
}

# 当班人员与权限：DIRECT 表示原值班员本职办理权；DELEGATE 表示须凭回执；
# DISPATCH 为调度（可派出、可监督交回），不是现场经办人。
STAFF: list[dict[str, str]] = [
    {
        "staff_id": "HE-SHOUDONG", "name": "贺守东", "role": "东区原值班员",
        "zone_code": "EAST", "authority": "DIRECT", "device_id": "PHONE-HE-02",
        "note": "原班回岗，持有东区直接办理权",
    },
    {
        "staff_id": "NING-DAIBAN", "name": "宁代班", "role": "夜班代办员",
        "zone_code": "EAST", "authority": "DELEGATE", "device_id": "PHONE-NING-01",
        "note": "只替东区接收高风险任务，授权以临时代班回执为限",
    },
    {
        "staff_id": "JI-XIZHI", "name": "纪西值", "role": "西区原值班员",
        "zone_code": "WEST", "authority": "DIRECT", "device_id": "PHONE-JI-04",
        "note": "西区夜班原岗",
    },
    {
        "staff_id": "QI-XI", "name": "祁西", "role": "西区夜班代办员",
        "zone_code": "WEST", "authority": "DELEGATE", "device_id": "PHONE-QI-03",
        "note": "持有上一夜班西区 W3 旧回执（已过期）",
    },
    {
        "staff_id": "WU-DIAODU", "name": "吴调度", "role": "值班调度",
        "zone_code": "ALL", "authority": "DISPATCH", "device_id": "PHONE-WU-00",
        "note": "负责代班签收后正式派出与交回监督",
    },
]

# 夜班高风险任务台账：task_ref 即「明确的风险记录」编号，关联两个通用模块记录。
TASKS: list[dict[str, Any]] = [
    {
        "task_ref": "E3", "zone_code": "EAST", "tree_code": "TREE-0003",
        "risk_entry_id": 4, "rescue_entry_id": 3,
        "risk_code": "RISK-0004", "rescue_code": "EMER-0003",
        "title": "东区 E3 侧柏主干倾斜夜间高风险救护",
    },
    {
        "task_ref": "E4", "zone_code": "EAST", "tree_code": "TREE-0004",
        "risk_entry_id": 6, "rescue_entry_id": 5,
        "risk_code": "RISK-0006", "rescue_code": "EMER-0005",
        "title": "东区 E4 白皮松切口夜间冻害风险",
    },
    {
        "task_ref": "W3", "zone_code": "WEST", "tree_code": "TREE-0002",
        "risk_entry_id": 5, "rescue_entry_id": 4,
        "risk_code": "RISK-0005", "rescue_code": "EMER-0004",
        "title": "西区 W3 国槐夜间强降雨救护",
    },
]
TASK_BY_REF = {t["task_ref"]: t for t in TASKS}
STAFF_BY_ID = {s["staff_id"]: s for s in STAFF}

RECEIPT_STATUSES = ["ISSUED", "SIGNED", "DISPATCHED", "REVOKED", "EXPIRED"]
ACTIVE_RECEIPT_STATUSES = {"SIGNED", "DISPATCHED"}

HANDOVER_GUIDE_STEPS = [
    "1. 现场经办人先确认现场安全，保留已采取措施与影像/记录，停止扩大处置范围。",
    "2. 在「夜班代办」控制台打开 E3 的交回指引，或调用 POST /api/delegation/handback，"
    "填写交回对象（东区原值班员贺守东）与现场情况、备注。",
    "3. 系统在同一事务内登记交回时间，把应急救护记录的处置权状态改为「已交回」，"
    "并在风险评估记录写入交班信息，形成可回查事件。",
    "4. 原值班员用另一部手机以东区直接办理权调用 POST /api/delegation/accept（auth_mode=direct）"
    "发起「开始救护」，成为该任务唯一有效经办人。",
    "5. 交回完成后，原临时代班回执即视为撤回/用完，不能再凭旧回执打开 E3 或任何其他单号。",
]


def parse_now(value: str | datetime | None) -> datetime | None:
    """解析请求中的场景时间；空值返回 None（由调用方决定默认时钟）。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("/", "-")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间：{value}")


def iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt else None


def _now(value: str | datetime | None) -> datetime:
    parsed = parse_now(value)
    return parsed or datetime.now()


class NightDelegationService:
    """夜班代办回执、接办仲裁、交回与审计。所有写操作走 SQLite 立即写事务。"""

    def __init__(self) -> None:
        self.path = store.path
        self._init_schema()
        self._seed_scenario()

    # ------------------------------------------------------------------ storage
    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS dl_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dl_receipts (
                    receipt_no TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    zone_code TEXT NOT NULL,
                    delegate_id TEXT,
                    task_refs TEXT NOT NULL DEFAULT '[]',
                    data TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dl_acceptances (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_ref TEXT NOT NULL,
                    status TEXT NOT NULL,
                    request_key TEXT,
                    actor_id TEXT,
                    actor_name TEXT,
                    device_id TEXT,
                    auth_mode TEXT,
                    receipt_no TEXT,
                    data TEXT NOT NULL,
                    accepted_at TEXT NOT NULL,
                    closed_at TEXT
                );
                -- 硬保证：同一任务至多一个有效经办人（并发撤回/接办时的最终仲裁）。
                CREATE UNIQUE INDEX IF NOT EXISTS ux_dl_active_task
                    ON dl_acceptances(task_ref) WHERE status = 'ACCEPTED';
                CREATE INDEX IF NOT EXISTS ix_dl_accept_task
                    ON dl_acceptances(task_ref, id);
                CREATE TABLE IF NOT EXISTS dl_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    receipt_no TEXT,
                    task_ref TEXT,
                    event_type TEXT NOT NULL,
                    actor_id TEXT,
                    actor_name TEXT,
                    device_id TEXT,
                    request_key TEXT,
                    ok INTEGER NOT NULL,
                    code TEXT,
                    message TEXT,
                    detail TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_dl_events_task ON dl_events(task_ref, id);
                CREATE INDEX IF NOT EXISTS ix_dl_events_receipt ON dl_events(receipt_no, id);
                CREATE TABLE IF NOT EXISTS dl_idem (
                    request_key TEXT PRIMARY KEY,
                    response TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dl_measures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_ref TEXT NOT NULL,
                    at TEXT NOT NULL,
                    actor_id TEXT,
                    actor_name TEXT,
                    device_id TEXT,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    request_key TEXT,
                    data TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO dl_meta(key, value) VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )

    def _seed_scenario(self) -> None:
        """首次建库时写入题述场景：东区 E3 回执已签收并正式派出；旧西区 W3 回执已过期。"""
        with self.connect() as conn:
            seeded = conn.execute(
                "SELECT value FROM dl_meta WHERE key='scenario_seeded'"
            ).fetchone()
            if seeded and seeded["value"] == SCHEMA_VERSION:
                return
            count = conn.execute("SELECT COUNT(*) AS c FROM dl_receipts").fetchone()["c"]
            if count == 0:
                e3_receipt = self._build_seed_e3_receipt()
                west_receipt = self._build_seed_west_receipt()
                for receipt in (e3_receipt, west_receipt):
                    self._insert_receipt_row(conn, receipt)
                seed_events: list[dict[str, Any]] = [
                    {
                        "at": "2026-12-07T21:00:00", "receipt_no": e3_receipt["receipt_no"],
                        "task_ref": "E3", "event_type": "RECEIPT_APPLY",
                        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
                        "device_id": "PHONE-NING-01", "ok": 1,
                        "code": "OK",
                        "message": "东区 21:00 夜班代办申请：只替东区接收高风险任务 E3",
                        "detail": {"risk_refs": ["E3"], "zone": "EAST"},
                    },
                    {
                        "at": "2026-12-07T21:00:12", "receipt_no": e3_receipt["receipt_no"],
                        "task_ref": "E3", "event_type": "RECEIPT_SIGN",
                        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
                        "device_id": "PHONE-NING-01", "ok": 1, "code": "OK",
                        "message": "夜班代办员签收临时代班回执",
                        "detail": {"receipt_no": e3_receipt["receipt_no"]},
                    },
                    {
                        "at": "2026-12-07T21:02:00", "receipt_no": e3_receipt["receipt_no"],
                        "task_ref": "E3", "event_type": "RECEIPT_DISPATCH",
                        "actor_id": "WU-DIAODU", "actor_name": "吴调度",
                        "device_id": "PHONE-WU-00", "ok": 1, "code": "OK",
                        "message": "E3 已凭回执正式派出，代班已在现场，第一项措施尚未提交",
                        "detail": {"task_ref": "E3", "rescue_entry_id": 3},
                    },
                    {
                        "at": "2026-12-06T21:00:00", "receipt_no": west_receipt["receipt_no"],
                        "task_ref": "W3", "event_type": "RECEIPT_APPLY",
                        "actor_id": "QI-XI", "actor_name": "祁西",
                        "device_id": "PHONE-QI-03", "ok": 1, "code": "OK",
                        "message": "上一夜班西区 W3 代办申请并签收",
                        "detail": {"risk_refs": ["W3"], "zone": "WEST"},
                    },
                    {
                        "at": "2026-12-07T08:00:00", "receipt_no": west_receipt["receipt_no"],
                        "task_ref": "W3", "event_type": "RECEIPT_EXPIRE",
                        "actor_id": "SYSTEM", "actor_name": "班次系统",
                        "device_id": None, "ok": 1, "code": "SHIFT_EXPIRED",
                        "message": "西区旧夜班 08:00 结束，旧回执自动失效",
                        "detail": {"shift_end": iso(OLD_WEST_SHIFT_END)},
                    },
                ]
                for event in seed_events:
                    self._insert_event(conn, event)
            conn.execute(
                "INSERT OR REPLACE INTO dl_meta(key, value) VALUES('scenario_seeded', ?)",
                (SCHEMA_VERSION,),
            )

    @staticmethod
    def _build_seed_e3_receipt() -> dict[str, Any]:
        return {
            "receipt_no": "DL-EAST-E3-20261207-2100",
            "kind": "NIGHT_DELEGATION_RECEIPT",
            "status": "DISPATCHED",
            "shift_code": "NIGHT-20261207-EAST",
            "shift_label": "2026-12-07 夜班 21:00–次日 08:00",
            "shift_start": iso(SCENARIO_SHIFT_START),
            "shift_end": iso(SCENARIO_SHIFT_END),
            "zone_code": "EAST",
            "zone_name": "东区",
            "risk_refs": ["E3"],
            "risk_records": [
                {
                    "task_ref": "E3", "risk_code": "RISK-0004", "rescue_code": "EMER-0003",
                    "tree_code": "TREE-0003", "title": TASK_BY_REF["E3"]["title"],
                }
            ],
            "delegate_id": "NING-DAIBAN",
            "delegate_name": "宁代班",
            "delegate_device": "PHONE-NING-01",
            "original_id": "HE-SHOUDONG",
            "original_name": "贺守东",
            "applicant_id": "NING-DAIBAN",
            "applicant_name": "宁代班",
            "reason": "东区夜班高风险记录 E3 应急救护；代办员只替东区接收高风险任务",
            "scope_note": "权限仅限本夜班班次、东区场区、明确风险记录 E3；不得用于西区或清单外单号",
            "created_at": "2026-12-07T21:00:00",
            "signed_at": "2026-12-07T21:00:12",
            "signed_by": "宁代班",
            "dispatched_at": "2026-12-07T21:02:00",
            "dispatched_by": "吴调度",
            "revoked_at": None,
            "revoked_by": None,
            "revoke_reason": None,
        }

    @staticmethod
    def _build_seed_west_receipt() -> dict[str, Any]:
        return {
            "receipt_no": "DL-WEST-W3-20261206-2100",
            "kind": "NIGHT_DELEGATION_RECEIPT",
            "status": "EXPIRED",
            "shift_code": "NIGHT-20261206-WEST",
            "shift_label": "2026-12-06 夜班 21:00–2026-12-07 08:00（已结束）",
            "shift_start": iso(OLD_WEST_SHIFT_START),
            "shift_end": iso(OLD_WEST_SHIFT_END),
            "zone_code": "WEST",
            "zone_name": "西区",
            "risk_refs": ["W3"],
            "risk_records": [
                {
                    "task_ref": "W3", "risk_code": "RISK-0005", "rescue_code": "EMER-0004",
                    "tree_code": "TREE-0002", "title": TASK_BY_REF["W3"]["title"],
                }
            ],
            "delegate_id": "QI-XI",
            "delegate_name": "祁西",
            "delegate_device": "PHONE-QI-03",
            "original_id": "JI-XIZHI",
            "original_name": "纪西值",
            "applicant_id": "QI-XI",
            "applicant_name": "祁西",
            "reason": "上一夜班西区 W3 代办",
            "scope_note": "旧夜班回执，班次结束即失效",
            "created_at": "2026-12-06T21:00:00",
            "signed_at": "2026-12-06T21:00:20",
            "signed_by": "祁西",
            "dispatched_at": "2026-12-06T21:05:00",
            "dispatched_by": "吴调度",
            "revoked_at": None,
            "revoked_by": None,
            "revoke_reason": None,
        }

    @staticmethod
    def _insert_receipt_row(conn: sqlite3.Connection, receipt: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO dl_receipts
                (receipt_no, status, zone_code, delegate_id, task_refs, data, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(receipt_no) DO UPDATE SET
                status=excluded.status, zone_code=excluded.zone_code,
                delegate_id=excluded.delegate_id, task_refs=excluded.task_refs,
                data=excluded.data, updated_at=excluded.updated_at
            """,
            (
                receipt["receipt_no"], receipt["status"], receipt["zone_code"],
                receipt.get("delegate_id"), json.dumps(receipt.get("risk_refs", []), ensure_ascii=False),
                json.dumps(receipt, ensure_ascii=False), receipt.get("updated_at") or receipt["created_at"],
            ),
        )

    @staticmethod
    def _insert_event(conn: sqlite3.Connection, event: dict[str, Any]) -> int:
        cur = conn.execute(
            """
            INSERT INTO dl_events
                (at, receipt_no, task_ref, event_type, actor_id, actor_name, device_id,
                 request_key, ok, code, message, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.get("at"), event.get("receipt_no"), event.get("task_ref"),
                event["event_type"], event.get("actor_id"), event.get("actor_name"),
                event.get("device_id"), event.get("request_key"),
                1 if event.get("ok") else 0, event.get("code"), event.get("message"),
                json.dumps(event.get("detail"), ensure_ascii=False) if event.get("detail") is not None else None,
            ),
        )
        return int(cur.lastrowid)

    # ------------------------------------------------------------------ queries
    def meta(self) -> dict[str, Any]:
        tasks = []
        for task in TASKS:
            current = self.active_acceptance(task["task_ref"])
            tasks.append({
                **task,
                "zone_name": ZONES[task["zone_code"]]["name"],
                "current_handler": self._public_acceptance(current) if current else None,
                "guide": self.handback_guide(task["task_ref"]),
            })
        return {
            "ok": True,
            "scenario_now": iso(SCENARIO_NOW),
            "scenario_shift_start": iso(SCENARIO_SHIFT_START),
            "scenario_shift_end": iso(SCENARIO_SHIFT_END),
            "server_now": iso(datetime.now()),
            "zones": list(ZONES.values()),
            "staff": STAFF,
            "tasks": tasks,
            "handover_guide_steps": HANDOVER_GUIDE_STEPS,
            "rules": [
                "回执权限限定班次、场区、明确风险记录（task_ref 清单）",
                "同一任务任一时刻只有一个 ACCEPTED 有效经办人（事务+部分唯一索引仲裁）",
                "相同 request_key 重试返回首次实际接办结果，不产生第二次授权",
                "撤回后旧回执不得再用于任何新受理；已受理结果交回前保持有效",
                "跨区或清单外风险记录一律拒绝；过期班次回执拒绝",
            ],
        }

    def list_receipts(self, zone_code: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT data FROM dl_receipts WHERE 1=1"
        params: list[Any] = []
        if zone_code:
            sql += " AND zone_code=?"
            params.append(zone_code.upper())
        if status:
            sql += " AND status=?"
            params.append(status.upper())
        sql += " ORDER BY rowid"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def get_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data FROM dl_receipts WHERE receipt_no=?", (receipt_no,)).fetchone()
            events = conn.execute(
                "SELECT * FROM dl_events WHERE receipt_no=? ORDER BY id", (receipt_no,)
            ).fetchall()
        if not row:
            return None
        receipt = json.loads(row["data"])
        receipt["events"] = [self._public_event(e) for e in events]
        receipt["acceptances"] = self.acceptances_for_receipt(receipt_no)
        return receipt

    def list_events(
        self, task_ref: str | None = None, receipt_no: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM dl_events WHERE 1=1"
        params: list[Any] = []
        if task_ref:
            sql += " AND task_ref=?"
            params.append(task_ref)
        if receipt_no:
            sql += " AND receipt_no=?"
            params.append(receipt_no)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(min(max(limit, 1), 1000))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._public_event(r) for r in rows]

    def active_acceptance(self, task_ref: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT data FROM dl_acceptances WHERE task_ref=? AND status='ACCEPTED' ORDER BY id DESC LIMIT 1",
                (task_ref,),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def acceptances_for_receipt(self, receipt_no: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT data FROM dl_acceptances WHERE receipt_no=? ORDER BY id", (receipt_no,)
            ).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def task_detail(self, task_ref: str) -> dict[str, Any] | None:
        task = TASK_BY_REF.get(task_ref)
        if task is None:
            return None
        with self.connect() as conn:
            acc_rows = conn.execute(
                "SELECT data FROM dl_acceptances WHERE task_ref=? ORDER BY id", (task_ref,)
            ).fetchall()
            measure_rows = conn.execute(
                "SELECT data FROM dl_measures WHERE task_ref=? ORDER BY id", (task_ref,)
            ).fetchall()
        return {
            **task,
            "zone_name": ZONES[task["zone_code"]]["name"],
            "active_acceptance": self._public_acceptance(
                json.loads(acc_rows[-1]["data"]) if acc_rows and json.loads(acc_rows[-1]["data"]).get("status") == "ACCEPTED" else None
            ),
            "acceptances": [self._public_acceptance(json.loads(r["data"])) for r in acc_rows],
            "measures": [json.loads(r["data"]) for r in measure_rows],
            "guide": self.handback_guide(task_ref),
        }

    def handback_guide(self, task_ref: str) -> dict[str, Any]:
        current = self.active_acceptance(task_ref)
        task = TASK_BY_REF.get(task_ref)
        return {
            "task_ref": task_ref,
            "zone_name": ZONES[task["zone_code"]]["name"] if task else None,
            "current_handler": self._public_acceptance(current) if current else None,
            "return_endpoint": "POST /api/delegation/handback",
            "policy": "同一任务任一时刻只有一个有效经办人；交回登记后原班可凭东区直接办理权重新受理。",
            "steps": HANDOVER_GUIDE_STEPS,
            "scene_hint": (
                f"当前现场有效经办人：{current['actor_name']}（{current.get('auth_label')}）。"
                if current else "当前任务没有有效经办人，原值班员可直接发起开始救护受理。"
            ),
        }

    @staticmethod
    def _public_event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "at": row["at"], "receipt_no": row["receipt_no"],
            "task_ref": row["task_ref"], "event_type": row["event_type"],
            "actor_id": row["actor_id"], "actor_name": row["actor_name"],
            "device_id": row["device_id"], "request_key": row["request_key"],
            "ok": bool(row["ok"]), "code": row["code"], "message": row["message"],
            "detail": json.loads(row["detail"]) if row["detail"] else None,
        }

    @staticmethod
    def _public_acceptance(acc: dict[str, Any] | None) -> dict[str, Any] | None:
        if not acc:
            return None
        return {
            "id": acc.get("id"), "task_ref": acc["task_ref"], "status": acc["status"],
            "handler_id": acc["actor_id"], "handler_name": acc["actor_name"],
            "device_id": acc.get("device_id"), "auth_mode": acc["auth_mode"],
            "auth_label": acc.get("auth_label"), "receipt_no": acc.get("receipt_no"),
            "request_key": acc.get("request_key"), "accepted_at": acc["accepted_at"],
            "closed_at": acc.get("closed_at"), "handback": acc.get("handback"),
        }

    def task_exists(self, task_ref: str) -> bool:
        return task_ref in TASK_BY_REF

    # ------------------------------------------------------------------ receipts
    def create_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        now_dt = _now(payload.get("now"))
        zone_code = str(payload.get("zone_code") or "").strip().upper()
        if zone_code not in ZONES:
            return self._fail("ZONE_UNKNOWN", f"未知场区：{zone_code}（仅支持 EAST 东区 / WEST 西区）")
        delegate_name = str(payload.get("delegate_name") or "").strip()
        if not delegate_name:
            return self._fail("MISSING_DELEGATE", "缺少代办员姓名")
        risk_refs = [str(r).strip() for r in payload.get("risk_refs") or [] if str(r).strip()]
        invalid = [r for r in risk_refs if r not in TASK_BY_REF or TASK_BY_REF[r]["zone_code"] != zone_code]
        if not risk_refs:
            return self._fail("MISSING_RISK_SCOPE", "代办权限必须限定至少一个明确的高风险记录（task_ref）")
        if invalid:
            return self._fail("RISK_SCOPE_INVALID", f"风险记录 {invalid} 不属于{ZONES[zone_code]['name']} 或不存在")

        if payload.get("shift_start"):
            start_dt = parse_now(payload.get("shift_start"))
        else:
            start_dt = SCENARIO_SHIFT_START
        if payload.get("shift_end"):
            end_dt = parse_now(payload.get("shift_end"))
        else:
            end_dt = start_dt + timedelta(hours=11)
        if end_dt <= start_dt:
            return self._fail("BAD_SHIFT_WINDOW", "班次结束时间必须晚于开始时间")

        delegate_id = payload.get("delegate_id") or next(
            (s["staff_id"] for s in STAFF if s["name"] == delegate_name and s["zone_code"] == zone_code),
            f"DELEGATE-{secrets.token_hex(2).upper()}",
        )
        receipt_no = payload.get("receipt_no") or (
            f"DL-{zone_code}-{now_dt.strftime('%Y%m%d%H%M')}-{secrets.token_hex(2).upper()}"
        )
        if self.get_receipt(receipt_no) is not None:
            return self._fail("RECEIPT_EXISTS", f"回执号 {receipt_no} 已存在，可回查该回执而不是重复签发")

        receipt = {
            "receipt_no": receipt_no,
            "kind": "NIGHT_DELEGATION_RECEIPT",
            "status": "ISSUED",
            "shift_code": payload.get("shift_code") or f"NIGHT-{start_dt.strftime('%Y%m%d')}-{zone_code}",
            "shift_label": payload.get("shift_label")
            or f"{start_dt.strftime('%Y-%m-%d %H:%M')}–{end_dt.strftime('%H:%M')} 夜班",
            "shift_start": iso(start_dt), "shift_end": iso(end_dt),
            "zone_code": zone_code, "zone_name": ZONES[zone_code]["name"],
            "risk_refs": risk_refs,
            "risk_records": [
                {
                    "task_ref": ref, "risk_code": TASK_BY_REF[ref]["risk_code"],
                    "rescue_code": TASK_BY_REF[ref]["rescue_code"],
                    "tree_code": TASK_BY_REF[ref]["tree_code"],
                    "title": TASK_BY_REF[ref]["title"],
                }
                for ref in risk_refs
            ],
            "delegate_id": delegate_id, "delegate_name": delegate_name,
            "delegate_device": payload.get("device_id"),
            "original_id": payload.get("original_id"),
            "original_name": payload.get("original_name"),
            "applicant_id": payload.get("actor_id") or delegate_id,
            "applicant_name": payload.get("actor_name") or delegate_name,
            "reason": payload.get("reason") or "夜班高风险任务代办申请",
            "scope_note": f"权限仅限本班次、{ZONES[zone_code]['name']}场区、明确风险记录 {'、'.join(risk_refs)}",
            "created_at": iso(now_dt), "signed_at": None, "signed_by": None,
            "dispatched_at": None, "dispatched_by": None,
            "revoked_at": None, "revoked_by": None, "revoke_reason": None,
        }
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._insert_receipt_row(conn, receipt)
                self._insert_event(conn, {
                    "at": iso(now_dt), "receipt_no": receipt_no, "task_ref": risk_refs[0],
                    "event_type": "RECEIPT_APPLY",
                    "actor_id": receipt["applicant_id"], "actor_name": receipt["applicant_name"],
                    "device_id": payload.get("device_id"), "request_key": payload.get("request_key"),
                    "ok": 1, "code": "OK",
                    "message": f"{ZONES[zone_code]['name']} {start_dt.strftime('%H:%M')} 代班申请：承接 {('、'.join(risk_refs))} 高风险任务",
                    "detail": {"risk_refs": risk_refs, "shift": [iso(start_dt), iso(end_dt)]},
                })
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {"ok": True, "code": "OK", "message": f"临时代班回执已签发：{receipt_no}（待代办员签收）", "receipt": receipt}

    def transition_receipt(
        self, receipt_no: str, action: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        now_dt = _now(payload.get("now"))
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT data FROM dl_receipts WHERE receipt_no=?", (receipt_no,)).fetchone()
                if row is None:
                    conn.rollback()
                    return self._fail("RECEIPT_NOT_FOUND", f"回执 {receipt_no} 不存在")
                receipt = json.loads(row["data"])
                actor_id = payload.get("actor_id") or receipt.get("delegate_id")
                actor_name = payload.get("actor_name") or receipt.get("delegate_name")
                event_type, new_status, message = "", receipt["status"], ""

                if action == "sign":
                    if receipt["status"] not in ("ISSUED",):
                        conn.rollback()
                        return self._fail("RECEIPT_BAD_STATE", f"回执当前状态为 {receipt['status']}，不能重复签收")
                    receipt["status"] = "SIGNED"
                    receipt["signed_at"] = iso(now_dt)
                    receipt["signed_by"] = actor_name
                    event_type, new_status = "RECEIPT_SIGN", "SIGNED"
                    message = f"代办员 {actor_name} 已签收回执 {receipt_no}"
                elif action == "dispatch":
                    if receipt["status"] != "SIGNED":
                        conn.rollback()
                        return self._fail("RECEIPT_BAD_STATE", f"回执当前状态为 {receipt['status']}，须先签收再正式派出")
                    receipt["status"] = "DISPATCHED"
                    receipt["dispatched_at"] = iso(now_dt)
                    receipt["dispatched_by"] = actor_name or "值班调度"
                    event_type, new_status = "RECEIPT_DISPATCH", "DISPATCHED"
                    message = f"回执 {receipt_no} 已正式派出，任务 {('、'.join(receipt['risk_refs']))} 进入待救护核验"
                elif action == "revoke":
                    if receipt["status"] in ("REVOKED", "EXPIRED"):
                        conn.rollback()
                        return self._fail("RECEIPT_BAD_STATE", f"回执当前状态为 {receipt['status']}，无需撤回")
                    reason = str(payload.get("reason") or payload.get("note") or "原值班员回岗，撤回夜班代办").strip()
                    receipt["status"] = "REVOKED"
                    receipt["revoked_at"] = iso(now_dt)
                    receipt["revoked_by"] = actor_name
                    receipt["revoke_reason"] = reason
                    event_type, new_status = "RECEIPT_REVOKE", "REVOKED"
                    message = f"原班回岗撤回回执 {receipt_no}：{reason}；旧权限立即失效，不得再开新单"
                else:
                    conn.rollback()
                    return self._fail("UNKNOWN_RECEIPT_ACTION", f"不支持的回执动作：{action}")

                # 若该回执已有受理结果，标记撤回时间，但不改动唯一经办人事实。
                active = conn.execute(
                    "SELECT id, task_ref FROM dl_acceptances WHERE receipt_no=? AND status='ACCEPTED'",
                    (receipt_no,),
                ).fetchall()
                for acc_row in active:
                    acc = json.loads(conn.execute(
                        "SELECT data FROM dl_acceptances WHERE id=?", (acc_row["id"],)
                    ).fetchone()["data"])
                    acc["receipt_revoked_at"] = iso(now_dt)
                    acc["receipt_revoke_reason"] = receipt["revoke_reason"]
                    conn.execute("UPDATE dl_acceptances SET data=? WHERE id=?",
                                 (json.dumps(acc, ensure_ascii=False), acc_row["id"]))

                self._insert_receipt_row(conn, receipt)
                self._insert_event(conn, {
                    "at": iso(now_dt), "receipt_no": receipt_no,
                    "task_ref": receipt["risk_refs"][0] if receipt.get("risk_refs") else None,
                    "event_type": event_type, "actor_id": actor_id, "actor_name": actor_name,
                    "device_id": payload.get("device_id"), "request_key": payload.get("request_key"),
                    "ok": 1, "code": "OK", "message": message,
                    "detail": {"status": new_status, "reason": receipt.get("revoke_reason"),
                               "active_acceptances_kept": [r["task_ref"] for r in active]},
                })
                conn.commit()
                return {"ok": True, "code": "OK", "message": message, "receipt": receipt}
            except Exception:
                conn.rollback()
                raise

    # ------------------------------------------------------------------ verify
    def verify(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_ref = str(payload.get("task_ref") or "").strip()
        task = TASK_BY_REF.get(task_ref)
        if task is None:
            return self._fail("TASK_UNKNOWN", f"未知风险任务：{task_ref}")
        now_dt = _now(payload.get("now"))
        receipt = None
        if payload.get("receipt_no"):
            receipt = self.get_receipt(str(payload["receipt_no"]))
            if receipt is None:
                return self._fail("RECEIPT_NOT_FOUND", f"回执 {payload['receipt_no']} 不存在")
        actor = self._resolve_actor(payload)
        code, message, checks = self._evaluate(task, receipt, actor, payload, now_dt)
        return {
            "ok": code == "OK", "code": code, "message": message,
            "task": {**task, "zone_name": ZONES[task["zone_code"]]["name"]},
            "receipt": receipt, "actor": actor, "checks": checks,
            "verified_at": iso(now_dt),
        }

    def _resolve_actor(self, payload: dict[str, Any]) -> dict[str, str] | None:
        actor_id = payload.get("actor_id")
        if actor_id and actor_id in STAFF_BY_ID:
            return STAFF_BY_ID[actor_id]
        name = str(payload.get("actor_name") or "").strip()
        if name:
            return next((s for s in STAFF if s["name"] == name), {"staff_id": actor_id or "UNKNOWN", "name": name, "role": "外部经办人", "zone_code": "", "authority": "UNKNOWN", "device_id": payload.get("device_id") or ""})
        return None

    def _evaluate(
        self,
        task: dict[str, Any],
        receipt: dict[str, Any] | None,
        actor: dict[str, str] | None,
        payload: dict[str, Any],
        now_dt: datetime,
    ) -> tuple[str, str, dict[str, Any]]:
        """返回 (code, message, checks)。纯判定，不写库。"""
        checks: dict[str, Any] = {
            "shift": None, "zone": None, "risk_scope": None,
            "receipt_status": None, "actor": None,
        }
        mode = (payload.get("auth_mode") or ("receipt" if receipt else "direct")).strip()
        checks["mode"] = mode

        if mode == "receipt":
            if receipt is None:
                return "RECEIPT_REQUIRED", "开始救护核验需要临时代班回执号", checks
            checks["receipt_status"] = receipt.get("status")
            if receipt.get("status") == "REVOKED":
                return "RECEIPT_REVOKED", (
                    f"回执 {receipt['receipt_no']} 已因原班回岗撤回，不能再用于 {task['task_ref']} 的开始救护"
                ), checks
            if receipt.get("status") == "EXPIRED":
                return "RECEIPT_EXPIRED", f"回执 {receipt['receipt_no']} 所属班次已结束并失效", checks
            if receipt.get("status") not in ACTIVE_RECEIPT_STATUSES:
                return "RECEIPT_NOT_SIGNED", f"回执当前状态为 {receipt.get('status')}，尚未签收派出，不能核验受理", checks

            start = parse_now(receipt.get("shift_start"))
            end = parse_now(receipt.get("shift_end"))
            checks["shift"] = {"start": iso(start), "end": iso(end), "now": iso(now_dt)}
            if start and now_dt < start:
                return "SHIFT_NOT_STARTED", f"当前时间 {iso(now_dt)} 早于回执班次开始 {iso(start)}", checks
            if end and now_dt > end:
                return "RECEIPT_EXPIRED", f"当前时间 {iso(now_dt)} 已超过回执班次结束 {iso(end)}，过期班次不能凭回执授权", checks

            checks["zone"] = {"receipt_zone": receipt.get("zone_code"), "task_zone": task["zone_code"]}
            if receipt.get("zone_code") != task["zone_code"]:
                return "ZONE_MISMATCH", (
                    f"场区权限冲突：回执仅限{receipt.get('zone_name')}（{receipt.get('zone_code')}），"
                    f"任务 {task['task_ref']} 属于{ZONES[task['zone_code']]['name']}（{task['zone_code']}）；"
                    "持东区回执不能替西区领取救护任务"
                ), checks

            refs = receipt.get("risk_refs") or []
            checks["risk_scope"] = {"granted_refs": refs, "task_ref": task["task_ref"]}
            if task["task_ref"] not in refs:
                return "RISK_SCOPE_MISMATCH", (
                    f"风险记录越权：回执仅明确授权 {('、'.join(refs))}，不含 {task['task_ref']}；"
                    "代办权限限定到明确的风险记录，不能凭回执开其他单"
                ), checks

            if actor is not None and receipt.get("delegate_id") and actor.get("staff_id") != receipt.get("delegate_id"):
                checks["actor"] = {"actor": actor.get("name"), "delegate": receipt.get("delegate_name")}
                return "ACTOR_MISMATCH", (
                    f"回执持有人为 {receipt.get('delegate_name')}（{receipt.get('delegate_id')}），"
                    f"当前现场经办人 {actor.get('name')} 与回执不符，不能代用"
                ), checks
            checks["actor"] = {"actor": actor and actor.get("name"), "delegate": receipt.get("delegate_name")}
            return "OK", (
                f"回执核验通过：{receipt['receipt_no']}（{receipt['shift_label']}）"
                f"授权 {receipt.get('zone_name')} {('、'.join(refs))}，现场经办人 {actor and actor.get('name') or receipt.get('delegate_name')}"
            ), checks

        # direct：原值班员本职东区/西区办理权
        if actor is None:
            return "DIRECT_AUTHORITY_DENIED", "原班直接办理需要可识别的当班经办人员工号/姓名", checks
        checks["actor"] = {"staff_id": actor.get("staff_id"), "name": actor.get("name"), "authority": actor.get("authority")}
        if actor.get("authority") != "DIRECT":
            return "DIRECT_AUTHORITY_DENIED", (
                f"{actor.get('name')} 的权限类型为 {actor.get('authority')}，"
                "无该场区原班直接办理权；代办人员必须出示有效临时代班回执"
            ), checks
        if actor.get("zone_code") != task["zone_code"]:
            return "DIRECT_AUTHORITY_DENIED", (
                f"{actor.get('name')} 的当班场区为 {ZONES.get(actor.get('zone_code'), {}).get('name', actor.get('zone_code'))}，"
                f"无权直接办理{ZONES[task['zone_code']]['name']}任务 {task['task_ref']}"
            ), checks
        return "OK", f"原班直接权限核验通过：{actor['name']} 为{ZONES[task['zone_code']]['name']}当班原值班员", checks

    # ------------------------------------------------------------------ accept
    def accept_rescue(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_ref = str(payload.get("task_ref") or "").strip()
        task = TASK_BY_REF.get(task_ref)
        if task is None:
            return self._fail("TASK_UNKNOWN", f"未知风险任务：{task_ref}")
        now_dt = _now(payload.get("now"))
        request_key = str(payload.get("request_key") or "").strip() or f"AUTO-{secrets.token_hex(8)}"
        actor = self._resolve_actor(payload)

        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # 1) 幂等重放：断线恢复后同一请求键返回首次实际接办结果，绝不二次授权。
            idem_row = conn.execute(
                "SELECT response FROM dl_idem WHERE request_key=?", (request_key,)
            ).fetchone()
            if idem_row is not None:
                conn.commit()
                replayed = json.loads(idem_row["response"])
                replayed["replayed"] = True
                replayed["replayed_at"] = iso(datetime.now())
                self._safe_log_replay(request_key)
                return replayed

            # 2) 载入回执（若有）并做权限判定。
            receipt = None
            receipt_no = payload.get("receipt_no")
            if receipt_no:
                rrow = conn.execute("SELECT data FROM dl_receipts WHERE receipt_no=?", (receipt_no,)).fetchone()
                if rrow is None:
                    outcome = self._fail("RECEIPT_NOT_FOUND", f"回执 {receipt_no} 不存在")
                    self._record_terminal(conn, now_dt, task_ref, payload, actor, receipt_no, outcome)
                    conn.commit()
                    return outcome
                receipt = json.loads(rrow["data"])

            code, message, checks = self._evaluate(task, receipt, actor, payload, now_dt)
            if code != "OK":
                outcome = self._fail(code, message, checks=checks)
                outcome["task"] = self._task_public(task)
                self._record_terminal(conn, now_dt, task_ref, payload, actor, receipt_no, outcome)
                conn.commit()
                return outcome

            # 3) 冲突仲裁：任务已有有效经办人 → 拒绝第二份合法受理，并给出交回指引。
            existing = conn.execute(
                "SELECT data FROM dl_acceptances WHERE task_ref=? AND status='ACCEPTED' ORDER BY id DESC LIMIT 1",
                (task_ref,),
            ).fetchone()
            if existing is not None:
                current = json.loads(existing["data"])
                guide = self.handback_guide(task_ref)
                outcome = self._fail(
                    "TASK_ALREADY_ACCEPTED",
                    f"任务 {task_ref} 已有唯一有效经办人 {current['actor_name']}"
                    f"（{current.get('auth_label')}，受理于 {current['accepted_at']}）；"
                    "同一任务只能有一份正式处置权。若现场需换班，请按交回指引交回责任后再受理。",
                    current_handler=self._public_acceptance(current),
                    guide=guide,
                )
                outcome["task"] = self._task_public(task)
                self._insert_event(conn, {
                    "at": iso(now_dt), "receipt_no": receipt_no, "task_ref": task_ref,
                    "event_type": "ACCEPT_CONFLICT",
                    "actor_id": actor and actor.get("staff_id"), "actor_name": actor and actor.get("name"),
                    "device_id": payload.get("device_id") or (actor and actor.get("device_id")),
                    "request_key": request_key, "ok": 0, "code": "TASK_ALREADY_ACCEPTED",
                    "message": outcome["message"],
                    "detail": {"current_handler": current["actor_name"], "current_key": current.get("request_key")},
                })
                self._store_idem(conn, request_key, outcome, now_dt)
                conn.commit()
                return outcome

            # 4) 仲裁通过：建立唯一受理记录。
            auth_mode = checks["mode"]
            auth_label = (
                f"临时代班回执 {receipt['receipt_no']}" if auth_mode == "receipt"
                else f"原班{ZONES[task['zone_code']]['name']}直接办理权"
            )
            acc = {
                "task_ref": task_ref,
                "status": "ACCEPTED",
                "request_key": request_key,
                "actor_id": (actor or {}).get("staff_id") or payload.get("actor_id") or "UNKNOWN",
                "actor_name": (actor or {}).get("name") or payload.get("actor_name") or "未知经办人",
                "device_id": payload.get("device_id") or (actor or {}).get("device_id"),
                "auth_mode": auth_mode,
                "auth_label": auth_label,
                "receipt_no": receipt.get("receipt_no") if receipt else None,
                "accepted_at": iso(now_dt),
                "closed_at": None,
                "note": payload.get("note"),
                "handback": None,
            }
            cur = conn.execute(
                """
                INSERT INTO dl_acceptances
                    (task_ref, status, request_key, actor_id, actor_name, device_id,
                     auth_mode, receipt_no, data, accepted_at, closed_at)
                VALUES (?, 'ACCEPTED', ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    task_ref, request_key, acc["actor_id"], acc["actor_name"], acc["device_id"],
                    auth_mode, acc["receipt_no"], json.dumps(acc, ensure_ascii=False), acc["accepted_at"],
                ),
            )
            acc["id"] = int(cur.lastrowid)
            # 把自增 id 回写进 JSON 快照，保证后续从库中读出的记录也带稳定 id。
            conn.execute(
                "UPDATE dl_acceptances SET data=? WHERE id=?",
                (json.dumps(acc, ensure_ascii=False), acc["id"]),
            )

            # 5) 同一事务内回写应急救护记录（风险处置记录）与风险评估记录。
            rescue_entry = self._update_rescue_on_accept(conn, task, acc, receipt, now_dt)
            risk_entry = self._update_risk_on_accept(conn, task, acc, receipt, now_dt)

            self._insert_event(conn, {
                "at": iso(now_dt), "receipt_no": acc["receipt_no"], "task_ref": task_ref,
                "event_type": "RESCUE_ACCEPT",
                "actor_id": acc["actor_id"], "actor_name": acc["actor_name"],
                "device_id": acc["device_id"], "request_key": request_key, "ok": 1, "code": "OK",
                "message": f"开始救护核验通过并受理：{acc['actor_name']} 成为 {task_ref} 唯一有效经办人（{auth_label}）",
                "detail": {
                    "acceptance_id": acc["id"], "rescue_entry_id": task["rescue_entry_id"],
                    "risk_entry_id": task["risk_entry_id"],
                },
            })
            outcome = {
                "ok": True, "code": "OK",
                "message": f"开始救护已受理：{task_ref} 实际接办人为 {acc['actor_name']}（{auth_label}），"
                           "已关联应急救护与风险评估记录，可用于风险评估交班。",
                "replayed": False,
                "acceptance": self._public_acceptance(acc),
                "receipt": receipt,
                "task": self._task_public(task),
                "rescue_entry": rescue_entry,
                "risk_entry": risk_entry,
                "guide": self.handback_guide(task_ref),
            }
            self._store_idem(conn, request_key, outcome, now_dt)
            conn.commit()
            return outcome
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            # 部分唯一索引兜底：并发下另一事务已抢先受理。
            current = self.active_acceptance(task_ref)
            if current is not None:
                return self._fail(
                    "TASK_ALREADY_ACCEPTED",
                    f"并发仲裁：任务 {task_ref} 的唯一有效经办人为 {current['actor_name']}",
                    current_handler=self._public_acceptance(current),
                    guide=self.handback_guide(task_ref),
                    integrity=str(exc),
                )
            return self._fail("CONCURRENT_CONFLICT", f"并发写入冲突，请重试：{exc}")
        finally:
            conn.close()

    def start_rescue_from_action(self, entry_id: int, context: dict[str, Any]) -> dict[str, Any]:
        """通用动作接口 POST /api/emergency_rescue/{id}/actions「开始救护」的适配入口。"""
        from app.store import store

        entry = store.find("emergency_rescue", entry_id)
        if entry is None:
            return self._fail("ENTRY_NOT_FOUND", f"救护记录 {entry_id} 不存在或已归档")
        task_ref = str(entry.get("任务编号") or "").strip()
        if not task_ref or not self.task_exists(task_ref):
            return self._fail("NOT_DELEGATION_TASK", "该救护记录未关联夜班代办任务")
        payload = dict(context)
        payload["task_ref"] = task_ref
        # 通用 ActionPayload 的上下文字段可能平铺在 context 中（resource 已合并）。
        has_identity = bool(payload.get("receipt_no") or payload.get("actor_id") or payload.get("actor_name"))
        if not has_identity:
            task = TASK_BY_REF[task_ref]
            return self._fail(
                "DELEGATION_VERIFICATION_REQUIRED",
                f"{task_ref} 是{ZONES[task['zone_code']]['name']}夜班高风险代办任务，"
                "「开始救护」须先核验代班权限：请调用 /api/delegation/accept 并提供临时代班回执号"
                "（代办员）或当班员工号（原班直接权限）、手机设备号与幂等请求键。",
            )
        return self.accept_rescue(payload)

    # ------------------------------------------------------------------ handback
    def handback(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_ref = str(payload.get("task_ref") or "").strip()
        task = TASK_BY_REF.get(task_ref)
        if task is None:
            return self._fail("TASK_UNKNOWN", f"未知风险任务：{task_ref}")
        now_dt = _now(payload.get("now"))
        request_key = str(payload.get("request_key") or "").strip() or f"HB-{secrets.token_hex(8)}"
        actor = self._resolve_actor(payload)

        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            idem_row = conn.execute("SELECT response FROM dl_idem WHERE request_key=?", (request_key,)).fetchone()
            if idem_row is not None:
                conn.commit()
                replayed = json.loads(idem_row["response"])
                replayed["replayed"] = True
                return replayed

            row = conn.execute(
                "SELECT id, data FROM dl_acceptances WHERE task_ref=? AND status='ACCEPTED' ORDER BY id DESC LIMIT 1",
                (task_ref,),
            ).fetchone()
            if row is None:
                outcome = self._fail("NO_ACTIVE_HANDLER", f"任务 {task_ref} 当前没有有效经办人，无需交回；原班可直接受理")
                self._store_idem(conn, request_key, outcome, now_dt)
                conn.commit()
                return outcome
            acc = json.loads(row["data"])
            actor_id = (actor or {}).get("staff_id") or payload.get("actor_id")
            is_handler = actor_id == acc["actor_id"] or (
                actor and actor.get("name") == acc["actor_name"]
            )
            is_dispatcher = actor and actor.get("authority") == "DISPATCH"
            if not is_handler and not is_dispatcher:
                outcome = self._fail(
                    "HANDBACK_FORBIDDEN",
                    f"只有当前有效经办人 {acc['actor_name']} 或值班调度可以交回 {task_ref} 的责任",
                    current_handler=self._public_acceptance(acc),
                )
                self._insert_event(conn, {
                    "at": iso(now_dt), "task_ref": task_ref, "event_type": "HANDBACK_DENIED",
                    "actor_id": actor_id, "actor_name": actor and actor.get("name"),
                    "device_id": payload.get("device_id"), "request_key": request_key, "ok": 0,
                    "code": "HANDBACK_FORBIDDEN", "message": outcome["message"],
                })
                self._store_idem(conn, request_key, outcome, now_dt)
                conn.commit()
                return outcome

            default_to = "贺守东" if task["zone_code"] == "EAST" else "纪西值"
            default_to_id = "HE-SHOUDONG" if task["zone_code"] == "EAST" else "JI-XIZHI"
            to_name = str(payload.get("to_actor_name") or f"原值班员{default_to}").strip()
            to_id = payload.get("to_actor_id") or default_to_id
            note = str(payload.get("note") or "").strip()
            handback = {
                "at": iso(now_dt), "from_handler_id": acc["actor_id"], "from_handler_name": acc["actor_name"],
                "to_actor_id": to_id, "to_actor_name": to_name, "note": note,
                "device_id": payload.get("device_id") or acc.get("device_id"),
            }
            acc["status"] = "HANDED_BACK"
            acc["closed_at"] = iso(now_dt)
            acc["handback"] = handback
            conn.execute(
                "UPDATE dl_acceptances SET status='HANDED_BACK', closed_at=?, data=? WHERE id=?",
                (iso(now_dt), json.dumps(acc, ensure_ascii=False), row["id"]),
            )
            self._update_rescue_on_handback(conn, task, acc, handback)
            self._update_risk_on_handback(conn, task, acc, handback)
            self._insert_event(conn, {
                "at": iso(now_dt), "receipt_no": acc.get("receipt_no"), "task_ref": task_ref,
                "event_type": "HANDOVER", "actor_id": acc["actor_id"], "actor_name": acc["actor_name"],
                "device_id": handback["device_id"], "request_key": request_key, "ok": 1, "code": "OK",
                "message": f"{acc['actor_name']} 已在现场交回 {task_ref} 责任给 {to_name}：{note or '现场情况已记录'}",
                "detail": handback,
            })
            outcome = {
                "ok": True, "code": "OK",
                "message": f"责任已交回：{acc['actor_name']} → {to_name}。原班现在可以凭{ZONES[task['zone_code']]['name']}直接办理权发起开始救护，成为唯一经办人。",
                "replayed": False,
                "acceptance": self._public_acceptance(acc),
                "handback": handback,
                "guide": self.handback_guide(task_ref),
            }
            self._store_idem(conn, request_key, outcome, now_dt)
            conn.commit()
            return outcome
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------ measures
    def submit_measure(self, task_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        task = TASK_BY_REF.get(task_ref)
        if task is None:
            return self._fail("TASK_UNKNOWN", f"未知风险任务：{task_ref}")
        content = str(payload.get("content") or "").strip()
        if not content:
            return self._fail("MEASURE_CONTENT_REQUIRED", "请填写处置措施/现场准备内容")
        now_dt = _now(payload.get("now"))
        request_key = str(payload.get("request_key") or "").strip() or f"M-{secrets.token_hex(8)}"
        actor = self._resolve_actor(payload)
        kind = str(payload.get("kind") or "处置措施").strip()

        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            idem_row = conn.execute("SELECT response FROM dl_idem WHERE request_key=?", (request_key,)).fetchone()
            if idem_row is not None:
                conn.commit()
                replayed = json.loads(idem_row["response"])
                replayed["replayed"] = True
                return replayed

            active = conn.execute(
                "SELECT data FROM dl_acceptances WHERE task_ref=? AND status='ACCEPTED' ORDER BY id DESC LIMIT 1",
                (task_ref,),
            ).fetchone()
            prior = conn.execute(
                "SELECT data FROM dl_acceptances WHERE task_ref=? ORDER BY id", (task_ref,)
            ).fetchall()
            active_acc = json.loads(active["data"]) if active else None
            prior_accs = [json.loads(r["data"]) for r in prior]
            actor_id = (actor or {}).get("staff_id") or payload.get("actor_id")
            actor_name = (actor or {}).get("name") or payload.get("actor_name") or "未知经办人"

            role = "现场补交"
            if active_acc and actor_id == active_acc["actor_id"]:
                role = "正式经办人"
            elif any(a.get("actor_id") == actor_id for a in prior_accs):
                role = "原现场经办人（补交准备）"
            elif any(
                (a.get("receipt_no") and self.get_receipt(a["receipt_no"]) and
                 self.get_receipt(a["receipt_no"]).get("delegate_id") == actor_id)
                for a in prior_accs
            ):
                role = "受托现场人员（补交准备）"
            else:
                # 没有任何受理记录时，不允许把措施挂到无主任务上。
                outcome = self._fail(
                    "NO_ACTIVE_HANDLER",
                    f"任务 {task_ref} 尚无有效经办人受理，措施不能先于正式处置提交；"
                    "请先由有效权限发起开始救护",
                )
                self._store_idem(conn, request_key, outcome, now_dt)
                conn.commit()
                return outcome

            measure = {
                "id": None, "task_ref": task_ref, "at": iso(now_dt),
                "actor_id": actor_id, "actor_name": actor_name,
                "device_id": payload.get("device_id") or (actor or {}).get("device_id"),
                "kind": kind, "content": content, "role": role, "request_key": request_key,
            }
            cur = conn.execute(
                """
                INSERT INTO dl_measures (task_ref, at, actor_id, actor_name, device_id, kind, content, request_key, data)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (task_ref, measure["at"], actor_id, actor_name, measure["device_id"],
                 kind, content, request_key, json.dumps(measure, ensure_ascii=False)),
            )
            measure["id"] = int(cur.lastrowid)
            conn.execute(
                "UPDATE dl_measures SET data=? WHERE id=?",
                (json.dumps(measure, ensure_ascii=False), measure["id"]),
            )

            self._append_measure_to_module(conn, "emergency_rescue", task["rescue_entry_id"], measure)
            self._append_progress_to_risk(conn, task["risk_entry_id"], measure)
            self._insert_event(conn, {
                "at": iso(now_dt), "task_ref": task_ref, "event_type": "MEASURE_SUBMIT",
                "actor_id": actor_id, "actor_name": actor_name, "device_id": measure["device_id"],
                "request_key": request_key, "ok": 1, "code": "OK",
                "message": f"{actor_name}（{role}）{'提交' if role == '正式经办人' else '补交'}{kind}：{content[:60]}",
                "detail": {"measure_id": measure["id"], "role": role, "kind": kind},
            })
            rescue_entry = self._read_module_entry(conn, "emergency_rescue", task["rescue_entry_id"])
            risk_entry = self._read_module_entry(conn, "risk_assess", task["risk_entry_id"])
            outcome = {
                "ok": True, "code": "OK",
                "message": f"已记录{kind}并关联到 {task_ref} 风险处置记录（提交人：{actor_name}，{role}）",
                "replayed": False, "measure": measure,
                "rescue_entry": rescue_entry, "risk_entry": risk_entry,
            }
            self._store_idem(conn, request_key, outcome, now_dt)
            conn.commit()
            return outcome
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------ module JSON 回写
    @staticmethod
    def _load_module_rows(conn: sqlite3.Connection, module: str) -> list[dict[str, Any]]:
        row = conn.execute("SELECT records FROM modules WHERE name=?", (module,)).fetchone()
        return json.loads(row["records"]) if row else []

    @staticmethod
    def _save_module_rows(conn: sqlite3.Connection, module: str, rows: list[dict[str, Any]]) -> None:
        conn.execute(
            "UPDATE modules SET records=? WHERE name=?",
            (json.dumps(rows, ensure_ascii=False), module),
        )

    @classmethod
    def _read_module_entry(cls, conn: sqlite3.Connection, module: str, entry_id: int) -> dict[str, Any] | None:
        return next((r for r in cls._load_module_rows(conn, module) if r.get("id") == entry_id), None)

    def _update_rescue_on_accept(
        self, conn: sqlite3.Connection, task: dict[str, Any], acc: dict[str, Any],
        receipt: dict[str, Any] | None, now_dt: datetime,
    ) -> dict[str, Any]:
        rows = self._load_module_rows(conn, "emergency_rescue")
        entry = next(r for r in rows if r.get("id") == task["rescue_entry_id"])
        history = entry.get("经办历史") or []
        history.append({
            "handler_id": acc["actor_id"], "handler_name": acc["actor_name"],
            "auth_mode": acc["auth_mode"], "auth_label": acc["auth_label"],
            "receipt_no": acc.get("receipt_no"), "accepted_at": acc["accepted_at"],
            "request_key": acc.get("request_key"), "event": "受理",
        })
        entry.update({
            "status": "救护中",
            "pending": True,
            "救护人": acc["actor_name"],
            "任务编号": task["task_ref"],
            "场区": ZONES[task["zone_code"]]["name"],
            "实际接办人": acc["actor_name"],
            "接办人工号": acc["actor_id"],
            "经办授权方式": acc["auth_label"],
            "代班回执号": acc.get("receipt_no") or "",
            "接办时间": acc["accepted_at"],
            "现场设备": acc.get("device_id") or "",
            "处置权状态": "唯一有效经办人",
            "经办历史": history,
        })
        if not entry.get("救护措施") or entry["救护措施"] == "待第一项正式处置提交":
            entry["救护措施"] = f"[{acc['accepted_at']}] {acc['actor_name']} 开始救护（{acc['auth_label']}）"
        self._save_module_rows(conn, "emergency_rescue", rows)
        return entry

    def _update_risk_on_accept(
        self, conn: sqlite3.Connection, task: dict[str, Any], acc: dict[str, Any],
        receipt: dict[str, Any] | None, now_dt: datetime,
    ) -> dict[str, Any]:
        rows = self._load_module_rows(conn, "risk_assess")
        entry = next(r for r in rows if r.get("id") == task["risk_entry_id"])
        entry.update({
            "任务编号": task["task_ref"],
            "场区": ZONES[task["zone_code"]]["name"],
            "处置接办人": acc["actor_name"],
            "交班经办人": acc["actor_name"],
            "经办授权方式": acc["auth_label"],
            "代班回执号": acc.get("receipt_no") or "",
            "处置接办时间": acc["accepted_at"],
            "交班状态": "救护已受理，待风险评估交班",
            "处置进展": (
                f"{acc['accepted_at']} 应急救护开始，实际接办人 {acc['actor_name']}"
                f"（{acc['auth_label']}）；可据此进行风险评估交班"
            ),
        })
        self._save_module_rows(conn, "risk_assess", rows)
        return entry

    def _update_rescue_on_handback(
        self, conn: sqlite3.Connection, task: dict[str, Any], acc: dict[str, Any], handback: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._load_module_rows(conn, "emergency_rescue")
        entry = next(r for r in rows if r.get("id") == task["rescue_entry_id"])
        history = entry.get("经办历史") or []
        for item in history:
            if item.get("request_key") == acc.get("request_key") and item.get("event") == "受理":
                item["handed_at"] = handback["at"]
                item["handed_to"] = handback["to_actor_name"]
        history.append({
            "handler_id": handback["from_handler_id"], "handler_name": handback["from_handler_name"],
            "event": "交回责任", "at": handback["at"],
            "to_handler": handback["to_actor_name"], "note": handback.get("note"),
        })
        entry.update({
            "处置权状态": f"已交回给 {handback['to_actor_name']}，待原班重新受理",
            "交回时间": handback["at"],
            "交回对象": handback["to_actor_name"],
            "交回说明": handback.get("note") or "",
            "经办历史": history,
        })
        self._save_module_rows(conn, "emergency_rescue", rows)
        return entry

    def _update_risk_on_handback(
        self, conn: sqlite3.Connection, task: dict[str, Any], acc: dict[str, Any], handback: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._load_module_rows(conn, "risk_assess")
        entry = next(r for r in rows if r.get("id") == task["risk_entry_id"])
        entry.update({
            "交班状态": f"现场经办人 {handback['from_handler_name']} 已交回 {handback['to_actor_name']}，待原班接办",
            "交班时间": handback["at"],
            "处置进展": f"{handback['at']} 责任交回：{handback['from_handler_name']} → {handback['to_actor_name']}。{handback.get('note') or ''}",
        })
        self._save_module_rows(conn, "risk_assess", rows)
        return entry

    def _append_measure_to_module(
        self, conn: sqlite3.Connection, module: str, entry_id: int, measure: dict[str, Any]
    ) -> None:
        rows = self._load_module_rows(conn, module)
        entry = next(r for r in rows if r.get("id") == entry_id)
        measures = entry.get("处置措施清单") or []
        measures.append({k: measure[k] for k in ("id", "at", "kind", "content", "actor_name", "role")})
        entry["处置措施清单"] = measures
        line = f"[{measure['at']}][{measure['kind']}][{measure['actor_name']}·{measure['role']}] {measure['content']}"
        existing = str(entry.get("救护措施") or "")
        if line not in existing:
            entry["救护措施"] = (existing + "\n" + line).strip()
        self._save_module_rows(conn, module, rows)

    def _append_progress_to_risk(
        self, conn: sqlite3.Connection, risk_entry_id: int, measure: dict[str, Any]
    ) -> None:
        rows = self._load_module_rows(conn, "risk_assess")
        entry = next(r for r in rows if r.get("id") == risk_entry_id)
        log = entry.get("处置记录") or []
        log.append({k: measure[k] for k in ("at", "kind", "content", "actor_name", "role")})
        entry["处置记录"] = log
        entry["交班状态"] = f"已有 {len(log)} 条处置/准备记录，待风险评估交班"
        entry["处置进展"] = f"{measure['at']} {measure['actor_name']}（{measure['role']}）提交{measure['kind']}：{measure['content'][:80]}"
        self._save_module_rows(conn, "risk_assess", rows)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _task_public(task: dict[str, Any]) -> dict[str, Any]:
        return {**task, "zone_name": ZONES[task["zone_code"]]["name"]}

    @staticmethod
    def _fail(code: str, message: str, **extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": False, "code": code, "message": message, "replayed": False}
        payload.update(extra)
        return payload

    def _record_terminal(
        self, conn: sqlite3.Connection, now_dt: datetime, task_ref: str,
        payload: dict[str, Any], actor: dict[str, str] | None, receipt_no: str | None,
        outcome: dict[str, Any],
    ) -> None:
        self._insert_event(conn, {
            "at": iso(now_dt), "receipt_no": receipt_no, "task_ref": task_ref,
            "event_type": "ACCEPT_REJECTED",
            "actor_id": actor and actor.get("staff_id"), "actor_name": actor and actor.get("name"),
            "device_id": payload.get("device_id") or (actor and actor.get("device_id")),
            "request_key": payload.get("request_key"), "ok": 0, "code": outcome.get("code"),
            "message": outcome["message"],
        })
        key = payload.get("request_key")
        if key:
            self._store_idem(conn, str(key), outcome, now_dt)

    @staticmethod
    def _store_idem(conn: sqlite3.Connection, key: str, response: dict[str, Any], now_dt: datetime) -> None:
        conn.execute(
            "INSERT OR REPLACE INTO dl_idem(request_key, response, created_at) VALUES (?, ?, ?)",
            (key, json.dumps(response, ensure_ascii=False), iso(now_dt) or iso(datetime.now())),
        )

    def _safe_log_replay(self, request_key: str) -> None:
        try:
            with self.connect() as conn:
                self._insert_event(conn, {
                    "at": iso(datetime.now()), "event_type": "REQUEST_REPLAY",
                    "request_key": request_key, "ok": 1, "code": "REPLAY",
                    "message": "断线恢复重试：返回首次实际接办结果，未再次授权",
                })
        except Exception:
            pass


# 进程内单例；路由与应急救护服务共用同一套状态。
night_delegation = NightDelegationService()
