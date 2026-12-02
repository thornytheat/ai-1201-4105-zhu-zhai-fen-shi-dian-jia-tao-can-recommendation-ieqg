# 住宅分时电价套餐推荐业务模块和回归

- 领域为 AI/ML - 搜索与推荐。
- 居民电费咨询专员由分时电价套餐及采样特征生成带估费区间与特征版本的套餐建议。
- 状态路径为 套餐版 → 计量资格 → 特征版本与事件时刻 → 估费与兜底建议。

## 功能模块

| 模块 | 工作内容 | 入口 | 核心文件 | 测试 |
| --- | --- | --- | --- | --- |
| M1 电价版本簿 | 电价版本簿 | `/api/tariffs/recommend` | `src/meter_choice/tariff_ledger/contracts.py` `src/meter_choice/tariff_ledger/index_storage.py` `src/meter_choice/tariff_ledger/service.py` | `tests/test_tariff_ledger.py` |
| M2 用电条件 | 用电条件 | `/api/tariffs/recommend` | `src/meter_choice/load_requirements/contracts.py` `src/meter_choice/load_requirements/formulation.py` `src/meter_choice/load_requirements/service.py` | `tests/test_load_requirements.py` |
| M3 计量套餐召回 | 计量套餐召回 | `/api/tariffs/recommend` | `src/meter_choice/meter_offer_index/contracts.py` `src/meter_choice/meter_offer_index/matching.py` `src/meter_choice/meter_offer_index/service.py` | `tests/test_meter_offer_index.py` |
| M4 套餐适用校验 | 套餐适用校验 | `/api/tariffs/recommend` | `src/meter_choice/service_qualification/contracts.py` `src/meter_choice/service_qualification/conditions.py` `src/meter_choice/service_qualification/service.py` | `tests/test_service_qualification.py` |
| M5 分时段特征 | 分时段特征 | `/api/tariffs/recommend` | `src/meter_choice/interval_usage/contracts.py` `src/meter_choice/interval_usage/observations.py` `src/meter_choice/interval_usage/service.py` | `tests/test_interval_usage.py` |
| M6 费用与锁定期比较 | 费用与锁定期比较 | `/api/tariffs/recommend` | `src/meter_choice/cost_frontier/contracts.py` `src/meter_choice/cost_frontier/selection.py` `src/meter_choice/cost_frontier/service.py` | `tests/test_cost_frontier.py` |
| M7 估算建议 | 估算建议 | `/api/tariffs/recommend` | `src/meter_choice/household_advice/contracts.py` `src/meter_choice/household_advice/receipt.py` `src/meter_choice/household_advice/service.py` | `tests/test_household_advice.py` |

## 边界条件与证据

| 类型 | 触发 | 影响 | 处理 | 处理位置 | 测试 |
| --- | --- | --- | --- | --- | --- |
| TRAP-54 | 发布版本与倒排错配 | 变更后历史版误用新倒排 | 按历史版本读取索引并验证回滚 | `src/meter_choice/tariff_ledger/index_storage.py` | `tests/test_tariff_ledger.py::TestReleaseLedger::test_release_restores_previous_postings` |
| TRAP-45 | Unicode 展开偏移 | 用归一化字符位置切原文 | 保留原始字符区间 | `src/meter_choice/load_requirements/formulation.py` | `tests/test_load_requirements.py::TestQueryIntake::test_offsets_point_back_to_original_input` |
| TRAP-53 | 批次内输入顺序变化 | 同一个检索被同批其他记录影响 | 按独立查询评分并确定性打破并列 | `src/meter_choice/meter_offer_index/matching.py` | `tests/test_meter_offer_index.py::TestRetrieval::test_permuting_visible_records_keeps_same_order` |
| TRAP-44 | 异常行污染候选 | 无效时钟越过资格筛选 | 逐条掩码和记录原因 | `src/meter_choice/service_qualification/conditions.py` | `tests/test_service_qualification.py::TestEligibility::test_malformed_dates_are_masked_independently` |
| TRAP-42 | 观察数据发生在请求以后 | 未来记录抬高线上值 | 观测和接收时间同时对齐 | `src/meter_choice/interval_usage/observations.py` | `tests/test_interval_usage.py::TestOperationalSignals::test_invalid_source_clock_is_excluded` |
| TRAP-32 | 无效排序数值 | NaN 破坏顺序和 JSON | 在排序前拦截非有限值 | `src/meter_choice/cost_frontier/selection.py` | `tests/test_cost_frontier.py::TestLiveSelection::test_irrelevant_numeric_outlier_does_not_propagate` |
| TRAP-19 | 异常发布中的业务前置条件 | 按正常流程继续下发项目 | 输出领域兜底或对应经核验的备用估算 | `src/meter_choice/household_advice/receipt.py` | `tests/test_household_advice.py::TestIssuedResult::test_malformed_input_yields_an_auditable_fallback` |
