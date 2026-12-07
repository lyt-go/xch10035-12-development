#!/usr/bin/env python3
"""题述夜班代办冲突场景的可执行核对脚本（对运行中的后端发真实 HTTP 请求）。

用法：
    cd backend
    # 先启动后端（建议使用全新场景库）：
    WORKBENCH_DB=runtime/night_scenario.sqlite3 .venv/bin/uvicorn app.main:app \
        --host 127.0.0.1 --port 8000
    # 另一个终端运行：
    .venv/bin/python scripts/night_delegation_scenario.py

可用环境变量 SCENARIO_BASE 覆盖地址。脚本逐步执行「两部手机分别发起第一项正式处置」
并核对：唯一经办人、断线重试保留结果、撤回冲突、跨区/旧西区拒绝、交回指引、
补交准备、应急救护与风险评估两页的关联结果。任一核对失败则以非零码退出。
"""
from __future__ import annotations

import json
import os
import sys

import httpx

BASE = os.environ.get("SCENARIO_BASE", "http://127.0.0.1:8000").rstrip("/")
EAST_RECEIPT = "DL-EAST-E3-20261207-2100"
WEST_OLD_RECEIPT = "DL-WEST-W3-20261206-2100"

passed: list[str] = []
failed: list[str] = []
report_lines: list[str] = []


def log(line: str = "") -> None:
    print(line)
    report_lines.append(line)


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    (passed if condition else failed).append(name)
    log(f"  [{mark}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if detail and condition:
        log(f"         {detail}")


def call(method: str, path: str, body: dict | None = None) -> dict:
    url = f"{BASE}{path}"
    with httpx.Client(timeout=15) as client:
        resp = client.request(method, url, json=body)
    if resp.status_code >= 500:
        raise RuntimeError(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:500]}")
    try:
        return resp.json()
    except json.JSONDecodeError:
        raise RuntimeError(f"{method} {path} -> 非 JSON 响应 {resp.status_code}: {resp.text[:300]}")


def post(path: str, body: dict) -> dict:
    return call("POST", path, body)


def get(path: str) -> dict:
    return call("GET", path)


def main() -> int:
    log("=" * 78)
    log("夜班代办 E3 冲突场景核对（两部手机 + 撤回 + 西区拒绝）")
    log(f"目标服务：{BASE}")
    log("=" * 78)

    health = get("/api/health")
    check("后端健康检查", health.get("ok") is True and health.get("modules") == 20, str(health))

    meta = get("/api/delegation/meta")
    tasks = {t["task_ref"]: t for t in meta["tasks"]}
    check("任务台账含 E3/E4/W3", set(tasks) == {"E3", "E4", "W3"}, str(sorted(tasks)))
    check(
        "E3 初始无有效经办人（第一项措施未提交）",
        tasks["E3"]["current_handler"] is None,
        json.dumps(tasks["E3"]["current_handler"], ensure_ascii=False),
    )

    receipt = get(f"/api/delegation/receipts/{EAST_RECEIPT}")["receipt"]
    check(
        "东区 21:00 E3 回执已签收并正式派出",
        receipt["status"] == "DISPATCHED"
        and receipt["zone_code"] == "EAST"
        and receipt["risk_refs"] == ["E3"]
        and receipt["delegate_name"] == "宁代班",
        f"status={receipt['status']} refs={receipt['risk_refs']}",
    )
    old_west = next(r for r in get("/api/delegation/receipts")["items"]
                    if r["receipt_no"] == WEST_OLD_RECEIPT)
    check("旧西区 W3 回执为过期状态", old_west["status"] == "EXPIRED", old_west["status"])

    # ---------------------------------------------------------------- 手机①
    log("\n— 手机① 宁代班（PHONE-NING-01）凭东区 E3 回执发起第一项正式处置 —")
    p1_key = "SCENARIO-PHONE1-E3-START"
    r1 = post("/api/delegation/accept", {
        "task_ref": "E3", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "device_id": "PHONE-NING-01", "request_key": p1_key,
        "now": "2026-12-07T21:30:05",
    })
    check("手机①受理成功，宁代班成为 E3 经办人",
          r1.get("ok") is True and r1["acceptance"]["handler_name"] == "宁代班",
          r1.get("message", ""))
    acc_id = r1.get("acceptance", {}).get("id")

    log("\n— 接单提交未返回：断线恢复后用同一请求键重试 —")
    r1_retry = post("/api/delegation/accept", {
        "task_ref": "E3", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "device_id": "PHONE-NING-01", "request_key": p1_key,
        "now": "2026-12-07T21:30:20",
    })
    check("重试返回首次实际接办结果且标记 replayed",
          r1_retry.get("replayed") is True and r1_retry["acceptance"]["id"] == acc_id,
          f"replayed={r1_retry.get('replayed')} id={r1_retry.get('acceptance', {}).get('id')}")

    # ---------------------------------------------------------------- 手机②
    log("\n— 手机② 贺守东（PHONE-HE-02）原班回岗，凭东区直接办理权发起 —")
    r2 = post("/api/delegation/accept", {
        "task_ref": "E3", "auth_mode": "direct", "receipt_no": None,
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "device_id": "PHONE-HE-02", "request_key": "SCENARIO-PHONE2-E3-START",
        "now": "2026-12-07T21:31:00",
    })
    check("第二份合法受理被冲突仲裁拒绝",
          r2.get("ok") is False and r2.get("code") == "TASK_ALREADY_ACCEPTED",
          f"code={r2.get('code')} msg={r2.get('message')}")
    check("冲突响应指明当前可现场控制人=宁代班",
          r2.get("current_handler", {}).get("handler_name") == "宁代班",
          json.dumps(r2.get("current_handler"), ensure_ascii=False))
    check("冲突响应附带交回责任步骤", bool(r2.get("guide", {}).get("steps")),
          json.dumps(r2.get("guide", {}), ensure_ascii=False)[:200])

    # ---------------------------------------------------------------- 边界核对
    log("\n— 权限边界核对（东区回执不能跨区/超范围；旧西区尝试应拒）—")
    r_e4 = post("/api/delegation/accept", {
        "task_ref": "E4", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "request_key": "SCENARIO-E3-TO-E4", "now": "2026-12-07T21:31:30",
    })
    check("E3 回执领取清单外 E4 被拒（RISK_SCOPE_MISMATCH）",
          r_e4.get("code") == "RISK_SCOPE_MISMATCH", r_e4.get("message", ""))

    r_cross = post("/api/delegation/accept", {
        "task_ref": "W3", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "request_key": "SCENARIO-EAST-TO-WEST", "now": "2026-12-07T21:31:40",
    })
    check("持东区回执替西区领 W3 被拒（ZONE_MISMATCH）",
          r_cross.get("code") == "ZONE_MISMATCH", r_cross.get("message", ""))

    r_old = post("/api/delegation/accept", {
        "task_ref": "W3", "receipt_no": WEST_OLD_RECEIPT,
        "actor_id": "QI-XI", "actor_name": "祁西", "device_id": "PHONE-QI-03",
        "request_key": "SCENARIO-OLD-WEST", "now": "2026-12-07T21:31:50",
    })
    check("旧西区过期回执尝试 W3 被拒（RECEIPT_EXPIRED）",
          r_old.get("code") == "RECEIPT_EXPIRED", r_old.get("message", ""))

    r_he_w = post("/api/delegation/accept", {
        "task_ref": "W3", "auth_mode": "direct", "receipt_no": None,
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "request_key": "SCENARIO-HE-DIRECT-WEST", "now": "2026-12-07T21:32:00",
    })
    check("东区原班直接权限办理西区 W3 被拒（DIRECT_AUTHORITY_DENIED）",
          r_he_w.get("code") == "DIRECT_AUTHORITY_DENIED", r_he_w.get("message", ""))

    # ---------------------------------------------------------------- 撤回
    log("\n— 原班回岗撤回申请进入：撤回东区 E3 回执 —")
    rv = post(f"/api/delegation/receipts/{EAST_RECEIPT}/revoke", {
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "reason": "原值班员回岗，撤回夜班代办", "now": "2026-12-07T21:32:30",
    })
    check("撤回成功且回执状态=REVOKED",
          rv.get("ok") is True and rv["receipt"]["status"] == "REVOKED", rv.get("message", ""))

    log("\n— 撤回后再次重发手机①原请求（断线恢复）—")
    r1_late = post("/api/delegation/accept", {
        "task_ref": "E3", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "device_id": "PHONE-NING-01", "request_key": p1_key,
        "now": "2026-12-07T21:33:00",
    })
    check("撤回后重试仍保留宁代班实际接办结果（不二次授权）",
          r1_late.get("replayed") is True and r1_late["acceptance"]["id"] == acc_id,
          f"replayed={r1_late.get('replayed')}")

    r_new = post("/api/delegation/accept", {
        "task_ref": "E3", "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "request_key": "SCENARIO-AFTER-REVOKE-NEW", "now": "2026-12-07T21:33:10",
    })
    check("撤回后不能再以旧权限开 E3 新受理（RECEIPT_REVOKED）",
          r_new.get("code") == "RECEIPT_REVOKED", r_new.get("message", ""))

    # ------------------------------------------------- 分别查看两个业务模块（撤回时点）
    log("\n— 分别查看「应急救护」与「风险评估」（撤回时点的交班关联）—")
    rescue = get("/api/emergency_rescue/3")
    log(f"  应急救护 EMER-0003：status={rescue.get('status')} "
        f"救护人={rescue.get('救护人')} 实际接办人={rescue.get('实际接办人')} "
        f"回执={rescue.get('代班回执号')} 处置权={rescue.get('处置权状态')}")
    check("应急救护 E3 记录关联实际接办人宁代班且状态=救护中",
          rescue.get("status") == "救护中" and rescue.get("实际接办人") == "宁代班"
          and rescue.get("代班回执号") == EAST_RECEIPT)

    risk = get("/api/risk_assess/4")
    log(f"  风险评估 RISK-0004：status={risk.get('status')} 处置接办人={risk.get('处置接办人')} "
        f"交班状态={risk.get('交班状态')}")
    check("风险评估 E3 记录关联同一实际接办人，可用于交班",
          risk.get("处置接办人") == "宁代班" and risk.get("代班回执号") == EAST_RECEIPT
          and "交班" in str(risk.get("交班状态", "")))

    task_now = get("/api/delegation/tasks/E3")["task"]
    check("撤回时点 E3 仍只有一个有效经办人宁代班",
          task_now["active_acceptance"]["handler_name"] == "宁代班",
          json.dumps(task_now.get("active_acceptance"), ensure_ascii=False))

    # ---------------------------------------------------------------- 交回
    log("\n— 还在现场的宁代班查询交回指引并交回责任 —")
    guide = get("/api/delegation/tasks/E3/handback-guide")["guide"]
    check("交回指引指明当前经办人及步骤",
          guide["current_handler"]["handler_name"] == "宁代班" and len(guide["steps"]) >= 4)
    hb = post("/api/delegation/handback", {
        "task_ref": "E3", "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "to_actor_id": "HE-SHOUDONG", "to_actor_name": "贺守东",
        "note": "现场警戒带与临时拉索已就位，先期准备完成，交回原班",
        "request_key": "SCENARIO-HANDBACK-1", "now": "2026-12-07T21:38:00",
    })
    check("交回登记成功，受理状态=HANDED_BACK",
          hb.get("ok") is True and hb["acceptance"]["status"] == "HANDED_BACK",
          hb.get("message", ""))

    log("\n— 原班贺守东在手机②凭东区直接办理权重新受理 —")
    retake = post("/api/delegation/accept", {
        "task_ref": "E3", "auth_mode": "direct", "receipt_no": None,
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "device_id": "PHONE-HE-02", "request_key": "SCENARIO-HE-RETAKE",
        "now": "2026-12-07T21:40:00",
    })
    check("原班重新受理成功并成为唯一有效经办人",
          retake.get("ok") is True and retake["acceptance"]["handler_name"] == "贺守东",
          retake.get("message", ""))

    # ---------------------------------------------------------------- 补交
    log("\n— 另一组（仍在现场的宁代班）实际补交准备；原班提交第一项措施 —")
    m1 = post("/api/delegation/tasks/E3/measures", {
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班", "kind": "现场准备",
        "content": "补交准备：布设警戒带、清点 DN80 钢管支撑与 M16 拉索、临时支护物料就位",
        "request_key": "SCENARIO-MEASURE-NING", "now": "2026-12-07T21:42:00",
    })
    check("宁代班补交现场准备被记录并标注角色",
          m1.get("ok") is True and "补交" in str(m1.get("measure", {}).get("role", "")),
          m1.get("message", ""))
    m2 = post("/api/delegation/tasks/E3/measures", {
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东", "kind": "第一项措施",
        "content": "第一项正式处置：对 E3 倾斜侧柏主枝设置临时拉索并加固，断面涂抹防腐剂",
        "request_key": "SCENARIO-MEASURE-HE", "now": "2026-12-07T21:45:00",
    })
    check("贺守东提交第一项正式处置措施", m2.get("ok") is True, m2.get("message", ""))

    rescue_final = get("/api/emergency_rescue/3")
    risk_final = get("/api/risk_assess/4")
    check("应急救护记录含两组措施且当前接办人=贺守东",
          "补交准备" in rescue_final.get("救护措施", "")
          and "第一项措施" in rescue_final.get("救护措施", "")
          and rescue_final.get("实际接办人") == "贺守东")
    check("风险评估记录含两条处置记录并可交班",
          len(risk_final.get("处置记录") or []) == 2
          and risk_final.get("处置接办人") == "贺守东")

    final_task = get("/api/delegation/tasks/E3")["task"]
    active = [a for a in final_task["acceptances"] if a["status"] == "ACCEPTED"]
    check("最终 E3 仅有一份正式处置权（一个 ACCEPTED 经办人）", len(active) == 1
          and active[0]["handler_name"] == "贺守东",
          json.dumps([(a["handler_name"], a["status"]) for a in final_task["acceptances"]], ensure_ascii=False))

    events = get("/api/delegation/events?task_ref=E3&limit=100")["items"]
    log(f"\n  E3 审计事件 {len(events)} 条（最新在前）：")
    for e in events[:14]:
        log(f"    {e['at']}  {e['event_type']:<18} {'OK ' if e['ok'] else 'REJ'} "
            f"{e.get('code') or '':<22} {e.get('actor_name') or ''} — {e['message'][:60]}")

    log("\n" + "=" * 78)
    log(f"核对完成：通过 {len(passed)} 项，失败 {len(failed)} 项")
    if failed:
        log("失败项：")
        for name in failed:
            log(f"  - {name}")
    log("=" * 78)

    out_path = os.environ.get("SCENARIO_REPORT")
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(report_lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
