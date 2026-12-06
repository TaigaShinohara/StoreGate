"""Where the privacy policy and the support page will live: the choice, the read-only hints, the explicit URL check.

`start` keeps only the kind of place and whether it is live, never a URL or a contact address, and never uses the network.
`inspect` reads local files and git metadata only. `check` is the one place that touches the network, and only when the
person runs `pages-check` and passes the URLs for that run. Nothing it reads is saved."""
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

PLACES = (("existing", "すでにあるURLを使う"), ("github_pages", "GitHub Pagesで公開する"),
          ("own_site", "自前のサイト・ドメインで公開する"), ("later", "後で決める"))
STATUS = (("live", "公開済み（開ける状態）"), ("planned", "置き場所は決めたが、まだ公開していない"))
PLACE_KEYS = {key for key, _ in PLACES}
STATUS_KEYS = {key for key, _ in STATUS} | {"undecided"}
WHEN = ("アプリ内にポリシーのリンクを入れるリリースビルドを作る前。遅くとも、ストアの掲載情報とData safety・App Privacyを入力する前"
        "と、審査に提出する前（どちらのストアも、ポリシーのURLがないと提出できない前提で進めます）。")
SIGNS = ("CNAME", "docs/index.html", "docs/index.md", "index.html", ".github/workflows/pages.yml",
         ".github/workflows/pages.yaml", ".github/workflows/deploy-pages.yml")
POLICY_NAME = re.compile(r"privacy|policy|プライバシー", re.IGNORECASE)


def git(repo, *argv):
    result = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, timeout=20, check=False,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return result.returncode, result.stdout.strip()


def remote_slug(repo):
    """owner/name of the GitHub remote, or None. Read from git config only. The address is not kept anywhere."""
    try:
        code, url = git(repo, "remote", "get-url", "origin")
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+)/([\w.-]+?)(?:\.git)?/?", url) if not code else None
    return f"{found.group(1)}/{found.group(2)}" if found else None


def inspect(repo):
    """Signals found locally, without the network: a GitHub remote, files that look like a published site or a policy,
    a gh-pages branch. They change which place is recommended. Whether the repository is public is not knowable here."""
    path = Path(repo)
    signals = {"github_remote": False, "site_files": [], "policy_files": [], "gh_pages_branch": False}
    if not path.is_dir():
        return signals
    signals["github_remote"] = remote_slug(path) is not None
    signals["site_files"] = [name for name in SIGNS if (path / name).is_file()]
    found = []
    for base in (path, path / "docs"):
        try:
            found += [item.name for item in base.iterdir() if item.is_file() and POLICY_NAME.search(item.name)
                      and item.suffix.lower() in (".md", ".html", ".txt")]
        except OSError:
            pass
    signals["policy_files"] = sorted(set(found))[:5]
    try:
        _, branches = git(path, "branch", "--all", "--list", "*gh-pages*")
        signals["gh_pages_branch"] = bool(branches)
    except (OSError, subprocess.SubprocessError):
        pass
    return signals


def recommend(repo):
    """The place to suggest first and why, from the local signals only."""
    signals = inspect(repo) if repo else {"github_remote": False, "site_files": [], "policy_files": [], "gh_pages_branch": False}
    reasons = []
    if signals["gh_pages_branch"] or signals["policy_files"] or "CNAME" in signals["site_files"]:
        reasons.append("このフォルダに、公開ページまたはポリシーの原稿らしきファイルがあります。すでに公開済みなら、そのURLを使うのが最短です。")
        place = "existing"
    elif signals["github_remote"]:
        reasons.append("GitHubのリモートがあります。ページ専用の公開リポジトリをGitHub Pagesで公開するのが手軽です。"
                       "アプリ本体のリポジトリが公開かどうかは、`pages-check` で確認できます。")
        place = "github_pages"
    else:
        reasons.append("GitHubのリモートが見つかりません。無料で始めるなら、ページ専用の公開リポジトリを新しく作ってGitHub Pagesで公開する方法があります。"
                       "独自ドメインがあるなら自前のサイトも選べます。")
        place = "github_pages"
    reasons.append("アプリ本体のリポジトリが非公開なら、そのままではGitHub Pagesで公開できません（無料プランの場合）。"
                   "ページ専用の公開リポジトリを分けると、ソースを非公開のまま保てます。")
    return {"place": place, "reasons": reasons, "signals": signals}


def labelled_options(question, recommended):
    """The question with the recommended option marked, so the CLI and the Mac app show the same choice."""
    options = [{**item, "label": item["label"] + "（おすすめ）"} if item["value"] == recommended else item
               for item in question["options"]]
    return {**question, "options": options}


def decision(values):
    """The saved policy: where, and whether it is live. 'undecided' covers 'later' and any unanswered question."""
    place = values.get("pages_place")
    place = place if place in PLACE_KEYS else "later"
    status = values.get("pages_status")
    if place == "later":
        status = "undecided"
    elif status not in ("live", "planned"):
        status = "planned" if place != "existing" else "undecided"
    return {"place": place, "status": status}


def summary(values, repo=None):
    chosen = decision(values)
    undecided = chosen["status"] == "undecided"
    message = ("プライバシーポリシーとサポートページの置き場所が未定です。決めるのは " + WHEN) if chosen["place"] == "later" else (
        "置き場所の種類は決まっていますが、公開済みか未確認です。" + "公開してから進めてください。期限は " + WHEN
        if chosen["status"] != "live" else "公開済みとして進めます。URLの実在は `pages-check` で確認できます。")
    return {**chosen, "undecided": undecided, "published": chosen["status"] == "live", "decide_by": WHEN, "message": message,
            **({"recommended": recommend(repo)} if repo else {})}


def probe(url, timeout=8):
    opener = urllib.request.build_opener()
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(url, method=method, headers={"User-Agent": "storegate-pages-check"})
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            if method == "GET" or exc.code not in (403, 405, 501):
                return exc.code
        except (urllib.error.URLError, OSError, ValueError):
            return None
    return None


def check(repo, urls, fetch=probe):
    """Explicit network check. Reports whether the app repository looks public on GitHub and whether each URL opens.
    Contact addresses and credentials are never read. Nothing is saved."""
    result = {"repository": None, "urls": []}
    slug = remote_slug(repo) if repo else None
    if slug:
        code = fetch("https://github.com/" + slug)
        result["repository"] = {"host": "github.com", "state": "public" if code == 200 else "private_or_missing" if code == 404 else "unknown",
                                "note": "公開に見えるときだけGitHub Pagesをそのまま使えます。" if code == 200 else
                                        "非公開、または存在しません。ページ専用の公開リポジトリを分けてください。" if code == 404 else
                                        "確認できませんでした。ネットワークとリモート名を確認してください。"}
    for url in urls:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            result["urls"].append({"host": parts.hostname or "", "state": "rejected", "note": "https のURLだけ確認できます。"})
            continue
        code = fetch(url)
        result["urls"].append({"host": parts.hostname, "state": "open" if code and 200 <= code < 400 else "not_open" if code else "unknown",
                               "status": code})
    return result
