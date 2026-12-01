# deepseek-ai-watch

把 `github.com/deepseek-ai` 组织下**全部仓库**的提交、发布和 tag 聚合成一个 Atom feed，供 RSS 阅读器订阅。

- 订阅地址（全部仓库）：https://mlkgrnt.github.io/deepseek-ai-watch/feed.xml
- 仅 dsh 相关仓库（`deepseek-harness` 与 `dsh-*`）：https://mlkgrnt.github.io/deepseek-ai-watch/feed-dsh.xml
- 不含 dsh 相关仓库（模型与基建）：https://mlkgrnt.github.io/deepseek-ai-watch/feed-rest.xml
- 抓取只读公开端点，不需要 token、不消耗 GitHub API 配额
- 由 GitHub Actions 执行，cron-job.org 每 5 分钟触发一次，有更新才提交

## 工作原理

`scripts/build_feed.py` 做四件事：

1. 通过 REST API 拉取组织仓库清单（排除 `awesome-*` 文档仓库和归档仓库）
2. 并发抓取每个仓库的三个公开 Atom 端点：
   - `https://github.com/deepseek-ai/{repo}/commits.atom`（默认分支最近 20 条提交）
   - `.../releases.atom`、`.../tags.atom`
3. 用 `state.json` 里记录的已见 entry id 去重，首次运行只登记不输出
4. 与已有 `docs/feed.xml` 合并、按时间倒序保留最近 300 条，写回 `docs/feed.xml`

三份 feed 用同一份数据派生：

| 文件 | 内容 |
|---|---|
| `feed.xml` | 全部仓库 |
| `feed-dsh.xml` | `deepseek-harness` + 所有 `dsh-*` 仓库 |
| `feed-rest.xml` | 以上之外的所有仓库 |

dsh 相关仓库既可能发在主仓 `deepseek-harness`，也可能以 `dsh-` 前缀单独开仓
（如 `dsh-libreoffice-kit`、`dsh-superagent-prototype`），所以按前缀判定，不只匹配仓库全名。

`deepseek-harness` 的提交频率远高于其他仓库（几小时能有二十来条），如果子集直接从
主 feed 截断后的 300 条里筛，其余仓库会被挤出保留窗口。所以每份 feed 各自维护自己的
300 条，渲染前取三者并集。

`docs/` 由 GitHub Pages 托管（main 分支 /docs），所以 feed 的 `Content-Type` 是 `application/xml`，
不会像 `raw.githubusercontent.com` 那样返回 `text/plain` 被部分阅读器拒收。

## 为什么不用 `on.schedule`

本仓库早期用 `on.schedule`，实测：建仓后 8 小时里 11 个 cron 槽位 **0 次触发**，
期间 `workflow_dispatch` 手动运行每次都成功；同账号老仓库的日更任务漂移 0.5–4 小时。
换过 cron 分钟、禁用再启用、改名重建仓库，均无效。

结论是 GitHub 侧的调度队列不保证送达，且失败完全静默（没有失败运行、没有通知）。
因此工作流只保留 `workflow_dispatch`，定时交给外部服务触发。

## 部署到自己的账号

**1. 建仓库并开启 Pages**

把本仓库内容推到你自己的 `<owner>/<repo>`，然后在 Settings → Pages 选
`main` 分支 / `docs` 目录。订阅地址变成 `https://<owner>.github.io/<repo>/feed.xml`。

**2. 建 fine-grained token**

打开 https://github.com/settings/personal-access-tokens/new

| 字段 | 值 |
|---|---|
| Resource owner | `<owner>` |
| Repository access | Only select repositories → `<repo>` |
| Permissions | 只给 **Actions: Read and write**，其余全部 No access |
| Expiration | 按需；过期后 dispatch 会返回 401 且静默失效 |

**3. cron-job.org 建任务**

| 项 | 值 |
|---|---|
| URL | `https://api.github.com/repos/<owner>/<repo>/actions/workflows/watch.yml/dispatches` |
| Method | `POST` |
| Schedule | 每 5 分钟（或自定义 `8,23,38,53 * * * *`） |
| Header | `Accept: application/vnd.github+json` |
| Header | `Authorization: Bearer <TOKEN>` |
| Header | `X-GitHub-Api-Version: 2022-11-28` |
| Header | `Content-Type: application/json` |
| Body | `{"ref":"main"}` |

成功返回 **204 No Content**（无响应体）。建议在任务里开启记录响应和失败邮件通知：
401 表示 token 失效，`{"ref":"main"}` 写错会是 422，仓库名或文件名写错是 404。

> 换到自己账号时，仓库里还有三处硬编码的地址需要一起改：
> `.github/workflows/watch.yml` 的 `FEED_PUBLIC_URL`、
> `docs/index.html` 里显示的订阅地址和「源码」链接。

## 已知限制

| 限制 | 说明 |
|---|---|
| 依赖外部定时器 | 只有一个触发源，cron-job.org 故障或 token 失效会导致停更且不报错 |
| 延迟 | 5 分钟轮询 + 单轮执行 30–60 秒，最坏约 6 分钟才进 feed |
| 只覆盖默认分支 | `commits.atom` 只给默认分支最近 20 条 |
| 抓取量 | 每轮 132 个请求（44 仓库 × 3），5 分钟频率下约 3.8 万次/天 |

## 改配置

- 换监控目标：改 `scripts/build_feed.py` 里的 `ORG`
- 改排除规则：`EXCLUDE_PREFIXES`
- 改 feed 容量：`MAX_ENTRIES`
- 改触发频率：改 cron-job.org 任务的时间表，不用动仓库

改完本地验证：

```bash
python scripts/build_feed.py
```

## 本地重置

删掉 `state.json` 和 `docs/` 下的三个 feed 再跑一次，会重新登记当前状态（不输出历史）。
