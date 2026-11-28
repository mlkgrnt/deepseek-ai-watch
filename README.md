# deepseek-ai-watch

把 `github.com/deepseek-ai` 组织下**全部仓库**的提交、发布和 tag 聚合成一个 Atom feed，供 RSS 阅读器订阅。

- 订阅地址：https://mlkgrnt.github.io/deepseek-ai-watch/feed.xml
- 无需服务器、无需 token（只读公开端点）、不消耗 GitHub API 配额
- GitHub Actions 每 15 分钟跑一次，有更新才提交

## 工作原理

`scripts/build_feed.py` 做四件事：

1. 通过 REST API 拉取组织仓库清单（排除 `awesome-*` 文档仓库和归档仓库）
2. 并发抓取每个仓库的三个公开 Atom 端点：
   - `https://github.com/deepseek-ai/{repo}/commits.atom`（默认分支最近 20 条提交）
   - `.../releases.atom`、`.../tags.atom`
3. 用 `state.json` 里记录的已见 entry id 去重，首次运行只登记不输出
4. 与已有 `docs/feed.xml` 合并、按时间倒序保留最近 300 条，写回 `docs/feed.xml`

`docs/` 由 GitHub Pages 托管（main 分支 /docs），所以 feed 的 `Content-Type` 是 `application/xml`，
不会像 `raw.githubusercontent.com` 那样返回 `text/plain` 被部分阅读器拒收。

## 已知限制

| 限制 | 说明 |
|---|---|
| 延迟非实时 | GitHub 定时任务最小 5 分钟，实际常见 5–20 分钟，高峰期可能跳过 |
| 只覆盖默认分支 | `commits.atom` 只给默认分支最近 20 条 |
| 60 天空转会停用 | 每月 1 号写一次 `.keepalive` 心跳 commit 规避 |

## 改配置

- 换监控目标：改 `scripts/build_feed.py` 里的 `ORG`
- 改排除规则：`EXCLUDE_PREFIXES`
- 改轮询频率：`.github/workflows/watch.yml` 里的 cron
- 改 feed 容量：`MAX_ENTRIES`

改完本地验证：

```bash
python scripts/build_feed.py
```

## 外部定时触发（cron-job.org）

本仓库新建后 `schedule` 长期不触发（REST `state: active`、配置全对、手动运行正常），
实测 8 小时 0 次，同账号老仓库的日更任务也漂移 0.5–4 小时。因此改用外部定时器调用 dispatch。

**1. 建 fine-grained token**

- https://github.com/settings/personal-access-tokens/new
- Resource owner：`mlkgrnt`；Repository access：Only select repositories → 本仓库
- Permissions 只给 **Actions: Read and write**，其余全部 No access
- Expiration 建议 90 天（过期后 dispatch 会返回 401，静默失效）

**2. cron-job.org 建任务**

| 项 | 值 |
|---|---|
| URL | `https://api.github.com/repos/mlkgrnt/deepseek-ai-watch/actions/workflows/watch.yml/dispatches` |
| Method | `POST` |
| Schedule | Every 15 minutes（或自定义 `8,23,38,53 * * * *`） |
| Header | `Accept: application/vnd.github+json` |
| Header | `Authorization: Bearer <TOKEN>` |
| Header | `X-GitHub-Api-Version: 2022-11-28` |
| Header | `Content-Type: application/json` |
| Body | `{"ref":"main"}` |

成功返回 **204 No Content**（无响应体）。建议在任务设置里开启记录响应，401 就是 token 过期。

**3. 说明**

工作流**只有 `workflow_dispatch` 一个触发方式**，`on.schedule` 已移除——GitHub 的定时
在该仓库实测不可用（见上文），留着只会制造偶发的重复运行。

外部触发频率：cron-job.org 每 5 分钟一次。脚本幂等，无新内容时不产生提交，
`concurrency: watch` 保证两轮不会并行。

PAT 过期或被删后，dispatch 会静默返回 401，建议同时开启 cron-job.org 的失败邮件通知。

## 本地重置

删掉 `state.json` 和 `docs/feed.xml` 再跑一次，会重新登记当前状态（不输出历史）。
