# Eufy 服务页产品数据

本目录是对 [Eufy Support Center](https://service.eufy.com/?ref=navimenu_9_1_copy)
公开产品目录的结构化快照，用于项目中的产品识别、页面展示和知识接入。

## 数据范围

- `full_catalog/`：242 个有效产品、全部产品详情及其关联知识正文的全量快照，
  是 TraceWeave 产品档案与知识接入的主数据集。
- `products.json`：产品分类和产品目录，保留嵌套分类路径、型号、详情页和图片 URL。
- `s1_pro.json`：`eufy S1 Pro` 扫地机器人详情及关联手册、支持文章和视频索引。
- `manifest.json`：采集时间、源页面 SHA-256、文件大小和文件 SHA-256。
- `SHA256SUMS`：可直接校验的产物哈希。

`full_catalog/` 当前包含 24 个一级分类、41 个分类节点、242 个产品、5,522 个
去重支持资源和 22,660 条产品—资料关联。3,706 个关联文章页面均已抓取，其中
3,704 篇正文非空，2 篇官网源数据正文为空。每条资源保留官网来源 URL、来源页
SHA-256、关联产品和知识类型分类依据。

产品图片作为快照正式资产存放在 `full_catalog/product_images/`，共 245 张，
覆盖 240/242 个产品。`product_images_manifest.json` 与每条 Product Profile
均记录来源 URL、相对路径、MIME、字节数、尺寸和 SHA-256。剩余 2 个产品的官网
图片字段实际指向支持站首页，已标记 `unavailable` 并保留在 `failures.json`；
前端显示明确无图状态，不使用生成图或相似产品图补位。

全量目录默认采用紧凑快照，不保留可从聚合数据或官网重新生成的逐产品、逐文章
中间缓存，也不保留与 JSON 等价的 CSV 副本。

产品档案还包含官网公开的规格参数：49 个产品共 233 条
`spec_parameters`。未公开规格的产品保留为 `null`，不进行推断补全。

根目录的 `products.json` 与 `s1_pro.json` 是轻量兼容快照。S1 Pro 详情包含 21 份下载
资料、81 条支持文章和 8 个视频；源页面的 `parameters` 当前为空。

## S1 Pro 消歧

本项目唯一接入的业务产品固定为：

| 字段 | 值 |
| --- | --- |
| 产品 | `eufy S1 Pro` 扫地机器人 |
| 型号 | `T2080` |
| Salesforce 产品 ID | `a085g00000GjKGLAA3` |
| 分类 | `RoboVac > iPath Navigation Series` |

以下同名产品必须排除：

- `Wearable Breast Pump S1 Pro`，型号 `T8D04`
- `eufy Bottle Washer S1 Pro`，型号 `T6010`

接入时不能只按 `S1 Pro` 名称模糊匹配，应同时校验产品 ID、型号和一级分类。

## 刷新

在仓库根目录执行：

```bash
make refresh-eufy-data
```

该命令只刷新轻量目录与 S1 Pro 快照。全量刷新并抓取所有有效产品关联正文：

```bash
make refresh-eufy-full-data
```

若网络采集已完成，只基于聚合数据重建知识分类、覆盖报告和校验文件：

```bash
make postprocess-eufy-full-data
```

仅校验本地图片并重试缺失图片：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --product-images-only
```

仅导出匹配产品时可使用 `--product`，例如：

```bash
python3.12 scripts/scrape_eufy_service.py \
  --product "T2080" \
  --output-dir /tmp/eufy-s1-pro
```

采集器使用 Python 标准库解析 Next.js 的 `__NEXT_DATA__`，不依赖页面 CSS 或可见
DOM 层级。官方页面结构或字段变化时会快速失败，不会静默生成缺字段数据。

## 接入建议

- 产品选择器和页面展示读取 `full_catalog/product_profiles.json`。
- 产品与文档关联读取 `full_catalog/product_resource_links.csv`。
- 比赛默认客服 RAG 只使用 872 条可见赛事 Q&A；产品与资料页面仍读取本目录的产品
  档案、图片和资源元数据，并提供官网原文链接。
- `full_catalog/articles.ndjson` 包含正文、关联产品、`knowledge_type` 及分类证据，
  但默认不进入比赛运行索引；PDF 和视频二进制仍只保留官方 URL。
- 后续离线评测或受控扩展可执行 `make import-official-knowledge`。导入器校验冻结
  文件 SHA 和 manifest 计数，按 `resource_id + source_sha256` 保留来源版本，并
  重建 published 向量索引。
- 官网正文属于 `official` 层，赛事 Q&A 属于 `competition` 层。仅对 NFKC、大小写和
  空白归一化后完全相同的正文自动去重；重复项保留审计但不参与回答检索。
- 分类和缺失字段口径读取 `full_catalog/coverage_report.json`，不得把
  `not_published` 字段补成猜测值。
- S1 Pro 轻量页面仍可读取 `s1_pro.json` 的 `product` 与 `support`。
- 完整一致性检查执行 `make test-eufy-data`。
- 轻量快照哈希校验执行
  `(cd data/reference/eufy_service && shasum -a 256 -c SHA256SUMS)`。
- 全量快照哈希校验执行
  `(cd data/reference/eufy_service/full_catalog && shasum -a 256 -c SHA256SUMS)`。
