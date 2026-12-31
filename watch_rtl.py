# -*- coding: utf-8 -*-
"""
RTL 폴더 감시기: rtl_in/ 에 RTL 을 넣으면 AI(Claude Code)가 검증하고 rtl_out/ 에 결과를 넣는다.

  rtl_in/my_dut.v            파일 하나 = 설계 하나  (스펙이 있으면 같은 이름의 .md / .txt)
  rtl_in/my_dut/*.v          파일이 여러 개면 폴더 하나 = 설계 하나  (스펙 .md / .txt 도 함께)
  rtl_out/my_dut/<시각>/     REPORT.md(설명), report.html(수치), ai_log.txt

실행: python watch_rtl.py [--once] [--dry-run]      종료: Ctrl+C
감시만 할 때는 AI 를 부르지 않는다. 내용이 바뀐 RTL 만 다시 검증한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
IN, OUT = os.path.join(HERE, "rtl_in"), os.path.join(HERE, "rtl_out")
STATE = os.path.join(OUT, ".state.json")
RTL_EXT, DOC_EXT = (".v", ".sv", ".vh", ".svh"), (".md", ".txt")
POLL_S, SETTLE_S, TIMEOUT_S = 5, 10, 3600

# 무인 실행이므로 꼭 필요한 도구만 허용한다. 그 밖의 명령은 자동으로 거부된다.
ALLOWED = ["Read", "Glob", "Grep", "Write", "Edit", "Skill",
           "PowerShell(python run_regression.py *)", "Bash(python run_regression.py *)"]
# Edit 규칙은 Write 등 모든 파일 수정 도구에 적용된다
DENIED = ["Edit(rtl_in/**)", "WebFetch", "WebSearch"]


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def find_claude() -> str | None:
    hit = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if hit:
        return hit
    hits = glob.glob(os.path.expandvars(r"%APPDATA%\Claude\claude-code\*\*\claude.exe"))   # 데스크톱 앱에 포함된 것
    return max(hits, key=os.path.getmtime) if hits else None


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDECODE")}
    env["PYTHONIOENCODING"] = "utf-8"
    if not env.get("VIVADO_BIN") and not shutil.which("xsim"):
        found = [p for d in "CDEFGH" for sub in ("Xilinx/Vivado", "Vivado")
                 for p in glob.glob(f"{d}:/{sub}/*/bin") if glob.glob(f"{p}/xsim*")]
        if found:
            env["VIVADO_BIN"] = max(found, key=lambda p: os.path.basename(os.path.dirname(p))).replace("\\", "/")
    return env


def designs() -> dict[str, list[str]]:
    """이름 -> 파일 목록. RTL 이 하나도 없는 항목은 무시."""
    out = {}
    for entry in sorted(os.listdir(IN)):
        path = os.path.join(IN, entry)
        if os.path.isdir(path):
            stem = entry
            files = [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs]
        elif entry.lower().endswith(RTL_EXT):
            stem = os.path.splitext(entry)[0]
            files = [path] + [os.path.join(IN, stem + e) for e in DOC_EXT]
        else:
            continue
        files = sorted(f for f in files if f.lower().endswith(RTL_EXT + DOC_EXT) and os.path.isfile(f))
        if not any(f.lower().endswith(RTL_EXT) for f in files):
            continue
        name = re.sub(r"\W+", "_", stem, flags=re.ASCII).strip("_") or "dut"
        while name in out:
            name += "_2"
        out[name] = files
    return out


def digest(files: list[str]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(os.path.relpath(f, IN).encode())
        with open(f, "rb") as fp:
            h.update(fp.read())
    return h.hexdigest()


def load_state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def keep_private(name: str) -> None:
    """RTL 과 생성물이 실수로 GitHub 에 올라가지 않게 로컬 제외 목록에 넣는다."""
    path = os.path.join(HERE, ".git", "info", "exclude")
    if not os.path.isdir(os.path.dirname(path)):
        return
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    add = [ln for ln in ("rtl_in/", "rtl_out/", f"projects/{name}/") if ln not in text.splitlines()]
    if add:
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if text.endswith("\n") or not text else "\n") + "\n".join(add) + "\n")


def run_agent(claude: str, name: str, files: list[str], log_path: str) -> int:
    rel = [os.path.relpath(f, HERE).replace("\\", "/") for f in files]
    prompt = (f"/verify-rtl {' '.join(rel)}\n\n"
              f"무인 실행입니다. 프로젝트 폴더는 projects/{name}/ 입니다. 질문하지 말고 불확실한 점은 가정으로 적으세요.\n"
              f"마지막에 4단계 보고 내용을 projects/{name}/REPORT.md 에 저장하세요.\n"
              "VIVADO_BIN 은 이미 설정되어 있습니다. 명령은 `python run_regression.py ...` 형태로만 실행하세요.")
    cmd = [claude, "-p", "--permission-mode", "acceptEdits",
           "--allowedTools", *ALLOWED, "--disallowedTools", *DENIED]
    with open(log_path, "w", encoding="utf-8") as lf:
        p = subprocess.Popen(cmd, cwd=HERE, env=child_env(), stdin=subprocess.PIPE, stdout=lf, stderr=subprocess.STDOUT)
        try:
            p.communicate(prompt.encode("utf-8"), timeout=TIMEOUT_S)
            return p.returncode
        except BaseException as e:                    # 시간 초과나 Ctrl+C: 시뮬레이터까지 함께 종료
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            else:
                p.kill()
            if isinstance(e, subprocess.TimeoutExpired):
                return -1
            raise


def collect(name: str, dst: str, t0: float) -> str:
    """AI 가 남긴 보고서와 엔진 리포트를 결과 폴더로 복사하고 한 줄 결론을 돌려준다."""
    report = os.path.join(HERE, "projects", name, "REPORT.md")
    has_report = os.path.exists(report) and os.path.getmtime(report) >= t0
    if has_report:
        shutil.copy2(report, dst)
    verdict = None
    try:
        with open(os.path.join(HERE, "out", name, "LATEST.txt"), encoding="utf-8") as f:
            run = f.read().strip()
        if os.path.getmtime(os.path.join(run, "results.json")) >= t0:
            for fn in ("report.html", "results.json"):
                shutil.copy2(os.path.join(run, fn), dst)
            with open(os.path.join(run, "results.json"), encoding="utf-8") as f:
                verdict = json.load(f)["stats"]["overall"]
    except (OSError, ValueError, KeyError):
        pass
    if verdict is None:
        return "미완료 (시뮬레이션 결과 없음, ai_log.txt 확인)"
    if not has_report:
        return f"미완료 (시뮬레이션 {verdict}, 설명 보고서 없음)"
    return "통과" if verdict == "PASS" else "불일치 발견 (REPORT.md 확인)"


def verify(claude: str, name: str, files: list[str]) -> str:
    t0 = time.time()
    dst = os.path.join(OUT, name, dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(dst, exist_ok=True)
    keep_private(name)
    before = digest(files)
    log(f"검증 시작: {name} (파일 {len(files)}개). 몇 분에서 수십 분 걸립니다")
    rc = run_agent(claude, name, files, os.path.join(dst, "ai_log.txt"))
    result = collect(name, dst, t0)
    if rc == -1:
        result = "시간 초과, " + result
    elif rc != 0:
        result = f"AI 실행 오류(rc={rc}), " + result
    if not all(os.path.isfile(f) for f in files) or digest(files) != before:
        result += " / 주의: 검증 중에 RTL 이 바뀜"
    log(f"검증 끝: {name} -> {result}  ({(time.time() - t0) / 60:.1f}분)")
    log(f"결과: {dst}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="rtl_in 폴더 감시 -> AI 검증 -> rtl_out")
    ap.add_argument("--once", action="store_true", help="지금 있는 새 RTL 만 처리하고 종료")
    ap.add_argument("--dry-run", action="store_true", help="AI 를 부르지 않고 새 RTL 목록만 표시")
    a = ap.parse_args()
    os.makedirs(IN, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    claude = find_claude()
    if not a.dry_run:
        if not claude:
            print("Claude Code 를 찾을 수 없습니다. 설치하거나 환경변수 CLAUDE_BIN 을 지정하세요.")
            return 2
        if subprocess.run([claude, "auth", "status"], env=child_env(), capture_output=True).returncode != 0:
            print(f'Claude 로그인이 필요합니다. 먼저 실행하세요:\n  & "{claude}" auth login')
            return 2

    log(f"감시 중: {IN}  (Ctrl+C 로 종료)")
    state, seen = load_state(), {}
    while True:
        busy = False
        for name, files in designs().items():
            try:
                h = digest(files)
            except OSError:                           # 복사 중이라 잠긴 파일
                busy = True
                continue
            if state.get(name, {}).get("hash") == h:
                continue
            if seen.get(name, ("", 0))[0] != h:       # 새 파일이거나 아직 바뀌는 중 -> 복사가 끝날 때까지 대기
                seen[name] = (h, time.time())
                log(f"새 RTL 인식: {name}")
            if time.time() - seen[name][1] < SETTLE_S:
                busy = True
                continue
            if a.dry_run:
                log(f"[dry-run] 검증 대상: {name}: {', '.join(os.path.basename(f) for f in files)}")
                state[name] = {"hash": h}             # 메모리에만 기록
                continue
            result = verify(claude, name, files)
            state[name] = {"hash": h, "result": result, "time": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"}
            save_state(state)
        if a.once and not busy:
            return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("감시를 종료했습니다")
