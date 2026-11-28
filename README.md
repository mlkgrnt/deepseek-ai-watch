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

## 本地重置

删掉 `state.json` 和 `docs/feed.xml` 再跑一次，会重新登记当前状态（不输出历史）。
