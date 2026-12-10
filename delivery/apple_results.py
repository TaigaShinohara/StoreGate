"""Read-only: what Apple did with an uploaded build, and where App Review stands, for one release.

Nothing here writes to App Store Connect. A value the reference pages do not list is reported as it came, never mapped
by guess. Each fact below was read on 2026-12-10 from Apple's own pages (the reference pages as their JSON form) and is
kept with the same date in data/store-submission-facts.json:

- Build.Attributes.processingState takes PROCESSING, FAILED, INVALID or VALID, and the build carries no field for why.
  https://developer.apple.com/documentation/appstoreconnectapi/build/attributes-data.dictionary
- BuildUpload.Attributes.State holds `state` (AWAITING_UPLOAD, PROCESSING, FAILED, COMPLETE) and the lists `errors`,
  `warnings` and `infos` of StateDetail (`code`, `description`). GET /v1/apps/{id}/buildUploads filters by
  cfBundleShortVersionString, cfBundleVersion and platform. Whether an upload made with Transporter or Xcode is listed
  there is not stated on the pages read, so a missing upload means "not observed", not "never uploaded".
  https://developer.apple.com/documentation/appstoreconnectapi/buildupload/attributes-data.dictionary/state-data.dictionary
  https://developer.apple.com/documentation/appstoreconnectapi/get-v1-apps-_id_-builduploads
- ReviewSubmission.Attributes.state and ReviewSubmissionItem.Attributes.state list the review states, and AppVersionState
  lists the version states.
  https://developer.apple.com/documentation/appstoreconnectapi/reviewsubmission/attributes-data.dictionary
  https://developer.apple.com/documentation/appstoreconnectapi/reviewsubmissionitem/attributes-data.dictionary
  https://developer.apple.com/documentation/appstoreconnectapi/appversionstate
- The reference index lists no resource that returns App Review's rejection message (the App Review page, formerly
  Resolution Center). The message is read in App Store Connect.
  https://developer.apple.com/documentation/appstoreconnectapi
  https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/reply-to-app-review-messages
"""
from stores import StoreError

VERIFIED_ON = "2026-12-10"
BUILD_STATES = ("PROCESSING", "FAILED", "INVALID", "VALID")
UPLOAD_STATES = ("AWAITING_UPLOAD", "PROCESSING", "FAILED", "COMPLETE")
SUBMISSION_STATES = ("READY_FOR_REVIEW", "WAITING_FOR_REVIEW", "IN_REVIEW", "UNRESOLVED_ISSUES", "CANCELING",
                     "COMPLETING", "COMPLETE")
ITEM_STATES = ("READY_FOR_REVIEW", "ACCEPTED", "APPROVED", "REJECTED", "REMOVED")
DETAIL_LIMIT = 20
TEXT_LIMIT = 500

BUILD_UPLOADS_HELP = "https://developer.apple.com/help/app-store-connect/manage-builds/view-builds-and-metadata"
UPLOAD_STATUSES_HELP = "https://developer.apple.com/help/app-store-connect/reference/app-uploads/build-upload-statuses"
REVIEW_MESSAGES_HELP = ("https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/"
                        "reply-to-app-review-messages")
UNRESOLVED_HELP = ("https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/"
                   "manage-a-submission-with-unresolved-issues")
API_INDEX = "https://developer.apple.com/documentation/appstoreconnectapi"

# Steps on App Store Connect for what the API does not return. Read the screen against the help page first.
BUILD_SCREEN = {
    "title": "App Store Connectでビルド処理の結果を読む",
    "steps": [
        "App Store Connectの「アプリ」で対象アプリを開く。",
        "「TestFlight」タブを開き、左の一覧で対象のプラットフォームを選ぶ。",
        "「Build Uploads」を開き、対象の版とビルド番号の「Status」を選ぶ。",
        "表示されたエラー・警告・情報を読み、要点を記録する。Appleから届いた処理結果のメールも確認する。",
    ],
    "source_url": BUILD_UPLOADS_HELP,
    "verified_on": VERIFIED_ON,
}
REVIEW_SCREEN = {
    "title": "App Store Connectで審査の却下理由を読む",
    "steps": [
        "App Store Connectの「アプリ」で対象アプリを開く。",
        "ページ上部の未解決の問題を示すリンク（View App Review Issues & Messages）を開く。",
        "「In Progress」で対象の提出の「Resolve」を開き、App Reviewからのメッセージと指摘されたガイドライン番号を読む。",
        "指摘番号を record-rejection で記録する。返信・再提出・異議申し立ては本人の確認を経て行う。",
    ],
    "source_url": REVIEW_MESSAGES_HELP,
    "related_url": UNRESOLVED_HELP,
    "verified_on": VERIFIED_ON,
}
REASON_NOT_IN_API = (f"App Store Connect APIのリファレンス（{VERIFIED_ON}に全索引を確認）に、"
                     "審査の却下メッセージ（Resolution Center）を返すリソースはありません。")

BUILD_LABELS = {
    "processing": "Appleで処理中", "upload_incomplete": "アップロード未完了", "failed": "処理に失敗",
    "valid": "処理完了", "not_found": "未確認", "unknown": "判定できない状態",
}
REVIEW_LABELS = {
    "registration_required": "版が未作成", "not_submitted": "審査に未送信", "waiting": "審査待ち", "in_review": "審査中",
    "rejected": "却下", "withdrawn": "審査から取り下げ済み", "approved": "承認済み", "published": "配信中",
    "unknown": "判定できない状態",
}
PUBLISHED_STATES = {"READY_FOR_DISTRIBUTION", "READY_FOR_SALE"}
REJECTED_STATES = {"REJECTED", "METADATA_REJECTED", "INVALID_BINARY"}
APPROVED_STATES = {"ACCEPTED", "PENDING_DEVELOPER_RELEASE", "PENDING_APPLE_RELEASE", "PROCESSING_FOR_DISTRIBUTION"}
WAITING_STATES = {"WAITING_FOR_REVIEW", "WAITING_FOR_EXPORT_COMPLIANCE"}
DRAFT_STATES = {"PREPARE_FOR_SUBMISSION", "READY_FOR_REVIEW"}


def clean(value):
    """One line of text from Apple, bounded and without control characters, or None."""
    if not isinstance(value, str):
        return None
    text = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    return text[:TEXT_LIMIT] or None


def details(rows):
    """StateDetail rows as code and description only. Anything else Apple adds is left out."""
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows[:DETAIL_LIMIT]:
        if isinstance(row, dict) and (clean(row.get("code")) or clean(row.get("description"))):
            found.append({"code": clean(row.get("code")), "description": clean(row.get("description"))})
    return found


def build_upload(adapter, release, platform):
    """The newest build upload for this version and build number. A failed upload may reuse the build number, so the
    newest one decides. An upload that cannot be read leaves the lookup unconfirmed instead of failing the whole read."""
    try:
        rows = list(adapter.client.elements(f"/v1/apps/{adapter.app}/buildUploads", {
            "filter[cfBundleShortVersionString]": release["version"], "filter[cfBundleVersion]": release["build"],
            "filter[platform]": platform, "limit": 200}))
    except StoreError as exc:
        return {"lookup": "unconfirmed", "http_status": exc.status}
    matches = []
    for row in rows:
        attributes = row.get("attributes") or {}
        if (row.get("type") == "buildUploads" and attributes.get("cfBundleShortVersionString") == release["version"]
                and attributes.get("cfBundleVersion") == release["build"] and attributes.get("platform") == platform):
            matches.append(row)
    if not matches:
        return {"lookup": "not_found"}
    newest = max(matches, key=lambda row: str(row["attributes"].get("uploadedDate") or row["attributes"].get("createdDate") or ""))
    attributes = newest["attributes"]
    state = attributes.get("state") if isinstance(attributes.get("state"), dict) else {}
    return {"lookup": "observed", "id": newest.get("id"), "state": clean(state.get("state")),
            "uploaded_at": clean(attributes.get("uploadedDate")), "created_at": clean(attributes.get("createdDate")),
            "errors": details(state.get("errors")), "warnings": details(state.get("warnings")),
            "infos": details(state.get("infos")), "uploads_seen": len(matches)}


def build_stage(build_state, upload):
    """Where Apple's processing of the build stands. The build's own state wins over the upload's."""
    upload_state = upload.get("state")
    if build_state == "VALID":
        return "valid"
    if build_state in ("FAILED", "INVALID") or upload_state == "FAILED":
        return "failed"
    if build_state == "PROCESSING" or upload_state == "PROCESSING":
        return "processing"
    if upload_state == "AWAITING_UPLOAD":
        return "upload_incomplete"
    if build_state is None and upload_state in (None, "COMPLETE"):
        return "not_found"
    return "unknown"


def processing(adapter, release, platform):
    build = adapter.available_build(release, platform)
    attributes = (build or {}).get("attributes") or {}
    build_state = clean(attributes.get("processingState")) if build else None
    upload = build_upload(adapter, release, platform)
    stage = build_stage(build_state, upload)
    result = {"stage": stage, "label": BUILD_LABELS[stage], "build": release["build"], "processing_state": build_state,
              "build_id": build.get("id") if build else None, "upload": upload,
              "source_url": "https://developer.apple.com/documentation/appstoreconnectapi/build/attributes-data.dictionary"}
    if stage == "failed":
        result["reasons"] = upload.get("errors", [])
        result["reasons_available"] = bool(result["reasons"])
        if not result["reasons"]:
            why = {"unconfirmed": "ビルドアップロードの詳細を読み取れませんでした。",
                   "not_found": "APIの一覧に対象のビルドアップロードが見つかりませんでした。"}.get(
                upload["lookup"], "ビルドアップロードにエラーの記載がありません。")
            result["reason_gap"] = "Buildの処理状態には理由の項目がありません。" + why
            result["browser"] = BUILD_SCREEN
    elif stage in ("processing", "upload_incomplete", "unknown") or (stage == "not_found" and upload["lookup"] != "observed"):
        result["browser"] = BUILD_SCREEN
    return result


def submission_for(adapter, version_id, platform):
    """The review submission that carries this version, newest first (a draft without a submitted date counts as newest),
    with the version's item state in it. None when no submission carries it."""
    target = {"type": "appStoreVersions", "id": version_id}
    found = []
    for row in adapter.client.elements("/v1/reviewSubmissions", {"filter[app]": adapter.app, "filter[platform]": platform}):
        attributes = row.get("attributes") or {}
        if attributes.get("platform") != platform:
            continue
        items = adapter.client.elements(f"/v1/reviewSubmissions/{row['id']}/items", {"include": "appStoreVersion"})
        for item in items:
            if (item.get("relationships") or {}).get("appStoreVersion", {}).get("data") == target:
                found.append({"id": row["id"], "state": clean(attributes.get("state")),
                              "submitted_at": clean(attributes.get("submittedDate")),
                              "item_state": clean((item.get("attributes") or {}).get("state"))})
                break
    if not found:
        return None
    return max(found, key=lambda row: row["submitted_at"] or "~")


def review_stage(version_state, submission):
    submission = submission or {}
    submission_state, item_state = submission.get("state"), submission.get("item_state")
    if version_state in PUBLISHED_STATES:
        return "published"
    if version_state in REJECTED_STATES or item_state == "REJECTED" or submission_state == "UNRESOLVED_ISSUES":
        return "rejected"
    if version_state == "DEVELOPER_REJECTED":
        return "withdrawn"
    if version_state in APPROVED_STATES or item_state in ("ACCEPTED", "APPROVED"):
        return "approved"
    if "IN_REVIEW" in (version_state, submission_state):
        return "in_review"
    if version_state in WAITING_STATES or submission_state == "WAITING_FOR_REVIEW":
        return "waiting"
    if version_state in DRAFT_STATES:
        return "not_submitted"
    return "unknown"


def review(adapter, remote):
    if not remote.get("version_id"):
        stage = "registration_required"
        return {"stage": stage, "label": REVIEW_LABELS[stage]}
    submission = submission_for(adapter, remote["version_id"], remote["platform"])
    stage = review_stage(remote.get("state"), submission)
    result = {"stage": stage, "label": REVIEW_LABELS[stage], "version_state": remote.get("state"),
              "submission": submission, "source_url": "https://developer.apple.com/documentation/appstoreconnectapi/appversionstate"}
    if stage == "rejected":
        result["reason"] = {"available": False, "why": REASON_NOT_IN_API, "source_url": API_INDEX}
        result["browser"] = REVIEW_SCREEN
    return result


def summary(result):
    parts = []
    build = result.get("processing")
    if build:
        state = build["processing_state"] or (build["upload"].get("state") if build["upload"].get("lookup") == "observed" else None)
        parts.append(f"ビルド {build['build']}: {build['label']}" + (f"（{state}）" if state else "") + "。")
        if build.get("reasons"):
            parts.append("処理の理由: " + "／".join(
                "：".join(value for value in (row["code"], row["description"]) if value) for row in build["reasons"]) + "。")
        elif build.get("reason_gap"):
            parts.append(build["reason_gap"])
    found = result.get("review")
    if found:
        state = "・".join(value for value in (found.get("version_state"), (found.get("submission") or {}).get("state"),
                                              (found.get("submission") or {}).get("item_state")) if value)
        parts.append(f"審査: {found['label']}" + (f"（{state}）" if state else "") + "。")
        if found.get("reason"):
            parts.append(found["reason"]["why"])
    return "".join(parts)


def overall(result):
    """One word for the evidence row: the state that needs someone first."""
    build = (result.get("processing") or {}).get("stage")
    found = (result.get("review") or {}).get("stage")
    if build == "failed":
        return "failed"
    if found == "rejected":
        return "rejected"
    if build in ("processing", "upload_incomplete"):
        return build
    return found or build or "unknown"


def read(adapter, release, phase, remote):
    """One read of processing and, for a production release, of App Review. `remote` is the version status the same read
    already took (Apple.status), so the version is not fetched twice."""
    platform = "MAC_OS" if adapter.target["platform"] == "macos" else "IOS"
    result = {"outcome": "observed", "source": "app_store_connect_api", "version": release["version"],
              "build": release["build"], "platform": platform, "processing": processing(adapter, release, platform)}
    if phase == "production":
        result["review"] = review(adapter, remote)
    result["state"] = overall(result)
    result["summary"] = summary(result)
    return result
