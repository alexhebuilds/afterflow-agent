# Eufy Support 全量产品档案快照

> 来源：<https://service.eufy.com/>
> 采集时间：2026-10-12T15:41:42.345903+00:00
> Schema：v2

## 覆盖范围

- 首页目录有效产品：242
- 产品 sitemap URL：262
- sitemap 过期/孤儿产品 URL：20
- 成功抓取产品详情：242
- 产品详情失败：0
- 本地产品图片：245
- 有本地图片的产品：240
- 产品图片抓取失败：2
- 去重支持资源：5522
- 产品与资料关联：22660
- 已抓取文章页：3706
- 非空文章正文：3704
- 官网空正文：2
- 文章页面抓取失败：0

## 文件

- `product_profiles.json`：面向 Product Profile 的产品主表。
- `product_images/`：已解码校验的官方产品原图。
- `product_images_manifest.json`：图片来源、路径、尺寸、字节数与 SHA-256 清单。
- `categories.json`：分类树扁平节点。
- `resources.json`：去重后的手册、FAQ/文章、视频索引及关联产品。
- `product_resource_links.csv`：产品与资料的多对多关系。
- `articles.ndjson`：含知识类型、关联产品、正文和逐文章来源校验。
- `coverage_report.json` / `coverage_report.md`：分类统计与字段覆盖率。
- 默认使用紧凑快照，不保留可由聚合数据或官网重新生成的逐页来源缓存；需要断点缓存时使用 `--retain-source-cache`。
- `sitemap_audit.json`：目录与 sitemap 差异，避免把空详情页算作有效产品。
- `failures.json`：逐 URL 失败审计。
- `manifest.json`、`SHA256SUMS`：采集参数、计数与产物 SHA-256。

## 字段边界

官网当前公开产品目录稳定提供产品 ID、名称、PN、分类和图片；产品详情提供下载、
FAQ、视频和少量参数。未公开的产品简介、SN 位置、包装盒清单、配件兼容关系及逐型号
质保规则均保留为 `null` / `not_published`，不从标题猜测。

`knowledge_type_provenance=source_metadata` 表示官网记录类型或数据分类提供直接依据；
`inferred` 表示按标题或资源类型规则推断，规则证据保存在
`knowledge_type_evidence`。

刷新索引：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py
```

继续抓取所有有效产品关联的文章正文：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --include-article-content
```

仅校验本地图片并重试缺失图片：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --product-images-only
```

仅使用现有聚合数据重建知识分类、覆盖报告和校验文件：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --postprocess-only
```

校验：

```bash
(cd data/reference/eufy_service/full_catalog && shasum -a 256 -c SHA256SUMS)
backend/.venv/bin/python scripts/validate_eufy_full_catalog.py
```
