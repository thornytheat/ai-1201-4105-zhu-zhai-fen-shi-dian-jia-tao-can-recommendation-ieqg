# 住宅分时电价套餐推荐接口与数据

特征按事件和入库时刻对齐，通过迁移规则转换旧模式，选项按费用上界、退出周期和预计差价排序。

## 请求与回复

`POST /api/tariffs/recommend` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`meter` 选择查询区，示例用 `smart`。`options.meter_daily_demand` 可加边界条件。`service_contract_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `tariff_plan` 都指向明确的行版本。业务测量字段可随记录携带 `night_share_pct`、`daily_offpeak_hours`、`demand_band_kw`、`account_review_days`。额外计算值 `flexible_load_kw` 的单位是 `kW`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 发布与查询状态

持久化采用加锁、写入临时文件并同步后原子替换的 JSON。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。

`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。

## 旧建议单复核

电费顾问带着已签发的旧建议单回到推荐入口，用同一套推荐流水线按当前发布版重估，确认这笔换签凭哪张单办理。

- `POST /api/advice/slips` 登记旧建议单（CLI：`meter_choice slip <file>`）。请求至少含 `slip_id`（单号）、`plan`（原档位）、`budget`（原单预算，元，两位小数）；可带 `row_version`、`query`、`options`、`at`、`issued_at`、`resident_id`、`price`、`estimate`。单号归属以服务端鉴权主体 `subject` 为准，请求体里的 `handler` 对非操作员无效；操作员令牌可代登记。
- `POST /api/advice/reviews` 执行复核（CLI：`meter_choice review <file>`；别名路径 `/api/advice/review`、`/api/slips/review`、`/api/tariffs/advice-review`、`/api/tariffs/review`）。请求含 `slip_id`、整数 `at`、可选 `request_id`（幂等标识，缺省由内容派生）、`action`（`review` 默认 / `continue` 沿用原单 / `reissue` 换发 / `confirm` 转确认）、可选 `options`、`query`、`plan` 与 `resident_confirmation`。
- `POST /api/advice/confirmations` 由住户确认换发单（CLI：`meter_choice confirm <file>`；别名 `/api/advice/confirm`、`/api/slips/confirm`），请求含换发单号（或旧单号）、`at` 与 `resident_confirmed: true`。

复核结果含 `state`、`release`、`slip_id`、`handler`、`current_estimate`（区间 `low/typical/high`，`high` 即按现价估出的最高电费）、`current_upper_bill`、`budget_check`（`within_budget`、`headroom`、`excess`）、`price_unchanged`、`original_terms`、`alternatives`、`reissue_option`、`pending_reissue` 与唯一的 `effective_advice`（同时给出 `effective_slip`、`effective_advice_slip`、`valid_advice` 同义键）和 `review_receipt`。

状态与处置约定：

- 调用主体不是旧单登记经办人且非操作员 → `403 slip-handler-mismatch`，不得续办；越权提交不落复核记录。
- 旧档当前最高电费 `high > budget` → `state=tier-budget-exceeded`，`effective_advice=null`，旧单置 `review-blocked`，该档位不能续办；预算与上界相等时仍可沿用。
- 旧档已从当前目录撤下或当前不可评估 → `state=plan-unavailable`。
- 预算内且未要求换发 → `state=original-slip-effective`，旧单经本次复核背书为 `effective`，按原 `price_terms`、`row_version` 与预算（谈好的条件）办理；若存在严格更省钱的当前档位，结果同时给出 `reissue_option`（含 `savings_vs_original_upper`）。
- `action=reissue` 且存在更优新档 → 生成确定性编号 `<旧单号>-R<n>` 的换发单：未携带住户确认时 `state=reissue-awaiting-confirmation`，新单 `awaiting-confirmation`，**本次有效单仍是旧单**；携带 `resident_confirmation.confirmed=true`（或随后调用确认接口）后，新单置 `effective`、旧单置 `superseded`，`state=reissue-effective` / `advice-reissue-confirmed`，`effective_advice` 切换为新单。
- 同一 `request_id` 携带不同内容、身份或目录版本重放 → `409 review-id-in-use`；相同提交在文件排他锁内幂等返回同一结果。同一张旧单的并发复核串行化，换发链只生成一张新单（不同复核标识并发也收敛到同一 `<旧单号>-R1`），任意时刻每张旧单至多一份有效建议单。
- 演练数据见 `sample_data/review_case.json`，`PYTHONPATH=src python3 -m meter_choice review-demo` 可在临时目录跑通越权拒办、预算拦截、沿用原单、换发待确认与住户确认全流程。
