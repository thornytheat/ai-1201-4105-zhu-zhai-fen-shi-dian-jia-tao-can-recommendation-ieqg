# 住宅分时电价套餐推荐运行演练

当居民电费咨询专员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m meter_choice demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `tou`。未来和未知版本的采样被排除，选项可采用目录兜底，回执展示估费区间与误差。

随后启动容器并调用 `/api/tariffs/recommend`。用样例请求确认当前版本和 `tariff_plan`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `estimate-issued`。样例事故后预期状态为 `estimate-issued`，恢复请求预期为 `estimate-issued`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。
