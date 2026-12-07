#!/usr/bin/env python3
"""撤回与救护接办并发的 HTTP 级仲裁验证。

对一个全新启动的后端（建议端口 8001、独立库）同时发起：
- 1 个原班回岗撤回 E3 回执请求；
- 4 个手机①宁代班凭 E3 回执的开始救护请求（不同幂等键）；
- 4 个手机②贺守东原班直接权限的开始救护请求（不同幂等键）。

断言：9 个并发请求中恰好 1 个受理成功，任务 E3 最终只有一个 ACCEPTED 经办人，
且回执最终为 REVOKED。任一不满足则退出码 1。

用法：
    WORKBENCH_DB=runtime/race.sqlite3 .venv/bin/uvicorn app.main:app --port 8001 &
    .venv/bin/python scripts/night_delegation_race.py
"""
from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = os.environ.get("RACE_BASE", "http://127.0.0.1:8001").rstrip("/")
RECEIPT = "DL-EAST-E3-20261207-2100"
BARRIER = threading.Barrier(9)


def post(path: str, body: dict) -> dict:
    BARRIER.wait()
    with httpx.Client(timeout=30) as client:
        resp = client.post(f"{BASE}{path}", json=body)
    return resp.json()


def revoke() -> tuple[str, str, dict]:
    result = post(f"/api/delegation/receipts/{RECEIPT}/revoke", {
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "reason": "并发：原班回岗撤回", "now": "2026-12-07T21:30:10",
        "request_key": "race-revoke",
    })
    return "REVOKE", "race-revoke", result


def accept_ning(i: int) -> tuple[str, str, dict]:
    key = f"race-ning-{i}"
    result = post("/api/delegation/accept", {
        "task_ref": "E3", "receipt_no": RECEIPT,
        "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
        "device_id": "PHONE-NING-01", "request_key": key,
        "now": "2026-12-07T21:30:05",
    })
    return f"NING{i + 1}", key, result


def accept_he(i: int) -> tuple[str, str, dict]:
    key = f"race-he-{i}"
    result = post("/api/delegation/accept", {
        "task_ref": "E3", "auth_mode": "direct", "receipt_no": None,
        "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
        "device_id": "PHONE-HE-02", "request_key": key,
        "now": "2026-12-07T21:30:05",
    })
    return f"HE{i + 1}", key, result


def main() -> int:
    with httpx.Client(timeout=10) as client:
        health = client.get(f"{BASE}/api/health").json()
    assert health.get("ok"), f"服务未就绪：{health}"
    print(f"目标 {BASE} 健康检查通过")

    with ThreadPoolExecutor(max_workers=9) as pool:
        futures = [pool.submit(revoke)]
        futures += [pool.submit(accept_ning, i) for i in range(4)]
        futures += [pool.submit(accept_he, i) for i in range(4)]
        labeled = [f.result() for f in futures]

    revoke_label, revoke_key, revoke_result = labeled[0]
    accept_results = [(label, key, result) for label, key, result in labeled[1:]]
    successes = [(label, key, r) for label, key, r in accept_results if r.get("ok")]
    print("\n并发受理结果（标签/幂等键/服务端判定）：")
    for label, key, r in accept_results:
        handler = r.get("acceptance", {}).get("handler_name") if r.get("ok") else "-"
        win_key = r.get("acceptance", {}).get("request_key") if r.get("ok") else "-"
        print(f"  {label:<6} key={key:<14} ok={r.get('ok')!s:<5} code={r.get('code'):<22} "
              f"handler={handler} returned_key={win_key}")
    print(f"撤回：key={revoke_key} ok={revoke_result.get('ok')} "
          f"status={revoke_result.get('receipt', {}).get('status')}")

    with httpx.Client(timeout=10) as client:
        task = client.get(f"{BASE}/api/delegation/tasks/E3").json()["task"]
        receipt = client.get(f"{BASE}/api/delegation/receipts/{RECEIPT}").json()["receipt"]

    active = [a for a in task["acceptances"] if a["status"] == "ACCEPTED"]
    print(f"\n最终 E3 受理记录：{[(a['handler_name'], a['status'], a.get('request_key')) for a in task['acceptances']]}")
    print(f"当前有效经办人：{task['active_acceptance']['handler_name'] if task['active_acceptance'] else None} "
          f"key={task['active_acceptance'].get('request_key') if task['active_acceptance'] else None}")
    print(f"回执状态：{receipt['status']}")

    ok = (
        len(successes) == 1
        and len(active) == 1
        and receipt["status"] == "REVOKED"
        and successes[0][1] == active[0].get("request_key")
        and successes[0][2]["acceptance"]["handler_name"] == active[0]["handler_name"]
    )
    print("\n" + ("RACE CHECK PASSED：并发下同一任务只有一个有效经办人，且成功响应键与落库键一致"
                 if ok else "RACE CHECK FAILED：仲裁不变量或键关联被破坏"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
