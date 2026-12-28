#!/usr/bin/env python3
"""Refresh the dynamic blocks of README.md from the GitHub REST API.

Each dynamic block is delimited by HTML comments:

    <!-- name:start -->
    ...
    <!-- name:end -->

Blocks handled here:
  stats-summary           one-line bilingual stats (join date + public project count)
  public-repos            markdown table of public repositories
  recent-public-activity  list of the most recently pushed repositories
  recent-stars            list of the most recently starred repositories

Run it by hand:
    GITHUB_TOKEN=... python scripts/update_readme.py [--dry-run]

In CI it runs from .github/workflows/update-readme.yml with the
workflow's built-in GITHUB_TOKEN, then commits README.md if it changed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

API = "https://api.github.com"
MONTHS_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
MAX_TABLE_ROWS = 10
MAX_ACTIVITY = 5
MAX_STARS = 5


def gh(path: str, token: str, user: str):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"{user}-readme-updater",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(API + path, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def one_line(text: str | None, limit: int = 110) -> str:
    """Collapse whitespace and clip to ~limit chars, cutting at a natural break."""
    if not text:
        return ""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    pos = max(head.rfind(ch) for ch in "。！？；，、,.!?; ")
    if pos >= limit * 0.55:
        head = head[:pos]
    return head.rstrip(" ,.;:，。；：、") + "…"


def short_date(iso: str | None) -> str:
    return iso[:10] if iso else ""


def build_stats_summary(profile: dict, projects: list[dict]) -> str:
    created = datetime.strptime(profile["created_at"], "%Y-%m-%dT%H:%M:%SZ")
    zh_date = f"{created.year} 年 {created.month} 月"
    en_date = f"{MONTHS_EN[created.month - 1]} {created.year}"
    n = len(projects)
    if n:
        zh = (
            f"{zh_date}加入 GitHub，目前有 **{n}** 个公开项目。"
            "我把这里当作公开学习的角落，一次专注做好一个项目。"
        )
        en = (
            f"I joined GitHub in **{en_date}** and currently have **{n}** public projects. "
            "I'm using this space to learn in public and build one project at a time."
        )
    else:
        zh = f"{zh_date}加入 GitHub，暂时还没有公开项目，先把学到的东西攒起来。"
        en = (
            f"I joined GitHub in **{en_date}** and haven't published any public project yet "
            "— collecting what I learn first."
        )
    return f"{zh}<br/><sub>{en}</sub>"


def build_repo_table(projects: list[dict], user: str) -> str:
    lines = ["| 仓库 · Repository | 简介 · Description |", "| --- | --- |"]
    if not projects:
        lines.append(
            "| — | 还没有公开项目，正在攒<br/><sub>No public projects yet — coming soon</sub> |"
        )
        return "\n".join(lines)

    for r in projects[:MAX_TABLE_ROWS]:
        desc = one_line(r.get("description")) or "—"
        meta = []
        if r.get("language"):
            meta.append(r["language"])
        if r.get("stargazers_count"):
            meta.append(f"★ {r['stargazers_count']}")
        meta.append(f"Updated {short_date(r.get('pushed_at'))}")
        lines.append(
            f"| [{r['name']}]({r['html_url']}) | {desc}<br/><sub>{' · '.join(meta)}</sub> |"
        )

    if len(projects) > MAX_TABLE_ROWS:
        lines.append(
            f"| … | 更多见 [GitHub 仓库列表](https://github.com/{user}?tab=repositories)"
            "<br/><sub>See all repositories on GitHub</sub> |"
        )
    return "\n".join(lines)


def build_activity(projects: list[dict]) -> str:
    if not projects:
        return "- 暂时还没有公开项目 · <sub>No public repositories yet</sub>"
    out = []
    for r in projects[:MAX_ACTIVITY]:
        desc = one_line(r.get("description"))
        tail = f" — {desc}" if desc else ""
        out.append(
            f"- [{r['full_name']}]({r['html_url']}){tail}"
            f" <sub>· updated {short_date(r.get('pushed_at'))}</sub>"
        )
    return "\n".join(out)


def build_stars(starred: list[dict]) -> str:
    if not starred:
        return "- 还没有标星项目 · <sub>No starred repositories yet</sub>"
    out = []
    for r in starred[:MAX_STARS]:
        desc = one_line(r.get("description"))
        tail = f" — {desc}" if desc else ""
        out.append(f"- [{r['full_name']}]({r['html_url']}){tail}")
    return "\n".join(out)


def replace_block(text: str, name: str, body: str) -> str:
    pattern = re.compile(
        rf"(<!-- {re.escape(name)}:start -->\n).*?(\n<!-- {re.escape(name)}:end -->)",
        re.S,
    )
    if not pattern.search(text):
        print(f"[warn] block '{name}' not found in README, skipped", file=sys.stderr)
        return text
    return pattern.sub(lambda m: m.group(1) + body + m.group(2), text, count=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user", default=os.environ.get("README_USER", "xiaoliuqin"))
    parser.add_argument(
        "--readme",
        default=str(Path(__file__).resolve().parent.parent / "README.md"),
    )
    parser.add_argument("--dry-run", action="store_true", help="print result, do not write")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    user = args.user

    profile = gh(f"/users/{user}", token, user)
    repos = gh(f"/users/{user}/repos?per_page=100&sort=pushed", token, user)
    starred = gh(f"/users/{user}/starred?per_page=30&sort=created", token, user)

    # Public projects = public repos minus the profile repo itself and forks.
    projects = [
        r
        for r in repos
        if r["name"].lower() != user.lower() and not r.get("fork")
    ]
    projects.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)

    readme_path = Path(args.readme)
    original = readme_path.read_text(encoding="utf-8")
    text = original
    text = replace_block(text, "stats-summary", build_stats_summary(profile, projects))
    text = replace_block(text, "public-repos", build_repo_table(projects, user))
    text = replace_block(text, "recent-public-activity", build_activity(projects))
    text = replace_block(text, "recent-stars", build_stars(starred))

    if text == original:
        print("README already up to date.")
        return 0
    if args.dry_run:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
        return 0
    with readme_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"README updated: {len(projects)} public project(s), {len(starred)} starred repos seen.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
