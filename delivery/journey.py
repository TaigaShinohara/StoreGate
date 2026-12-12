"""配信全体の段階と現在地の導出。残っている工程を並べ直すだけで、完了の判定は増やさない。"""

STAGES = (
    ("setup", "打ち上げ計画（アプリと出すストア）"),
    ("preflight", "発射前点検（アカウントと環境）"),
    ("prepare", "積み込み（点検と素材）"),
    ("build", "機体の組み立て（ビルド）"),
    ("test", "試験飛行（テスト配信）"),
    ("review", "発射判定（ストアの審査）"),
    ("publish", "打ち上げ（公開の確認）"),
)
SKIPPED = {"test": {"review", "publish"}, "production": {"test"}}
CODES = {
    # 表にない工程コードは「監査・素材準備」に置く。
    "preflight": ("registration", "account", "account_setup", "store_connection"),
    "build": ("artifact", "upload_build", "store_build", "apple_processing", "apple_processing_failed", "device", "qa",
              "test_regressions"),
    "test": ("distribution", "test_approval", "test_audience", "participation", "availability", "installation",
             "device_mismatch", "device_identity", "running_app_mismatch", "test_plan", "test_complete"),
    "review": ("production_access", "storefront", "review_draft", "review", "review_feedback", "store_readback",
               "store_state", "approval"),
    "publish": ("publication", "complete"),
}
STAGE_OF = {code: stage for stage, codes in CODES.items() for code in codes}
# ストアが対象版を持っている間は、手元で残った確認があっても現在地を戻さない。
IN_STORE = {"review", "publication"}
OTHERS = {"store", "tester"}
# 開始時の確認リストが未回答の間は、何より先にそれを答える。画面の「次にすること」と同じ一手。
INTAKE = {"code": "intake", "title": "最初の質問に答える", "owner": "owner", "state": "ready",
          "reason": "開始時の確認リストがまだ保存されていません。", "resume_when": "最初の質問に答えて保存する。"}
# 画面が「次にすること」をこの一手だけで描けるよう、工程の中身も渡す。
NEXT_FIELDS = ("code", "title", "owner", "state", "reason", "resume_when", "device", "category", "command")


def stage_of(phase, item):
    code = item["code"]
    # テスト phase の qa はテスターの操作確認、本番の qa は提出するビルドの確認。
    if phase == "test" and code == "qa":
        return "test"
    if code == "approval" and item.get("command", [""])[-1] == "publish":
        return "publish"
    return STAGE_OF.get(code, "prepare")


def priority(item):
    if item["state"] in ("blocked", "ready"):
        return 0 if item["state"] == "blocked" else 1
    return 3 if item["owner"] in OTHERS else 2


def journey(phase, steps, non_gating, intake_pending=False):
    skipped = SKIPPED[phase]
    order = [key for key, _ in STAGES if key not in skipped]
    finished = steps[0]["code"] in ("complete", "test_complete")
    remaining = {}
    if not finished:
        for item in steps:
            if item["state"] != "complete" and item.get("check_category") not in non_gating:
                remaining.setdefault(stage_of(phase, item), []).append(item)
    current, chosen = order[-1], None
    if intake_pending and not finished:
        current, chosen = "setup", INTAKE
    elif remaining:
        held = stage_of(phase, steps[0]) if steps[0]["code"] in IN_STORE else None
        current = held or next(key for key in order if key in remaining)
        chosen = min(remaining[current], key=priority)
    owner = chosen["owner"] if chosen else "none"
    position = ("done" if not chosen else "attention" if chosen["state"] == "blocked"
                else "waiting" if owner in OTHERS else "current")
    stages = []
    for key, title in STAGES:
        if key in skipped:
            state = "skipped"
        elif key == current:
            state = position
        else:
            state = "done" if not chosen or order.index(key) < order.index(current) else "upcoming"
        # 現在地より後の段階に要対応が残っていれば、件数だけ添える（現在地は動かさない）。
        later = state == "upcoming" and sum(item["state"] == "blocked" for item in remaining.get(key, []))
        stages.append({"key": key, "title": title, "state": state, "owner": owner if key == current else "none",
                       "attention": later or 0})
    return {"stages": stages, "current": current, "turn": owner,
            "next": {field: chosen[field] for field in NEXT_FIELDS if field in chosen} if chosen else None}
