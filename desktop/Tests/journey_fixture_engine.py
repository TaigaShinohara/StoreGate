#!/usr/bin/env python3
"""UIチェック専用。本物の配信エンジンの出力に、架空の journey を重ねる。

保存先に journey-fixture.json がある間だけ差し替え、なければ本物の出力をそのまま返す。
ui-delay がある間は応答を遅らせ、実行中の表示を確認できるようにする。
"""
import json
from pathlib import Path
import subprocess
import sys
import time

argv = sys.argv[1:]
workspace = Path(argv[argv.index("--workspace") + 1])
real = Path(__file__).with_name("storegate_engine.py")
if (workspace / "ui-delay").exists():
    time.sleep(3)
run = subprocess.run([sys.executable, str(real), *argv], capture_output=True)
output = run.stdout
fixture = workspace / "journey-fixture.json"
try:
    document = json.loads(output)
    releases = document.get("releases", []) + ([document["resume"]] if document.get("resume") else [])
    for release in releases:
        workflow = release.get("workflow")
        if not workflow:
            continue
        if fixture.exists():
            journey = json.loads(fixture.read_text())
            workflow["journey"] = {phase: journey for phase in workflow["phases"]}
        else:
            workflow.pop("journey", None)
    output = json.dumps(document, ensure_ascii=False).encode()
except (ValueError, AttributeError):
    pass
sys.stdout.buffer.write(output)
sys.stderr.buffer.write(run.stderr)
sys.exit(run.returncode)
