"""夜班代办授权场景测试。

覆盖题述完整链路：
- 东区 21:00 代班回执接 E3（已签收派出的种子状态）与回执生命周期；
- 两部手机分别发起第一项正式处置：先提交者成为唯一经办人，另一合法受理被冲突仲裁；
- 断线同键重试保留首次实际接办结果，撤回后过期/旧权限不能二次授权或开其他单；
- 场区/风险记录边界：东区回执拒西区 W3、清单外 E4 拒、旧西区过期回执拒、原班跨区拒；
- 撤回与接办并发时同一任务只有一个有效经办人；
- 交回责任指引与交回后原班直接接办、另一组补交准备并关联应急救护/风险评估；
- 通用 /api/emergency_rescue/{id}/actions 的「开始救护」核验入口同样生效。
"""
from __future__ import annotations

import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    """每个测试独立临时库，并重新导入 app，确保种子场景全新。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path

    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]

    from app.main import app
    from app.services.delegation import night_delegation as svc

    test_client = TestClient(app)
    yield test_client, svc

    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        os.environ.pop("WORKBENCH_DB", None)
    try:
        os.unlink(path)
    except OSError:
        pass


EAST_RECEIPT = "DL-EAST-E3-20261207-2100"
WEST_OLD_RECEIPT = "DL-WEST-W3-20261206-2100"
T2130 = "2026-12-07T21:30:05"
T2131 = "2026-12-07T21:31:00"


def accept(client, **overrides):
    body = {
        "task_ref": "E3",
        "receipt_no": EAST_RECEIPT,
        "actor_id": "NING-DAIBAN",
        "actor_name": "宁代班",
        "device_id": "PHONE-NING-01",
        "request_key": "k-default",
        "now": T2130,
    }
    body.update(overrides)
    return client.post("/api/delegation/accept", json=body)


class TestSeedAndMeta:
    def test_seed_scenario_state(self, client):
        c, svc = client
        meta = c.get("/api/delegation/meta").json()
        assert meta["ok"] is True
        refs = {t["task_ref"]: t for t in meta["tasks"]}
        assert set(refs) == {"E3", "E4", "W3"}
        assert refs["E3"]["zone_code"] == "EAST"
        assert refs["E3"]["rescue_entry_id"] == 3
        assert refs["E3"]["risk_entry_id"] == 4
        assert refs["E3"]["current_handler"] is None  # 第一项措施/受理尚未发生

        receipts = c.get("/api/delegation/receipts").json()["items"]
        by_no = {r["receipt_no"]: r for r in receipts}
        e3 = by_no[EAST_RECEIPT]
        assert e3["status"] == "DISPATCHED"
        assert e3["zone_code"] == "EAST"
        assert e3["risk_refs"] == ["E3"]
        assert e3["delegate_name"] == "宁代班"
        assert e3["shift_start"] == "2026-12-07T21:00:00"
        assert e3["shift_end"] == "2026-12-08T08:00:00"
        old_west = by_no[WEST_OLD_RECEIPT]
        assert old_west["status"] == "EXPIRED"
        assert old_west["risk_refs"] == ["W3"]

    def test_receipt_detail_is_traceable(self, client):
        c, _ = client
        resp = c.get(f"/api/delegation/receipts/{EAST_RECEIPT}")
        assert resp.status_code == 200
        receipt = resp.json()["receipt"]
        types = [e["event_type"] for e in receipt["events"]]
        assert "RECEIPT_APPLY" in types
        assert "RECEIPT_SIGN" in types
        assert "RECEIPT_DISPATCH" in types
        assert receipt["events"][-1]["message"].startswith("E3 已凭回执正式派出")

    def test_health_still_reports_20_modules(self, client):
        c, _ = client
        assert c.get("/api/health").json()["modules"] == 20
        assert len(c.get("/api/overview").json()["modules"]) == 20


class TestTwoPhonesConflictAndIdempotency:
    def test_full_canonical_sequence(self, client):
        c, svc = client

        # 第一部手机：代班宁代班凭东区 E3 回执发起第一项正式处置
        r1 = accept(c, request_key="PHONE1-E3-START-001").json()
        assert r1["ok"] is True, r1
        assert r1["code"] == "OK"
        assert r1["acceptance"]["handler_name"] == "宁代班"
        assert r1["acceptance"]["auth_mode"] == "receipt"
        assert r1["acceptance"]["receipt_no"] == EAST_RECEIPT
        acc_id = r1["acceptance"]["id"]

        # 急救记录与风险评估记录已关联实际接办人
        rescue = c.get("/api/emergency_rescue/3").json()
        assert rescue["status"] == "救护中"
        assert rescue["实际接办人"] == "宁代班"
        assert rescue["代班回执号"] == EAST_RECEIPT
        assert rescue["处置权状态"] == "唯一有效经办人"
        risk = c.get("/api/risk_assess/4").json()
        assert risk["status"] == "风险较高"  # 高风险结论不被受理动作改写
        assert risk["处置接办人"] == "宁代班"
        assert risk["代班回执号"] == EAST_RECEIPT

        # 断线恢复：同一请求键重试，返回首次结果，不产生第二次授权
        r1_retry = accept(c, request_key="PHONE1-E3-START-001", now="2026-12-07T21:30:20").json()
        assert r1_retry["ok"] is True
        assert r1_retry["replayed"] is True
        assert r1_retry["acceptance"]["id"] == acc_id
        assert len(svc.task_detail("E3")["acceptances"]) == 1

        # 第二部手机：原班贺守东回岗，凭东区直接办理权同时发起 → 冲突拒绝
        r2 = accept(
            c, task_ref="E3", receipt_no=None, auth_mode="direct",
            actor_id="HE-SHOUDONG", actor_name="贺守东",
            device_id="PHONE-HE-02", request_key="PHONE2-E3-START-001", now=T2131,
        ).json()
        assert r2["ok"] is False
        assert r2["code"] == "TASK_ALREADY_ACCEPTED"
        assert r2["current_handler"]["handler_name"] == "宁代班"
        assert r2["guide"]["task_ref"] == "E3"
        assert len(r2["guide"]["steps"]) >= 4
        assert "handback" in r2["guide"]["return_endpoint"]

        # 冲突事件可回查
        events = c.get("/api/delegation/events?task_ref=E3").json()["items"]
        assert any(e["code"] == "TASK_ALREADY_ACCEPTED" and e["actor_name"] == "贺守东" for e in events)

        # 撤回与接办并发后的撤回申请：原班回岗撤回 E3 回执
        rv = c.post(
            f"/api/delegation/receipts/{EAST_RECEIPT}/revoke",
            json={"actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
                  "reason": "原值班员回岗，撤回夜班代办", "now": "2026-12-07T21:32:30"},
        ).json()
        assert rv["ok"] is True and rv["receipt"]["status"] == "REVOKED"

        # 撤回后再用同一断线请求重试：仍保留宁代班的实际接办结果
        r1_after = accept(c, request_key="PHONE1-E3-START-001", now="2026-12-07T21:33:00").json()
        assert r1_after["replayed"] is True
        assert r1_after["acceptance"]["id"] == acc_id
        assert r1_after["acceptance"]["handler_name"] == "宁代班"

        # 撤回后用旧权限发起新请求 → 拒绝，不能拿到第二次授权
        r_new = accept(c, request_key="PHONE1-E3-NEW-AFTER-REVOKE", now="2026-12-07T21:33:10").json()
        assert r_new["ok"] is False
        assert r_new["code"] == "RECEIPT_REVOKED"

        # 全程 E3 只有一个有效经办人
        detail = c.get("/api/delegation/tasks/E3").json()["task"]
        assert detail["active_acceptance"]["handler_name"] == "宁代班"

    def test_scope_boundaries_east_receipt_cannot_touch_west_or_other(self, client):
        c, _ = client
        # 先让 E3 被宁代班受理，避免后续与仲裁无关的干扰；本测试重点是范围判定。
        accept(c, request_key="k-e3-win")

        # E3 回执领取清单外的东区另一单 E4
        r_e4 = accept(c, task_ref="E4", request_key="k-e4", now="2026-12-07T21:31:30").json()
        assert r_e4["ok"] is False
        assert r_e4["code"] == "RISK_SCOPE_MISMATCH"
        assert "E4" in r_e4["message"] and "E3" in r_e4["message"]

        # 东区回执领取西区 W3
        r_w = accept(c, task_ref="W3", request_key="k-cross-zone", now="2026-12-07T21:31:40").json()
        assert r_w["ok"] is False
        assert r_w["code"] == "ZONE_MISMATCH"
        assert "东区" in r_w["message"] and "西区" in r_w["message"]

        # 旧西区回执（上一夜班，已过期）尝试 W3
        r_old = accept(
            c, task_ref="W3", receipt_no=WEST_OLD_RECEIPT,
            actor_id="QI-XI", actor_name="祁西", device_id="PHONE-QI-03",
            request_key="k-old-west", now="2026-12-07T21:31:50",
        ).json()
        assert r_old["ok"] is False
        assert r_old["code"] == "RECEIPT_EXPIRED"

        # 东区原班直接权限也不能办理西区
        r_he_w = accept(
            c, task_ref="W3", receipt_no=None, auth_mode="direct",
            actor_id="HE-SHOUDONG", actor_name="贺守东",
            request_key="k-he-west", now="2026-12-07T21:32:00",
        ).json()
        assert r_he_w["ok"] is False
        assert r_he_w["code"] == "DIRECT_AUTHORITY_DENIED"

        # 所有被拒尝试都留下审计事件，且 W3/E4 没有产生任何受理
        assert c.get("/api/delegation/tasks/W3").json()["task"]["active_acceptance"] is None
        assert c.get("/api/delegation/tasks/E4").json()["task"]["active_acceptance"] is None
        west_events = c.get("/api/delegation/events?task_ref=W3").json()["items"]
        codes = {e["code"] for e in west_events}
        assert {"ZONE_MISMATCH", "RECEIPT_EXPIRED", "DIRECT_AUTHORITY_DENIED"} <= codes


class TestHandbackAndLatePreparation:
    def test_handback_then_original_retakes_and_delegate_submits_prep(self, client):
        c, _ = client
        accept(c, request_key="k-ning-win")

        # 非经办人不能交回
        denied = c.post("/api/delegation/handback", json={
            "task_ref": "E3", "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
            "request_key": "k-hb-denied", "now": "2026-12-07T21:37:00",
        }).json()
        assert denied["ok"] is False and denied["code"] == "HANDBACK_FORBIDDEN"

        # 还在现场的宁代班查询交回指引
        guide = c.get("/api/delegation/tasks/E3/handback-guide").json()["guide"]
        assert guide["current_handler"]["handler_name"] == "宁代班"
        assert any("handback" in step for step in guide["steps"])

        # 宁代班交回责任给原班贺守东
        hb = c.post("/api/delegation/handback", json={
            "task_ref": "E3", "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
            "to_actor_id": "HE-SHOUDONG", "to_actor_name": "贺守东",
            "note": "现场警戒与临时支护已就位，第一项措施待原班确认",
            "request_key": "k-hb-ok", "now": "2026-12-07T21:38:00",
        }).json()
        assert hb["ok"] is True and hb["acceptance"]["status"] == "HANDED_BACK"

        # 交回幂等：同键重试返回同一交回结果
        hb_retry = c.post("/api/delegation/handback", json={
            "task_ref": "E3", "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
            "request_key": "k-hb-ok", "now": "2026-12-07T21:38:30",
        }).json()
        assert hb_retry["replayed"] is True

        # 原班凭东区直接办理权在另一部手机受理 → 唯一有效经办人变为贺守东
        retake = accept(
            c, receipt_no=None, auth_mode="direct",
            actor_id="HE-SHOUDONG", actor_name="贺守东", device_id="PHONE-HE-02",
            request_key="k-he-retake", now="2026-12-07T21:40:00",
        ).json()
        assert retake["ok"] is True
        assert retake["acceptance"]["handler_name"] == "贺守东"

        # 另一组（仍在现场的宁代班）实际补交现场准备
        m1 = c.post("/api/delegation/tasks/E3/measures", json={
            "actor_id": "NING-DAIBAN", "actor_name": "宁代班", "kind": "现场准备",
            "content": "补交准备：布设警戒带、清点钢管支撑与拉索、完成临时支护物料就位",
            "request_key": "k-measure-ning", "now": "2026-12-07T21:42:00",
        }).json()
        assert m1["ok"] is True
        assert m1["measure"]["role"] == "原现场经办人（补交准备）"

        # 正式经办人提交第一项正式处置措施
        m2 = c.post("/api/delegation/tasks/E3/measures", json={
            "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
            "kind": "第一项措施",
            "content": "对倾斜侧柏主枝设置临时拉索并加固，切口涂抹防腐剂",
            "request_key": "k-measure-he", "now": "2026-12-07T21:45:00",
        }).json()
        assert m2["ok"] is True and m2["measure"]["role"] == "正式经办人"

        rescue = c.get("/api/emergency_rescue/3").json()
        assert "补交准备" in rescue["救护措施"]
        assert "第一项措施" in rescue["救护措施"]
        assert rescue["实际接办人"] == "贺守东"
        history_names = [(h.get("handler_name"), h.get("event")) for h in rescue["经办历史"]]
        assert ("宁代班", "受理") in history_names
        assert ("宁代班", "交回责任") in history_names
        assert ("贺守东", "受理") in history_names

        risk = c.get("/api/risk_assess/4").json()
        assert risk["处置接办人"] == "贺守东"
        assert len(risk["处置记录"]) == 2
        # 风险评估交班视图能看到两组人的记录
        assert any(r["actor_name"] == "宁代班" for r in risk["处置记录"])

        detail = c.get("/api/delegation/tasks/E3").json()["task"]
        assert detail["active_acceptance"]["handler_name"] == "贺守东"
        assert sum(1 for a in detail["acceptances"] if a["status"] == "ACCEPTED") == 1


class TestReceiptLifecycleApi:
    def test_apply_sign_dispatch_and_verify(self, client):
        c, _ = client
        # 东区 21:00 新申请承接 E4（E3 回执之外的另一张单）
        created = c.post("/api/delegation/receipts", json={
            "delegate_name": "宁代班", "delegate_id": "NING-DAIBAN",
            "zone_code": "EAST", "risk_refs": ["E4"],
            "shift_start": "2026-12-07T21:00:00", "shift_end": "2026-12-08T08:00:00",
            "reason": "东区夜班 E4 代办申请", "now": "2026-12-07T21:00:00",
            "request_key": "k-create-e4",
        }).json()
        assert created["ok"] and created["receipt"]["status"] == "ISSUED"
        no = created["receipt"]["receipt_no"]
        assert no.startswith("DL-EAST-")

        # 未签收不能核验受理
        unverified = c.post("/api/delegation/verify", json={
            "task_ref": "E4", "receipt_no": no, "actor_id": "NING-DAIBAN", "now": "2026-12-07T21:05:00",
        }).json()
        assert unverified["ok"] is False and unverified["code"] == "RECEIPT_NOT_SIGNED"

        assert c.post(f"/api/delegation/receipts/{no}/sign", json={
            "actor_id": "NING-DAIBAN", "actor_name": "宁代班", "now": "2026-12-07T21:01:00",
        }).json()["receipt"]["status"] == "SIGNED"
        assert c.post(f"/api/delegation/receipts/{no}/dispatch", json={
            "actor_id": "WU-DIAODU", "actor_name": "吴调度", "now": "2026-12-07T21:02:00",
        }).json()["receipt"]["status"] == "DISPATCHED"

        verified = c.post("/api/delegation/verify", json={
            "task_ref": "E4", "receipt_no": no, "actor_id": "NING-DAIBAN", "now": "2026-12-07T21:10:00",
        }).json()
        assert verified["ok"] is True and verified["checks"]["zone"]["receipt_zone"] == "EAST"

        # 非法申请：西区任务放进东区回执
        bad = c.post("/api/delegation/receipts", json={
            "delegate_name": "宁代班", "zone_code": "EAST", "risk_refs": ["W3"],
        }).json()
        assert bad["ok"] is False and bad["code"] == "RISK_SCOPE_INVALID"

    def test_verify_endpoint_pure_check(self, client):
        c, _ = client
        ok = c.post("/api/delegation/verify", json={
            "task_ref": "E3", "receipt_no": EAST_RECEIPT,
            "actor_id": "NING-DAIBAN", "now": T2130,
        }).json()
        assert ok["ok"] is True
        assert ok["checks"]["shift"]["now"] == T2130

    def test_retry_after_shift_expiry_keeps_original_result(self, client):
        """断线重试发生在班次结束之后：同键返回首次结果，过期班次不能拿到第二次授权。"""
        c, svc = client
        first = accept(c, request_key="k-expiry-retry", now=T2130).json()
        assert first["ok"] is True
        acc_id = first["acceptance"]["id"]

        # 时间推到次日中午（夜班 08:00 已结束），用同一请求键重试
        late = accept(c, request_key="k-expiry-retry", now="2026-12-08T12:00:00").json()
        assert late["replayed"] is True
        assert late["acceptance"]["id"] == acc_id
        assert late["acceptance"]["handler_name"] == "宁代班"
        # 没有因为过期后的重试而新增受理或换人
        assert len(svc.task_detail("E3")["acceptances"]) == 1


class TestGenericEmergencyActionEntry:
    def test_start_rescue_requires_delegation_context(self, client):
        c, _ = client
        # E3（id=3）是夜班代办任务：裸动作必须被核验入口拦下
        bare = c.post("/api/emergency_rescue/3/actions", json={"action": "开始救护"})
        assert bare.status_code == 200
        data = bare.json()
        assert data["ok"] is False
        assert "回执" in data["message"] or "代办" in data["message"]

        # 带核验上下文走同一仲裁入口，成功并联动
        ok = c.post("/api/emergency_rescue/3/actions", json={
            "action": "开始救护",
            "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
            "receipt_no": EAST_RECEIPT, "device_id": "PHONE-NING-01",
            "request_key": "k-generic-start", "now": T2130,
        }).json()
        assert ok["ok"] is True, ok
        assert ok["entry"]["status"] == "救护中"
        assert ok["entry"]["实际接办人"] == "宁代班"

    def test_legacy_rescue_row_keeps_plain_flow(self, client):
        c, _ = client
        # EMER-0002（id=2）没有任务编号，保持原有通用状态流转
        resp = c.post("/api/emergency_rescue/2/actions", json={"action": "开始救护"})
        data = resp.json()
        assert data["ok"] is True
        assert data["entry"]["status"] == "救护中"


class TestConcurrentArbitration:
    def test_revoke_and_accept_race_has_one_handler(self, client):
        _, svc = client
        barrier = __import__("threading").Barrier(9)
        results: list[dict] = []

        def revoke():
            barrier.wait()
            return svc.transition_receipt(EAST_RECEIPT, "revoke", {
                "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
                "reason": "并发回岗撤回", "now": "2026-12-07T21:30:10",
                "request_key": "race-revoke",
            })

        def accept_ning(i):
            barrier.wait()
            return svc.accept_rescue({
                "task_ref": "E3", "receipt_no": EAST_RECEIPT,
                "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
                "device_id": "PHONE-NING-01", "request_key": f"race-ning-{i}",
                "now": "2026-12-07T21:30:05",
            })

        def accept_he(i):
            barrier.wait()
            return svc.accept_rescue({
                "task_ref": "E3", "auth_mode": "direct",
                "actor_id": "HE-SHOUDONG", "actor_name": "贺守东",
                "device_id": "PHONE-HE-02", "request_key": f"race-he-{i}",
                "now": "2026-12-07T21:30:05",
            })

        with ThreadPoolExecutor(max_workers=9) as pool:
            futs = [pool.submit(revoke)]
            futs += [pool.submit(accept_ning, i) for i in range(4)]
            futs += [pool.submit(accept_he, i) for i in range(4)]
            for f in futs:
                results.append(f.result())

        accepts = results[1:]
        successes = [r for r in accepts if r.get("ok")]
        assert len(successes) == 1, f"应有且仅有一份受理成功：{[(r.get('code'), r.get('message')[:40]) for r in accepts]}"
        winner = successes[0]["acceptance"]["handler_name"]
        active = svc.active_acceptance("E3")
        assert active is not None and active["actor_name"] == winner
        detail = svc.task_detail("E3")
        active_rows = [a for a in detail["acceptances"] if a["status"] == "ACCEPTED"]
        assert len(active_rows) == 1
        # 回执最终一定是撤回状态（撤回线程的结果）
        assert svc.get_receipt(EAST_RECEIPT)["status"] == "REVOKED"

    def test_concurrent_duplicate_same_key_single_result(self, client):
        _, svc = client
        barrier = __import__("threading").Barrier(6)

        def call():
            barrier.wait()
            return svc.accept_rescue({
                "task_ref": "E3", "receipt_no": EAST_RECEIPT,
                "actor_id": "NING-DAIBAN", "actor_name": "宁代班",
                "request_key": "same-key-concurrent", "now": T2130,
            })

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = [f.result() for f in [pool.submit(call) for _ in range(6)]]
        # 同一幂等键：最多一个真正创建受理；其余要么重放同一结果，要么被唯一索引/仲裁挡住
        ok = [o for o in outcomes if o.get("ok")]
        assert len(ok) >= 1
        acc_ids = {o["acceptance"]["id"] for o in ok if o.get("acceptance")}
        assert len(acc_ids) == 1
        assert len(svc.task_detail("E3")["acceptances"]) == 1
