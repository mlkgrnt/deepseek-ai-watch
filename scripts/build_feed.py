#!/usr/bin/env python3
"""聚合 deepseek-ai 组织下所有仓库的更新，产出一个 Atom feed。

数据来源全部是 github.com 的公开 Atom 端点（不消耗 API 配额）：
  https://github.com/{org}/{repo}/commits.atom   默认分支最近提交
  https://github.com/{org}/{repo}/releases.atom  最近发布
  https://github.com/{org}/{repo}/tags.atom      最近打 tag
仓库清单通过 REST API 获取（有 GITHUB_TOKEN 时 1000 次/小时，够用）。

去重靠 state.json 里记录的已见 entry id；feed 历史从已有 docs/feed.xml 里继承。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

ORG = "deepseek-ai"
DSH_REPO = "deepseek-harness"
DSH_PREFIX = "dsh-"
EXCLUDE_PREFIXES = ("awesome-",)
MAX_ENTRIES = 300
SEEN_CAP = 40
WORKERS = 8

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
STATE_FILE = ROOT / "state.json"
FEED_FILE = DOCS / "feed.xml"

ATOM = "{http://www.w3.org/2005/Atom}"
FEED_TITLE = f"{ORG} 全仓库更新"
FEED_LINK = f"https://github.com/{ORG}"
FEED_ID = f"urn:deepseek-ai-watch:{ORG}"
PAGES_URL = os.environ.get("FEED_PUBLIC_URL", "").strip()

KINDS = ("commit", "release", "tag")
KIND_TITLE = {"commit": "提交", "release": "发布", "tag": "Tag", "new-repo": "新仓库"}


def fetch(url, token=None, retries=3):
    """返回响应体 bytes；404 返回 None；其他失败重试后返回 None。"""
    headers = {
        "User-Agent": "deepseek-ai-watch/1.0 (+https://github.com/mlkgrnt)",
        "Accept": "application/atom+xml,application/json;q=0.9,*/*;q=0.8",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (403, 429):
                time.sleep(5 * (attempt + 1))
                continue
            print(f"  ! HTTP {exc.code} {url}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001
            print(f"  ! {type(exc).__name__} {url}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return None


def list_repos(token):
    repos, page = [], 1
    while page <= 5:
        raw = fetch(
            f"https://api.github.com/orgs/{ORG}/repos?per_page=100&page={page}&sort=updated",
            token,
        )
        if not raw:
            break
        batch = json.loads(raw)
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    if not repos:
        print("!! 仓库列表拉取失败", file=sys.stderr)
        sys.exit(1)
    names = [r["name"] for r in repos if not r.get("archived")]
    return sorted(n for n in names if not n.startswith(EXCLUDE_PREFIXES))


def parse_atom(raw, repo, kind):
    """把 GitHub 的 Atom 解析成内部 entry 列表（只取最新一批）。"""
    out = []
    if not raw:
        return out
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        print(f"  ! XML 解析失败 {repo}/{kind}: {exc}", file=sys.stderr)
        return out
    for e in root.findall(f"{ATOM}entry"):
        gid = (e.findtext(f"{ATOM}id") or "").strip()
        if not gid:
            continue
        link = ""
        for ln in e.findall(f"{ATOM}link"):
            if ln.get("rel") in (None, "alternate"):
                link = ln.get("href") or ""
                break
        author = (e.findtext(f"{ATOM}author/{ATOM}name") or "").strip()
        content = e.findtext(f"{ATOM}content") or ""
        out.append(
            {
                "key": gid,
                "raw_id": gid,
                "repo": repo,
                "kind": kind,
                "title": " ".join((e.findtext(f"{ATOM}title") or "").split()) or "(无标题)",
                "link": link,
                "updated": (e.findtext(f"{ATOM}updated") or "").strip(),
                "author": author,
                "content": content.strip(),
                "raw_id": gid,
            }
        )
    return out


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text("utf-8"))
        except json.JSONDecodeError:
            pass
    return {"version": 1, "initialized": False, "repos": [], "seen": {}}


def save_state(state):
    state["seen"] = {
        repo: {kind: ids[-SEEN_CAP:] for kind, ids in kinds.items() if ids}
        for repo, kinds in state["seen"].items()
        if any(kinds.values())
    }
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), "utf-8"
    )


def load_existing_entries(path=None):
    path = path or FEED_FILE
    if not path.exists():
        return []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return []
    keep = []
    for e in root.findall(f"{ATOM}entry"):
        cats = [c.get("term") for c in e.findall(f"{ATOM}category")]
        repo = next((c for c in cats if c not in KIND_TITLE), "")
        kind = next((c for c in cats if c in KIND_TITLE), "commit")
        link = ""
        for ln in e.findall(f"{ATOM}link"):
            if ln.get("rel") in (None, "alternate"):
                link = ln.get("href") or ""
                break
        full_id = (e.findtext(f"{ATOM}id") or "").strip()
        prefix = f"urn:deepseek-ai-watch:{repo}:{kind}:"
        raw_id = full_id[len(prefix):] if full_id.startswith(prefix) else full_id
        keep.append(
            {
                "key": raw_id,
                "raw_id": raw_id,
                "repo": repo,
                "kind": kind,
                "title": strip_title_prefix(e.findtext(f"{ATOM}title") or "", repo),
                "link": link,
                "updated": e.findtext(f"{ATOM}updated") or "",
                "author": (e.findtext(f"{ATOM}author/{ATOM}name") or "").strip(),
                "content": e.findtext(f"{ATOM}content") or "",
            }
        )
    return keep


def load_all_entries():
    """三份 feed 各自维护窗口，取并集，避免高频仓库把其他仓库挤出保留区间。"""
    merged = {}
    for path in (FEED_FILE, DOCS / "feed-dsh.xml", DOCS / "feed-rest.xml"):
        for entry in load_existing_entries(path):
            merged.setdefault(mkkey(entry), entry)
    return list(merged.values())


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mkkey(entry):
    return f"{entry['repo']}|{entry['kind']}|{entry.get('raw_id') or entry['key']}"


def display_title(entry):
    """合并 feed 里必须带仓库名，否则看不出是哪个仓库的动作。"""
    if entry["kind"] == "new-repo" or entry["repo"] == "system":
        return entry["title"]
    return f'[{entry["repo"]}] {entry["title"]}'


def strip_title_prefix(title, repo):
    prefix = f"[{repo}] "
    return title[len(prefix):] if title.startswith(prefix) else title


def iso_to_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return datetime(1970, 1, 1)


def entry_id(entry):
    suffix = entry.get("raw_id") or entry["key"]
    return f"urn:deepseek-ai-watch:{entry['repo']}:{entry['kind']}:{suffix}"


def entry_xml(entry):
    cats = (
        f'    <category term="{escape(entry["repo"])}"/>\n'
        f'    <category term="{entry["kind"]}"/>\n'
    )
    author = (
        f"    <author><name>{escape(entry['author'])}</name></author>\n"
        if entry.get("author")
        else ""
    )
    body = entry.get("content") or (
        f'<p><a href="{escape(entry["link"])}">{escape(entry["title"])}</a></p>'
    )
    return (
        "  <entry>\n"
        f"    <id>{escape(entry_id(entry))}</id>\n"
        f'    <title>{escape(display_title(entry))}</title>\n'
        f'    <link rel="alternate" type="text/html" href="{escape(entry["link"])}"/>\n'
        f"    <updated>{escape(entry['updated'])}</updated>\n"
        f"    <published>{escape(entry['updated'])}</published>\n"
        f"{author}{cats}"
        f'    <content type="html">{escape(body)}</content>\n'
        "  </entry>\n"
    )


def write_feed(
    entries,
    repo_count,
    path=None,
    feed_id=FEED_ID,
    title=FEED_TITLE,
    subtitle=None,
    self_url=None,
    limit=MAX_ENTRIES,
):
    # 默认值在调用时解析，别用模块常量做默认参数（会被 import 时钉死，测试也改不动）
    path = path or FEED_FILE
    self_url = PAGES_URL if self_url is None else self_url
    now = now_iso()
    entries = sorted(
        entries,
        key=lambda e: (iso_to_dt(e["updated"]), e.get("raw_id") or e["key"]),
        reverse=True,
    )[:limit]
    # feed 级 updated 取最新条目时间，避免无更新时每轮都改写文件产生空提交
    feed_updated = entries[0]["updated"] if entries else now
    subtitle = subtitle or f"github.com/{ORG} 全部 {repo_count} 个仓库的提交、发布与 tag"
    head = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">\n'
        f"  <id>{feed_id}</id>\n"
        f"  <title>{escape(title)}</title>\n"
        f"  <subtitle>{escape(subtitle)}</subtitle>\n"
        f'  <link rel="alternate" type="text/html" href="{FEED_LINK}"/>\n'
    )
    if self_url:
        head += f'  <link rel="self" type="application/atom+xml" href="{self_url}"/>\n'
    head += (
        f"  <updated>{feed_updated}</updated>\n"
        f"  <author><name>{ORG} watch</name></author>\n"
        f"  <generator uri=\"https://github.com/mlkgrnt/deepseek-ai-watch\">deepseek-ai-watch</generator>\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(head + "".join(entry_xml(e) for e in entries) + "</feed>\n", "utf-8")
    return entries


def sibling_url(filename):
    """由主 feed 的公开地址推导子集 feed 的地址。"""
    if not PAGES_URL:
        return ""
    return PAGES_URL.rsplit("/", 1)[0] + "/" + filename


def is_dsh(repo):
    """dsh 相关仓库既可能是主仓，也可能是以 dsh- 开头单独发的子项目。"""
    return repo == DSH_REPO or repo.startswith(DSH_PREFIX)


def write_subset_feeds(entries, repo_count):
    """同一份数据派生出两个子集：只看 dsh、以及除 dsh 之外。"""
    dsh = [e for e in entries if is_dsh(e["repo"])]
    rest = [e for e in entries if e["repo"] != "system" and not is_dsh(e["repo"])]
    write_feed(
        dsh,
        repo_count,
        path=DOCS / "feed-dsh.xml",
        feed_id=f"{FEED_ID}:dsh",
        title=f"{DSH_REPO} / {DSH_PREFIX}* 更新",
        subtitle=f"github.com/{ORG} 下 {DSH_REPO} 与 {DSH_PREFIX}* 仓库的提交、发布与 tag",
        self_url=sibling_url("feed-dsh.xml"),
    )
    write_feed(
        rest,
        repo_count,
        path=DOCS / "feed-rest.xml",
        feed_id=f"{FEED_ID}:rest",
        title=f"{ORG} 更新（不含 dsh 相关仓库）",
        subtitle=f"github.com/{ORG} 除 {DSH_REPO} 与 {DSH_PREFIX}* 外全部仓库的提交、发布与 tag",
        self_url=sibling_url("feed-rest.xml"),
    )
    print(f"子集 feed：dsh {len(dsh)} 条，其余 {len(rest)} 条")


def fetch_one(task):
    repo, kind = task
    url = (
        f"https://github.com/{ORG}/{repo}/commits.atom"
        if kind == "commit"
        else f"https://github.com/{ORG}/{repo}/{kind}s.atom"
    )
    return repo, kind, parse_atom(fetch(url), repo, kind)


def main():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    state = load_state()
    repos = list_repos(token)
    print(f"仓库 {len(repos)} 个")

    seen = state.setdefault("seen", {})
    known = set(state.get("repos") or [])
    first_run = not state.get("initialized")

    new_entries = []
    tasks = [(repo, kind) for repo in repos for kind in KINDS]
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for repo, kind, entries in pool.map(fetch_one, tasks):
            bucket = seen.setdefault(repo, {k: [] for k in KINDS})
            # 新出现的仓库只登记状态、不吐历史提交，避免一上来刷屏
            is_new_repo = repo not in known
            for entry in entries:
                if entry["key"] in bucket.setdefault(kind, []):
                    continue
                bucket[kind].append(entry["key"])
                if not is_new_repo:
                    new_entries.append(entry)
            done += 1
            if done % 20 == 0:
                print(f"  {done}/{len(tasks)}")

    for repo in repos:
        if known and repo not in known:
            stamp = now_iso()
            new_entries.append(
                {
                    "key": f"new-repo:{repo}",
                    "raw_id": f"new-repo:{repo}",
                    "repo": repo,
                    "kind": "new-repo",
                    "title": f"新仓库上线：{repo}",
                    "link": f"https://github.com/{ORG}/{repo}",
                    "updated": stamp,
                    "author": ORG,
                    "content": f'<p>{ORG} 新建了仓库 <a href="https://github.com/{ORG}/{repo}">{escape(repo)}</a></p>',
                }
            )

    state["repos"] = repos
    state["initialized"] = True

    if first_run:
        print(f"首次运行：登记 {len(new_entries)} 条历史记录，不写入 feed")
        stamp = now_iso()
        new_entries = [
            {
                "key": f"bootstrap:{stamp}",
                "raw_id": f"bootstrap:{stamp}",
                "repo": "system",
                "kind": "new-repo",
                "title": f"监控已启动，覆盖 {len(repos)} 个仓库",
                "link": f"https://github.com/{ORG}",
                "updated": stamp,
                "author": "deepseek-ai-watch",
                "content": f"<p>已登记 {len(repos)} 个仓库的当前状态，后续更新将出现在此 feed。</p>",
            }
        ]
        save_state(state)
        entries = write_feed(new_entries, len(repos))
        write_subset_feeds(new_entries, len(repos))
        print(f"feed 写入 {len(entries)} 条")
        return

    save_state(state)
    merged = {mkkey(e): e for e in load_all_entries()}
    for entry in new_entries:
        merged.setdefault(mkkey(entry), entry)
    all_entries = list(merged.values())
    entries = write_feed(all_entries, len(repos))
    write_subset_feeds(all_entries, len(repos))
    print(f"新增 {len(new_entries)} 条，feed 共 {len(entries)} 条")


if __name__ == "__main__":
    main()
