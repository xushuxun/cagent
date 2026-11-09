# 上市公司公告数据存储设计

## 目标与范围

用本地目录和 JSON 模拟 lakehouse：目录是分区，`index.json` 同时保存公告数据和查询索引。当前设计巨潮资讯（cninfo），目录结构兼容其他市场。

- 公告元数据只保存一份，多次抓取按公告 ID 合并。
- 每次抓取保留实际 HTTP 请求参数，支持按这些参数重新查询本地公告列表。
- PDF 下载与公告检索解耦：检索成功即可写入公告，未下载的 PDF 也保留元数据。

数据来源：

- [披露易](https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh)
- [巨潮资讯](https://www.cninfo.com.cn/new/index)

## 目录布局

```text
lakehouse/
└── cn/                         # market
    └── 600519/                 # secCode，保留前导零，不使用股票名
        ├── index.json          # 该股票的公告表和请求索引
        └── 2024-04-03_*.pdf    # 可选的公告原文
```

路径为 `{root}/{market}/{secCode}/index.json`。`market=cn` 表示巨潮 A 股；股票代码只作为分区键，不参与请求条件匹配。

## index.json

顶层结构：

```json
{
  "schemaVersion": 1,
  "source": "cninfo",
  "market": "cn",
  "secCode": "600519",
  "secName": "贵州茅台",
  "updatedAt": "2026-11-10T10:00:00+08:00",
  "announcements": [],
  "queries": []
}
```

### announcements：公告表

每条公告使用 cninfo 的 `announcementId` 作为唯一键；同一公告被不同请求命中时不重复存储。

```json
{
  "announcementId": "1220000000",
  "secCode": "600519",
  "secName": "贵州茅台",
  "title": "2023年年度报告",
  "announcementDate": "2024-04-03",
  "adjunctUrl": "finalpage/2024-04-03/1220000000.PDF",
  "adjunctType": "PDF",
  "adjunctSize": 10240,
  "pdfUrl": "https://static.cninfo.com.cn/finalpage/2024-04-03/1220000000.PDF",
  "localFile": "2024-04-03_1220000000.PDF",
  "raw": {
    "announcementId": 1220000000,
    "orgId": "gssh0600519"
  }
}
```

- 顶层保留查询和下游处理常用的归一化字段；`raw` 保存 cninfo 返回的该条原始对象，避免丢失新增字段。
- `localFile` 只存相对当前股票目录的文件名；未下载时为 `null`。
- 标题移除搜索高亮标签，时间戳转为 ISO 日期；原始值仍在 `raw` 中。
- 再次抓取到同一 ID 时更新元数据，但不覆盖本地扩展字段，也不因远端消失而删除本地公告或 PDF。
- `announcements` 始终按 `announcementDate` 升序排列；日期相同时按 `announcementId` 升序，日期为空的公告排在最后。

### 抓取后的合并保存

每次从 cninfo 获取公告列表后，无论是否下载 PDF，都立即合并保存对应股票的 `index.json`：

1. 读取现有 `index.json`；不存在时按本设计初始化。
2. 以 `announcementId` 为键，将本次公告合并进 `announcements`。已有公告保留本地扩展字段，本次新增的缺失公告追加进去，已有公告不重复添加。
3. 更新对应 `queries` 分页快照及其 `announcementIds`，建立请求参数与公告的关联。
4. 将全部公告按上述规则重新排序，更新 `updatedAt`，然后原子写入 `index.json`。

合并是增量操作：远端本次未返回的公告仍保留，旧索引中的 PDF 文件路径也不丢失。缺少数值型或字符串型 `announcementId` 时不得静默按标题去重，应保留原始公告并以 `adjunctUrl` 作为备用唯一键。

### queries：请求索引

一个 `queries` 元素表示一组业务参数，分页信息放在 `pages` 中。参数应与发往 cninfo 的 form payload 一致，不把业务参数改写成 `kind` 等内部概念。

```json
{
  "queryKey": "sha256:8f0c...",
  "params": {
    "column": "szse",
    "tabName": "fulltext",
    "plate": "",
    "stock": "600519,gssh0600519",
    "searchkey": "",
    "secid": "",
    "category": "category_ndbg_szsh",
    "trade": "",
    "seDate": "2020-01-01~2026-11-10",
    "sortName": "",
    "sortType": "",
    "isHLtitle": "true"
  },
  "pages": [
    {
      "pageNum": 1,
      "pageSize": 30,
      "fetchedAt": "2026-11-10T10:00:00+08:00",
      "totalRecordNum": 5,
      "totalPages": 1,
      "announcementIds": ["1220000000"]
    }
  ]
}
```

`queryKey` 由 `params` 的规范化 JSON 计算 SHA-256：按字段名排序，值统一为字符串，不包含分页字段和请求时间。它只是索引键，查询匹配仍以 `params` 为准。

- `pageNum`、`pageSize` 不属于 `params`，避免同一查询的每页产生不同索引。
- 重抓相同 `params + pageNum + pageSize` 时替换该页快照；新页追加，已有公告按 ID 合并。
- 抓取中途失败时，只提交已成功获取的页；下次从缺失页续抓。单页记录必须完整写入后才能出现在 `queries` 中。
- `queries` 保留不同日期区间、分类和关键词的抓取历史，不把它们合并为一个无法还原来源的列表。

## 按 HTTP 参数查询

调用方传入原始 HTTP 参数的子集，例如：

```json
{
  "stock": "600519,gssh0600519",
  "category": "category_ndbg_szsh",
  "seDate": "2020-01-01~2026-11-10"
}
```

匹配规则：

1. 只比较调用方提供的字段，未提供的字段视为通配；值与保存的请求参数精确相等，空字符串也是明确条件。
2. 默认忽略 `pageNum`、`pageSize`，返回该查询所有已抓取页的并集；显式传分页字段时只返回对应页。
3. 一个请求可匹配多条 `queries`，按 `announcementId` 去重后返回完整公告对象。
4. 结果默认按 `announcementDate` 降序、`announcementId` 降序排列，分页在合并结果后进行。
5. 本地查询不访问网络，也不做标题过滤、年报去重等下游筛选；这些规则作用于查询结果，不改变存储。

因此既能复现某次请求的公告集合，也能只用 `category` 或 `searchkey` 等字段做本地筛选。`seDate` 第一版按原始字符串精确匹配，不隐式实现日期区间重叠查询。

## 写入与一致性

- 每次只写一个股票的 `index.json`：先写同目录临时文件，flush/fsync 后原子 rename；PDF 同样原子写入。
- 单进程内完成一次“合并公告、替换页快照、更新 `updatedAt`”事务；跨股票目录不承诺事务。
- 同一股票目录不允许多个写进程并发，使用目录级文件锁；读者读到旧版或新版完整 JSON，不读半成品。
- PDF 下载失败不回滚已保存的公告和请求索引；下载状态只通过 `localFile` 是否存在表达。
