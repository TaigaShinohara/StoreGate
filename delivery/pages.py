"""Where the privacy policy and the support page will live: the choice, the read-only hints, the explicit URL check.

`start` keeps only the kind of place and whether it is live, never a URL or a contact address, and never uses the network.
`inspect` reads local files and git metadata only. `check` is the one place that touches the network, and only when the
person runs `pages-check` and passes the URLs for that run. Nothing it reads is saved."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request

PLACES = (("existing", "すでにあるURLを使う"), ("github_pages", "GitHub Pagesで公開する"),
          ("own_site", "自前のサイト・ドメインで公開する"), ("later", "後で決める"))
STATUS = (("live", "公開済み（開ける状態）"), ("planned", "置き場所は決めたが、まだ公開していない"))
DEFAULT_PLACE = "github_pages"
CONNECT = (("gh_login", "`gh auth login` を自分で実行する"),
           ("browser", "ブラウザでGitHubを開く（画面の操作はエージェント、サインインはあなた）"),
           ("existing_auth", "SSHキーや設定済みの認証をそのまま使う"),
           ("later", "今はGitHubにつながない"))
CONNECT_KEYS = {key for key, _ in CONNECT}
CONNECT_HINT = ("GitHubへのpushとPagesの有効化に必要です。つなぎ方はあなたが選びます。パスワード・トークン・2段階認証のコードはここに入力しません"
                "（保存も表示もしません）。サインインと権限の承認はあなたが行います。")
HOSTING = Path(__file__).resolve().parent.parent / "data" / "pages-hosting.json"
DOCS = "https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site"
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


SUPPORT_NAME = re.compile(r"support|サポート|contact|お問い合わせ", re.IGNORECASE)
PAGE_SUFFIX = (".html", ".htm", ".md")


def published_pages(repo):
    """Policy and support pages already committed on a gh-pages branch, read from git objects only (no network).
    Returns {"ref", "policy", "support"} for the first ref that has any, or None. A page on the branch looks published
    but is not proof that the URL opens: that is `pages-check --url`."""
    path = Path(repo)
    if not path.is_dir():
        return None
    try:
        _, refs = git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads/gh-pages", "refs/remotes/*/gh-pages")
        for ref in [line.strip() for line in refs.splitlines() if line.strip()]:
            code, listing = git(path, "ls-tree", "-r", "--name-only", ref)
            if code:
                continue
            names = [name for name in listing.splitlines() if name.lower().endswith(PAGE_SUFFIX)]
            policy = [name for name in names if POLICY_NAME.search(Path(name).name)][:5]
            support = [name for name in names if SUPPORT_NAME.search(Path(name).name) and name not in policy][:5]
            if policy or support:
                return {"ref": ref, "policy": policy, "support": support}
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def published_message(found):
    if not found:
        return ""
    names = "、".join(found["policy"] + found["support"])
    return (f"{found['ref']} ブランチに公開済みらしいページがあります（{names}）。ネットワークは使っていないため、実際にURLが開くかは未確認です。"
            "開くかどうかは `pages-check --url <URL>` で確認できます。")


def inspect(repo):
    """Signals found locally, without the network: a GitHub remote, files that look like a published site or a policy,
    a gh-pages branch. They change which place is recommended. Whether the repository is public is not knowable here."""
    path = Path(repo)
    signals = {"github_remote": False, "site_files": [], "policy_files": [], "gh_pages_branch": False, "published_pages": None}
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
        signals["published_pages"] = published_pages(path)
    except (OSError, subprocess.SubprocessError):
        pass
    return signals


def hosting_facts(path=HOSTING):
    """Facts about GitHub Pages with the page they were read from. A fact that was not read stays unverified and states nothing."""
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["hosting_facts"]
        return {entry["id"]: entry for entry in entries}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def plan_fact(facts=None):
    """The plan rule as one row for the person: the text, the page and the day it was read, or 'unverified'."""
    entry = (facts if facts is not None else hosting_facts()).get("GITHUB-PAGES-AVAILABILITY-BY-PLAN")
    if not entry or entry.get("status") != "verified":
        return {"state": "unverified", "source_url": DOCS,
                "message": "GitHub Pagesを使える条件（無料プランで非公開リポジトリが使えるか）は未確認です。公式ページで確認してください。"}
    return {"state": "verified", "source_url": entry["source_url"], "verified_on": entry["verified_on"],
            "message": "GitHub Free（無料）では公開リポジトリだけがGitHub Pagesを使えます。非公開リポジトリで使えるのはPro・Teamなどの有料プランです"
                       f"（GitHub Docsで {entry['verified_on']} に確認）。ページは、リポジトリが非公開でもインターネットに公開されます。"}


def recommend(repo):
    """What to suggest and why, from the local signals only. The default is always GitHub Pages: Enter alone takes it.
    A site that already looks published is marked as the recommendation instead, because there is nothing left to publish."""
    signals = inspect(repo) if repo else {"github_remote": False, "site_files": [], "policy_files": [], "gh_pages_branch": False,
                                          "published_pages": None}
    fact = plan_fact()
    reasons = []
    place = DEFAULT_PLACE
    if signals["gh_pages_branch"] or "CNAME" in signals["site_files"]:
        reasons.append("このフォルダに、公開ページの設定らしきもの（gh-pagesブランチまたはCNAME）があります。すでに公開済みなら、そのURLを使うのが最短です。")
        place = "existing"
        if signals["published_pages"]:
            reasons.append(published_message(signals["published_pages"]))
    elif signals["policy_files"]:
        reasons.append("ポリシーの原稿らしきファイルがあります。公開済みでなければ、そのままGitHub Pagesで公開できます。")
    if signals["github_remote"]:
        reasons.append("GitHubのリモートがあります。")
    else:
        reasons.append("GitHubのリモートが見つかりません。GitHub Pagesを使うなら、GitHubにリポジトリを作ってつなぐ作業が増えます。"
                       "つなぎ方は次の質問で選べます。GitHubを使わないなら、自前のサイトや既存のURLも選べます。")
    reasons.append(fact["message"] + "アプリ本体のリポジトリが非公開で無料プランなら、ページ専用の公開リポジトリを別に作ると、"
                   "ソースを非公開のまま保てます。公開か非公開かは `pages-check` で確認できます。")
    layout = "app_repo" if signals["github_remote"] else "dedicated_repo"
    return {"place": place, "default": DEFAULT_PLACE, "layout": layout, "reasons": reasons, "signals": signals,
            "plan_fact": fact}


def labelled_options(question, recommended, default=DEFAULT_PLACE):
    """The question with the default and the recommended option marked, so the CLI and the Mac app show the same choice."""
    def mark(value):
        both = value == recommended and value == default
        return "（既定・おすすめ）" if both else "（おすすめ）" if value == recommended else "（既定）" if value == default else ""
    options = [{**item, "label": item["label"] + mark(item["value"])} for item in question["options"]]
    return {**question, "options": options, "default": default}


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
            **({"recommended": recommend(repo)} if repo else {}),
            **({"connection": connection(values, repo)} if chosen["place"] == "github_pages" else {})}


def connect_method(values):
    method = values.get("pages_connect")
    return method if method in CONNECT_KEYS else None


def connection_signals(repo):
    """What can be read without the network: a GitHub remote, whether `gh` is installed, and whether a gh sign-in file or an
    environment token exists. Only the existence is read, never the contents. A missing file does not prove the person is signed
    out (the credential can live in the keychain), so it is called a hint."""
    path = Path(repo) if repo else None
    slug = remote_slug(path) if path and path.is_dir() else None
    config = Path(os.environ.get("GH_CONFIG_DIR") or Path.home() / ".config" / "gh")
    protocol = None
    if slug:
        try:
            _, url = git(path, "remote", "get-url", "origin")
            protocol = "ssh" if url.startswith(("git@", "ssh://")) else "https"
        except (OSError, subprocess.SubprocessError):
            pass
    return {"github_remote": slug is not None, "remote_protocol": protocol, "gh_installed": shutil.which("gh") is not None,
            "gh_sign_in_hint": (config / "hosts.yml").is_file() or bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))}


def connection_problems(method, signals):
    """Situations where GitHub has to be connected before the page can be published, in the order to resolve them."""
    problems = []
    if not signals["github_remote"]:
        problems.append({"code": "no_remote", "message": "GitHubのリモートがありません。ページ用のリポジトリを作って、リモートとして登録する必要があります。"})
    if method == "gh_login":
        if not signals["gh_installed"]:
            problems.append({"code": "gh_missing", "message": "`gh`（GitHub CLI）が見つかりません。入れてから `gh auth login` を実行します。"})
        elif not signals["gh_sign_in_hint"]:
            problems.append({"code": "gh_not_signed_in", "message": "`gh` のサインインの形跡がありません（鍵をキーチェーンで管理していると、ここでは分からないことがあります）。"})
    if method == "existing_auth" and signals["github_remote"] and signals["remote_protocol"] == "https":
        problems.append({"code": "https_remote", "message": "リモートがHTTPS形式です。SSHキーを使うなら、リモートをSSH形式に変えるか、gitの認証情報の保管（credential helper）を設定済みにしてください。"})
    problems.append({"code": "push_and_pages_unverified",
                     "message": "pushできる権限と、Pagesが有効かは、ここでは分かりません。`pages-connect --check` で読み取りだけで確認できます。"})
    return problems


def connection_steps(method, signals):
    """Steps for the chosen way to connect. The agent never types a password, token or code; sign-in and approval stay with the person."""
    if method is None:
        return [{"who": "person", "text": "GitHubとのつなぎ方を選ぶ（`start` の質問に答える）。"}]
    steps = []
    if method == "gh_login":
        if not signals["gh_installed"]:
            steps.append({"who": "person", "text": "`gh`（GitHub CLI）を入れる。インストールはあなた自身がターミナルで実行します。"})
        steps.append({"who": "person", "text": "ターミナルで `gh auth login` を実行し、画面の案内に沿ってサインインする（2段階認証も含め、あなたが操作します）。"
                      "トークンやコードをチャットに貼らないでください。"})
    elif method == "browser":
        steps.append({"who": "browser", "text": "エージェントがブラウザでGitHubを開く。"})
        steps.append({"who": "person", "text": "GitHubのサインインと2段階認証はあなたが行う。パスワードやコードをエージェントに渡さないでください。"})
    elif method == "existing_auth":
        steps.append({"who": "person", "text": "すでに設定済みのSSHキーやgitの認証を使う。キーの中身は表示も保存もしません。"
                      "`pages-connect --check` が、リモートに届くかを読み取りだけで確認します。"})
    else:
        return [{"who": "person", "text": "今はつながない。ページの公開は、つないでから進めます（期限は " + WHEN + "）。"}]
    if not signals["github_remote"]:
        steps.append({"who": "person", "text": "ページ用のリポジトリを作る。名前と公開設定を、作る前にエージェントがあなたに見せて、承認を得てから作ります"
                      "（無料プランでGitHub Pagesを使うには公開リポジトリが必要です）。"})
    return steps


def publish_steps():
    """The steps that actually publish. Each one changes something outside this machine, so each needs the person's approval first."""
    return [
        {"who": "person", "approval": True,
         "text": "公開の承認：公開されるファイル（ポリシーとサポートページの文面）と、公開先のリポジトリ名・公開設定を見て、承認する。"
                 "以降の3つは外部への公開なので、承認の前には行いません。"},
        {"who": "browser", "approval": True, "text": "ページ用リポジトリに、公開するファイルをpushする（`index.html`、`index.md`、`README.md` のいずれかが入口になります）。"},
        {"who": "browser", "approval": True,
         "text": "GitHubのリポジトリの Settings > Pages で、公開元（ブランチとフォルダ、またはGitHub Actions）を設定してPagesを有効にする。"},
        {"who": "browser", "approval": False,
         "text": "公開後、反映まで最大10分ほどかかる。公開URLが開くことを `pages-check --url <https URL>` で確認する（URLは保存しない）。"},
    ]


def connection(values, repo=None):
    method = connect_method(values)
    signals = connection_signals(repo)
    return {"method": method or "undecided", "signals": signals,
            "problems": connection_problems(method, signals) if method != "later" else [],
            "steps": connection_steps(method, signals), "publish_steps": publish_steps(),
            "never": "パスワード・トークン・2段階認証のコードは、聞かず、保存せず、ログに出しません。サインインと権限の承認はあなたが行います。",
            "official_page": DOCS}


def run_read(argv, cwd=None, timeout=25):
    """Run one read-only command. Returns (exit code, stdout, stderr), or (None, '', '') when it cannot start."""
    try:
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"})
    except (OSError, subprocess.SubprocessError):
        return None, "", ""
    return result.returncode, result.stdout, result.stderr


def connection_check(repo, runner=run_read):
    """Explicit network check, read-only: is `gh` signed in, can this person push to the repository, is Pages enabled,
    does the remote answer. Only states are reported. Tokens, account names, URLs and raw output are never returned or saved."""
    slug = remote_slug(Path(repo)) if repo and Path(repo).is_dir() else None
    result = {"gh": "gh_missing", "repository": None, "push": "unknown", "pages": "unknown", "remote": "no_remote", "next": []}
    code, _, _ = runner(["gh", "auth", "status"]) if shutil.which("gh") else (None, "", "")
    if code is not None:
        result["gh"] = "signed_in" if code == 0 else "not_signed_in"
    if slug:
        code, _, _ = runner(["git", "-C", str(repo), "ls-remote", "--heads", "origin"])
        result["remote"] = "reachable" if code == 0 else "not_reachable" if code is not None else "unknown"
        if result["gh"] == "signed_in":
            code, out, _ = runner(["gh", "repo", "view", slug, "--json", "visibility,viewerPermission"])
            if code == 0:
                try:
                    info = json.loads(out)
                except ValueError:
                    info = {}
                visibility = str(info.get("visibility", "")).lower()
                result["repository"] = {"visibility": visibility if visibility in ("public", "private", "internal") else "unknown"}
                result["push"] = "allowed" if info.get("viewerPermission") in ("ADMIN", "MAINTAIN", "WRITE") else "denied"
            elif code is not None:
                result["repository"] = {"visibility": "unknown"}
            code, _, err = runner(["gh", "api", f"repos/{slug}/pages", "--silent"])
            result["pages"] = "enabled" if code == 0 else "not_enabled" if code is not None and "404" in err else "unknown"
    steps = result["next"]
    if result["gh"] == "gh_missing":
        steps.append("`gh` が見つかりません。`gh` を使わない方法（SSHキーなど）か、`gh` を入れる方法を選べます。")
    elif result["gh"] == "not_signed_in":
        steps.append("`gh` がサインインしていません。ターミナルで `gh auth login` を、あなた自身が実行してください。")
    if not slug:
        steps.append("GitHubのリモートがありません。ページ用のリポジトリを作り、リモートとして登録してください（作る前に承認を得ます）。")
    elif result["remote"] == "not_reachable":
        steps.append("リモートに届きません。認証（SSHキーやgitの認証情報）を確認してください。")
    if result["push"] == "denied":
        steps.append("このアカウントにはpushの権限がありません。リポジトリの持ち主に権限を頼むか、自分のアカウントにページ用のリポジトリを作ってください。")
    if result["repository"] and result["repository"]["visibility"] == "private":
        steps.append(plan_fact()["message"] + "非公開のままGitHub Pagesを使えるか、プランを確認するか、ページ専用の公開リポジトリを作ってください。")
    if result["pages"] == "not_enabled":
        steps.append("Pagesはまだ有効ではありません。公開の承認のあと、Settings > Pages で公開元を設定します。")
    if not steps:
        steps.append("読み取りでは問題は見つかりませんでした。公開（push・Pages有効化）は、承認のあとに行います。")
    return result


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
    found = published_pages(repo) if repo else None
    if found:
        result["local_published_pages"] = {**found, "note": published_message(found)}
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
