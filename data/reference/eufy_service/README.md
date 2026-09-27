# Eufy 服务页产品数据

本目录是对 [Eufy Support Center](https://service.eufy.com/?ref=naviMenu#GCS_SE_008)
公开产品目录的结构化快照，用于项目中的产品识别、页面展示和知识接入。

## 数据范围

- `full_catalog/`：241 个有效产品、全部产品详情及其关联知识正文的全量快照，
  是 TraceWeave 产品档案与知识接入的主数据集。
- `products.json`：产品分类和产品目录，保留嵌套分类路径、型号、详情页和图片 URL。
- `products.csv`：与 JSON 产品列表等价的扁平表，便于检索和人工检查。
- `s1_pro.json`：`eufy S1 Pro` 扫地机器人详情及关联手册、支持文章和视频索引。
- `s1_pro.jpg`：S1 Pro 官方主图的可选本地快照，联网刷新时默认生成。
- `manifest.json`：采集时间、源页面 SHA-256、文件大小和文件 SHA-256。
- `SHA256SUMS`：可直接校验的产物哈希。

`full_catalog/` 当前包含 24 个一级分类、41 个分类节点、241 个产品、5,456 个
去重支持资源和 22,569 条产品—资料关联。3,640 个关联文章页面均已抓取，其中
3,639 篇正文非空，1 篇官网源数据正文为空。每条资源保留官网来源 URL、来源页
SHA-256、关联产品和知识类型分类依据。

根目录的 `products.*` 与 `s1_pro.*` 是轻量兼容快照。S1 Pro 详情包含 21 份下载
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

若网络采集已完成，只基于本地缓存重建知识分类、覆盖报告和校验文件：

```bash
make postprocess-eufy-full-data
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
- RAG 入库读取 `full_catalog/articles.ndjson`，其中已包含正文、关联产品、
  `knowledge_type` 及分类证据；PDF 和视频二进制仍只保留官方 URL。
- 分类和缺失字段口径读取 `full_catalog/coverage_report.json`，不得把
  `not_published` 字段补成猜测值。
- S1 Pro 轻量页面仍可读取 `s1_pro.json` 的 `product` 与 `support`。
- 若目录中有 `s1_pro.jpg`，图片展示可优先使用本地文件；否则读取 `image_urls`。
- 完整一致性检查执行 `make test-eufy-data`。
- 轻量快照哈希校验执行
  `(cd data/reference/eufy_service && shasum -a 256 -c SHA256SUMS)`。
- 全量快照哈希校验执行
  `(cd data/reference/eufy_service/full_catalog && shasum -a 256 -c SHA256SUMS)`。
