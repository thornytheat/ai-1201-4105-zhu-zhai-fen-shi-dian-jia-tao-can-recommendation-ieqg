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
| M8 旧建议单复核 | 旧单复核与换发确认 | `/api/advice/reviews` `/api/advice/slips` `/api/advice/confirmations` | `src/meter_choice/advice_review/contracts.py` `src/meter_choice/advice_review/service.py` `src/meter_choice/advice_review/demo.py` `src/meter_choice/pipeline.py` | `tests/test_advice_review_rules.py` |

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
| REVIEW-AUTH | 借用其他经办人的单号 | 越权复核并续办 | 服务端按鉴权主体比对旧单 `handler`，不符即 403 且不落账 | `src/meter_choice/advice_review/service.py` | `tests/test_advice_review_rules.py::TestReviewAuthorization::test_borrowing_other_handlers_slip_is_forbidden` |
| REVIEW-BUDGET | 现价最高电费超出原单预算 | 超预算档位仍凭旧单续办 | 用当前流水线重估区间上界并与 `budget` 比较，超限置 `tier-budget-exceeded`、`effective_advice=null` | `src/meter_choice/advice_review/service.py` | `tests/test_advice_review_rules.py::TestBudgetGate::test_current_upper_above_budget_blocks_that_tier` |
| REVIEW-CONCURRENCY | 同一张旧单同时提交复核 | 并发产生多份生效建议单 | 复核记录按 `request_id` 幂等、账本排他锁串行，换发单按旧单确定性编号并收敛 | `src/meter_choice/advice_review/service.py` `src/meter_choice/tariff_ledger/index_storage.py` | `tests/test_advice_review_rules.py::TestConcurrency::test_concurrent_distinct_reviews_converge_on_one_reissue_slip` |
| REVIEW-VERSION | 目录换版：原档价未变、新档更省 | 误判原档调价或直接让新单生效 | 按行价格条款判定 `price_unchanged`；沿用原单直接背书，换发单须住户确认后才切换 `effective_advice` | `src/meter_choice/advice_review/service.py` | `tests/test_advice_review_rules.py::TestReissueConfirmation::test_reissue_needs_confirmation_then_becomes_effective` |
