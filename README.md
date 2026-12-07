# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 夜班代办授权（高风险记录专项）

风险较高记录的夜班代办规则独立成域，后端在 `backend/app/services/delegation.py`
与 `backend/app/routers/delegation.py`，前端入口为侧边栏「夜班代办」（路由
`/night-delegation`，页面 `frontend/src/views/DelegationView.vue`）。

### 业务规则

- **临时代班回执可回查**：回执号如 `DL-EAST-E3-20261207-2100`，持久化在 SQLite
  `dl_receipts` 表，签发/签收/派出/撤回/过期/受理/冲突/交回/重试全部写入
  `dl_events` 审计流，`GET /api/delegation/receipts/{no}` 可回查完整生命周期。
- **权限三重限定**：回执只在声明的**班次时间窗**（如 2026-12-07 21:00–次日 08:00）、
  **场区**（`EAST` 东区 / `WEST` 西区）和**明确风险记录清单**（`risk_refs`，如 `["E3"]`）
  内有效。持东区 E3 回执不能领西区 W3（`ZONE_MISMATCH`），也不能领清单外 E4
  （`RISK_SCOPE_MISMATCH`）；上一夜班的旧西区回执在新班次尝试会被拒
  （`RECEIPT_EXPIRED`）；东区原班直接权限不能办西区（`DIRECT_AUTHORITY_DENIED`）。
- **开始救护时核验经办人**：`POST /api/delegation/accept` 是应急救护「开始救护」的
  核验入口，支持 `receipt`（凭回执）与 `direct`（原班直接权限）两种方式。受理在单个
  SQLite 立即写事务内完成，并把实际接办人同步写回 `emergency_rescue`（`实际接办人`、
  `代班回执号`、`处置权状态`、`经办历史`）与 `risk_assess`（`处置接办人`、
  `交班状态`、`处置记录`），供风险评估交班。通用动作
  `POST /api/emergency_rescue/{id}/actions` 在 `action=开始救护` 且记录带 `任务编号`
  时同样走该仲裁（可在 body 平铺 `actor_id/actor_name/receipt_no/device_id/request_key/now`）。
- **并发唯一经办人**：`dl_acceptances` 上有任务级部分唯一索引
  `ux_dl_active_task ... WHERE status='ACCEPTED'`，配合 `BEGIN IMMEDIATE` 串行写事务，
  保证撤回与接办并发时同一任务只有一个有效经办人；后到的合法请求返回
  `TASK_ALREADY_ACCEPTED`、当前经办人信息和交回指引。
- **断线重试保留结果**：每个受理/交回/措施请求带 `request_key`，结果存入 `dl_idem`；
  同一键重试（哪怕回执此刻已撤回/班次已过期）原样返回首次实际接办结果并标记
  `replayed=true`，不会产生第二次授权。
- **撤回与交回**：原班回岗调用
  `POST /api/delegation/receipts/{no}/revoke` 后回执立即失效，不能再用于任何新单；
  已原子受理的现场结果不被抹除。仍在现场的经办人可先
  `GET /api/delegation/tasks/{ref}/handback-guide` 查看交回步骤，再
  `POST /api/delegation/handback` 登记交回；原班随后凭直接权限重新受理，成为唯一
  经办人。另一组（原现场经办人）仍可通过
  `POST /api/delegation/tasks/{ref}/measures` 补交现场准备/第一项措施，记录带角色
  并关联两个业务模块。

### 题述场景种子（首次启动自动写入）

| 任务 | 场区 | 关联记录 | 初始状态 |
| --- | --- | --- | --- |
| `E3` | 东区 | EMER-0003 / RISK-0004 / TREE-0003 | 回执 `DL-EAST-E3-20261207-2100` 已于 21:00 申请、21:00:12 签收、21:02 正式派出；第一项措施未提交 |
| `E4` | 东区 | EMER-0005 / RISK-0006 / TREE-0004 | 高风险单，不在 E3 回执授权清单内 |
| `W3` | 西区 | EMER-0004 / RISK-0005 / TREE-0002 | 旧回执 `DL-WEST-W3-20261206-2100` 已于 2026-12-07 08:00 过期 |

人员：宁代班（`NING-DAIBAN`，手机 `PHONE-NING-01`，东区代办）、贺守东
（`HE-SHOUDONG`，手机 `PHONE-HE-02`，东区原值班员直接权限）、祁西
（`QI-XI`，西区旧代办）、纪西值（`JI-XIZHI`，西区原值班员）、吴调度
（`WU-DIAODU`，调度）。所有动作可传 `now`（如 `2026-12-07T21:30:05`）做确定性
演练；前端控制台默认填入场景时间。

### 接口一览（前缀 `/api/delegation`，交互文档见 `/docs`）

```text
GET  /meta                                              场区/人员/任务态势+交回指引
GET  /receipts?zone=&status=                            回执列表
POST /receipts                                          申请并签发回执
GET  /receipts/{no}                                     回执回查（含事件与受理）
POST /receipts/{no}/sign|dispatch|revoke               签收 / 正式派出 / 原班撤回
POST /verify                                            只核验权限（不受理）
POST /accept                                            开始救护核验+受理（核心仲裁）
GET  /tasks/{ref}                                       任务受理史/措施/当前经办人
GET  /tasks/{ref}/handback-guide                       交回责任指引
POST /handback                                          现场经办人交回责任
POST /tasks/{ref}/measures                              提交措施/现场准备补交
GET  /events?task_ref=&receipt_no=&limit=               审计事件流
```

### 一键核对脚本与测试

```bash
cd backend
# 1) 起一个全新场景库的后端
WORKBENCH_DB=runtime/night_scenario.sqlite3 .venv/bin/uvicorn app.main:app --port 8000
# 2) 另开终端，跑题述「两部手机」完整核对（28 项断言，含西区拒绝与重试保留）
.venv/bin/python scripts/night_delegation_scenario.py
# 3) 并发仲裁核对（撤回 + 8 个接办同时打，需另起 8001 与 runtime/race.sqlite3）
.venv/bin/python scripts/night_delegation_race.py
# 4) 自动化测试（含 12 个夜班代办用例与原有 43 个用例）
.venv/bin/python -m pytest -q
```

前端：`cd frontend && npm run dev` 后打开 `http://127.0.0.1:5173/night-delegation`，
或从侧边栏「夜班代办」进入；在「应急救护」页对 E3 行点「开始救护」也会弹出同一核验
入口。`npm run typecheck` 与 `npm run build` 均通过。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
