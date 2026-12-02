# 住宅分时电价套餐推荐运行演练

当居民电费咨询专员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m meter_choice demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `tou`。未来和未知版本的采样被排除，选项可采用目录兜底，回执展示估费区间与误差。

随后启动容器并调用 `/api/tariffs/recommend`。用样例请求确认当前版本和 `tariff_plan`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `estimate-issued`。样例事故后预期状态为 `estimate-issued`，恢复请求预期为 `estimate-issued`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。

## 旧建议单复核演练

用复核样例包在临时目录跑通完整业务情形，无需启动服务：

```sh
PYTHONPATH=src python3 -m meter_choice review-demo
```

输出依次给出：林顾问沿用原单 `ADV-LIN-001`（`original-slip-effective`，现价上界 13.92 ≤ 预算 20.00，原档价格未变）；陈顾问借用林的单号被 `slip-handler-mismatch`（403）拒绝；预算 13.00 的旧单因现价上界 13.92 触发 `tier-budget-exceeded`；换版新增更省钱的 `night-owl-saver`（上界 8.96），换发先生成 `ADV-LIN-001-R1` 并处于 `reissue-awaiting-confirmation`，此时本次有效单仍是旧单；陈顾问确认他人换发单同样被 403；林顾问提交住户确认后 `ADV-LIN-001-R1` 生效、旧单置 `superseded`。

手工走 HTTP 时，先用读者令牌（`SERVICE_ACCOUNTS` 中 `subject` 为经办人）登记旧单，再调用 `/api/advice/reviews`；换发后用 `/api/advice/confirmations` 携带 `resident_confirmed: true` 完成住户重新确认。并发复核必须使用相同 `request_id` 做幂等重试；不同 `request_id` 的并发提交由账本锁收敛到同一张换发单。
