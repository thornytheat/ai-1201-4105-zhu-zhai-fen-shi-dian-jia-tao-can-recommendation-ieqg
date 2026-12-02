> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 住宅分时电价套餐推荐

居民电费咨询专员维护分时电价套餐及采样特征，生成带估费区间与特征版本的套餐建议。用合适的分时电表计量，判断居民可切换电价套餐及月费区间。

## 快速运行

在工程根目录执行以下命令。Python 使用 3.11，运行只需要标准库。

```sh
PYTHONPATH=src python3 -m meter_choice demo
PYTHONPATH=src python3 -m meter_choice seed
PYTHONPATH=src python3 -m meter_choice request sample_data/request.json
PYTHONPATH=src python3 -m unittest
```

`demo` 单次输出正常请求、增量变更、异常结果和回滚结果，使用临时目录。演示查询为 `tou`。未来和未知版本的采样被排除，选项可采用目录兜底，回执展示估费区间与误差。

容器启动后可查看服务状态及当前发布版。

```sh
docker compose up -d --build
curl -sf http://127.0.0.1:18204/healthz
curl -sf http://127.0.0.1:18204/routes
curl -sf http://127.0.0.1:18204/api/tariffs/recommend \
  -H 'Content-Type: application/json' --data-binary @sample_data/request.json
```

`seed`、`request`、`publish`、`rollback`、`health`、`routes`、`serve` 可通过 `python3 -m meter_choice --help` 查看。`--db` 指定持久化位置，默认 `var/catalog.json`。Compose 数据存放在命名卷中，重建服务容器后仍有效。支持具备 pytest 的环境直接执行 `pytest -q`。

## 旧建议单复核

电费顾问带着旧建议单回到推荐入口，复核换签凭哪张单办理。先跑自带的全情形演练（临时目录，含越权拒办、预算超限、并发唯一、换版省钱与住户确认）：

```sh
PYTHONPATH=src python3 -m meter_choice review-demo
```

也可以用 JSON 文件走完整链路（`slip` 登记旧单、`review` 复核、`confirm` 确认换发），HTTP 对应 `POST /api/advice/slips`、`/api/advice/reviews`、`/api/advice/confirmations`。规则与字段见 [接口、数据和发布约定](docs/SPEC.md) 的“旧建议单复核”一节，演练步骤见 [实际演练步骤](docs/OPERATIONS.md)。复核结果始终给出本次唯一有效的建议单 `effective_advice`：越权借用他人单号返回 403；现价最高电费超过原单预算时该档位不能续办；目录换版后原档价不变可照原条件沿用，更省钱的新档换发须经住户重新确认后才生效。

## 使用说明

- [接口、数据和发布约定](docs/SPEC.md)
- [业务模块与边界操作](docs/DEPTH.md)
- [实际演练步骤](docs/OPERATIONS.md)
- [维护时的隐私与权限约定](docs/ACCESS.md)
