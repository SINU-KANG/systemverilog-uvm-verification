# -*- coding: utf-8 -*-
"""
Vivado 시뮬레이터(xvlog / xelab / xsim) 배치 실행 래퍼.

Windows 의 .bat 래퍼는 '=' 를 인자 구분자로 잘라 버리므로
(+STIM=C:/... 같은 plusarg 가 깨짐) 모든 옵션은 -f <옵션파일> 로 넘긴다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time


class ToolError(Exception):
    def __init__(self, msg: str, log: str = ""):
        super().__init__(msg)
        self.log = log


def _tail(path: str, n: int = 30) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""


def _kill_tree(p: subprocess.Popen) -> None:
    """.bat -> xsim.exe -> xsimk.exe 로 이어진 프로세스를 통째로 종료."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        p.kill()
    p.wait()


def _q(s: str) -> str:
    """옵션 파일 안에서 경로를 안전하게 (슬래시, 공백 있으면 따옴표)."""
    s = s.replace("\\", "/")
    return f'"{s}"' if " " in s else s


class Vivado:
    def __init__(self, bin_dir: str):
        ext = ".bat" if sys.platform == "win32" else ""
        self.xvlog = os.path.join(bin_dir, "xvlog" + ext)
        self.xelab = os.path.join(bin_dir, "xelab" + ext)
        self.xsim = os.path.join(bin_dir, "xsim" + ext)

    def version(self) -> str:
        try:
            out = subprocess.run([self.xsim, "--version"], capture_output=True, text=True,
                                 errors="replace", timeout=60).stdout
            for line in out.splitlines():
                if "Vivado Simulator" in line or "xsim v" in line:
                    return line.strip(" *")
        except (OSError, subprocess.TimeoutExpired):
            pass
        return "unknown"

    def _run(self, tool: str, argfile: str, args: list[str], cwd: str, log: str, timeout: int) -> None:
        with open(os.path.join(cwd, argfile), "w", encoding="utf-8") as f:
            f.write("\n".join(args) + "\n")
        with open(os.path.join(cwd, log), "w", encoding="utf-8", errors="replace") as lf:
            r = subprocess.run([tool, "-f", argfile], cwd=cwd, stdout=lf, stderr=subprocess.STDOUT,
                               timeout=timeout)
        text = _tail(os.path.join(cwd, log), 400)
        if r.returncode != 0 or "ERROR:" in text:
            raise ToolError(f"{os.path.basename(tool)} 실패 (rc={r.returncode})", _tail(os.path.join(cwd, log)))

    # ------------------------------------------------------------------
    def compile(self, build_dir: str, rtl: list[str], tb: list[str], top: str,
                timescale: str = "1ns/1ps", defines: dict | None = None, snapshot: str = "sim",
                include_dirs: list[str] | None = None, uvm: bool = False) -> float:
        """RTL + TB 를 컴파일/엘라보레이션해 snapshot 을 만든다. 걸린 시간(초) 반환."""
        t0 = time.time()
        os.makedirs(build_dir, exist_ok=True)
        defs = [f"-d {k}={v}" if v is not None else f"-d {k}" for k, v in (defines or {}).items()]
        incs = [f"-i {_q(d)}" for d in (include_dirs or [])]
        lib = ["-L uvm"] if uvm else []
        verilog = [p for p in rtl + tb if not p.lower().endswith(".sv")]
        sysv = [p for p in rtl + tb if p.lower().endswith(".sv")]
        if verilog:
            self._run(self.xvlog, "xvlog_v.f", defs + incs + [_q(p) for p in verilog], build_dir, "xvlog_v.log", 600)
        if sysv:
            self._run(self.xvlog, "xvlog_sv.f", ["--sv"] + lib + defs + incs + [_q(p) for p in sysv],
                      build_dir, "xvlog_sv.log", 600)
        # --timescale : `timescale 이 없는 파일(일부 RTL, UVM 패키지)도 1ns/1ps 로 고정
        self._run(self.xelab, "xelab.f",
                  lib + ["--timescale", timescale, "--debug", "off", "--snapshot", snapshot, top],
                  build_dir, "xelab.log", 900)
        return time.time() - t0

    # ------------------------------------------------------------------
    def simulate(self, build_dir: str, snapshot: str, job_dir: str, plusargs: dict,
                 data_files: list[str], timeout: int, sim_opts: list[str] | None = None) -> tuple[int, str, float]:
        """
        snapshot 을 job 폴더로 복사해 독립 실행 (병렬 실행 시 서로 간섭 없음).
        data_files ($readmemh 상대경로 파일) 도 job 폴더로 복사한다.
        반환: (return code, log 경로, 실행 시간). timeout 이면 rc = -1.
        """
        snap_src = os.path.join(build_dir, "xsim.dir", snapshot)
        snap_dst = os.path.join(job_dir, "xsim.dir", snapshot)
        shutil.copytree(snap_src, snap_dst, dirs_exist_ok=True)
        copied = []
        for p in data_files:
            dst = os.path.join(job_dir, os.path.basename(p))
            shutil.copyfile(p, dst)
            copied.append(dst)

        opts = [f"--testplusarg {k}={_q(str(v))}" for k, v in plusargs.items()]
        opts += list(sim_opts or [])            # 예: --sv_seed 7 (UVM / SV constraint random)
        opts += ["--log", "xsim.log"]
        with open(os.path.join(job_dir, "xsim.f"), "w", encoding="utf-8") as f:
            f.write("\n".join(opts) + "\n")

        t0 = time.time()
        p = subprocess.Popen([self.xsim, snapshot, "-R", "-f", "xsim.f"], cwd=job_dir,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            rc = -1
        elapsed = time.time() - t0

        # 용량 절약: snapshot/데이터 복사본 삭제 (로그와 stim/exp 는 남김)
        shutil.rmtree(os.path.join(job_dir, "xsim.dir"), ignore_errors=True)
        for p in copied:
            try:
                os.remove(p)
            except OSError:
                pass
        return rc, os.path.join(job_dir, "xsim.log"), elapsed
