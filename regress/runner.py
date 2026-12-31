# -*- coding: utf-8 -*-
"""
Regression 실행 엔진.

  1) RTL + TB 컴파일 (snapshot 1회 생성)
  2) (테스트 x seed) job 목록 생성
  3) job 마다: 자극 생성(Python) -> xsim 실행 -> 로그 판정  ... 병렬
  4) (선택) mutation testing : 버그 주입 RTL 마다 컴파일 + 일부 테스트 -> killed / survived
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field

from .config import Mutation, Project
from .mutate import make_mutant_rtl
from .vivado import ToolError, Vivado

SNAPSHOT = "sim"


@dataclass
class JobResult:
    test: str
    seed: int
    status: str                    # PASS / FAIL / ERROR / TIMEOUT
    job_dir: str
    sim_s: float = 0.0
    gen_s: float = 0.0
    checks: int = 0                # 비교한 항목 수 (pixel, 트랜잭션, cycle ...)
    summary: dict = field(default_factory=dict)
    fail_lines: list = field(default_factory=list)
    coverage: dict = field(default_factory=dict)
    covergroups: dict = field(default_factory=dict)
    description: str = ""
    artifacts: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class MutantResult:
    name: str
    description: str
    file: str
    status: str                    # KILLED / SURVIVED / ERROR
    killed_by: list = field(default_factory=list)
    jobs: list = field(default_factory=list)
    error: str = ""


def load_generator(path: str):
    """프로젝트의 stimulus.py 를 모듈로 불러온다 (같은 폴더의 model.py 도 import 가능하게)."""
    folder = os.path.dirname(path)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location("project_stimulus", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for fn in ("generate",):
        if not hasattr(mod, fn):
            raise AttributeError(f"{path} 에 {fn}() 가 없습니다")
    return mod


def judge(log_path: str, prj: Project) -> tuple[str, dict, list[str]]:
    """로그를 읽어 PASS/FAIL 판정 + @@SUMMARY 파싱 + 실패 줄 수집."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return "ERROR", {}, ["로그 파일 없음"]
    passed = any(re.search(prj.pass_regex, ln) for ln in lines)
    fails = [ln for ln in lines if any(re.search(p, ln) for p in prj.fail_regex)]
    summary = {}
    for ln in lines:
        m = re.search(prj.summary_regex, ln)
        if m:
            for kv in m.group(1).split():
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    summary[k] = int(v) if v.lstrip("-").isdigit() else v
    if passed and not fails:
        return "PASS", summary, []
    if not passed and not fails:
        return "ERROR", summary, ["PASS/FAIL 판정 줄이 로그에 없음 (시뮬레이션 비정상 종료?)"] + lines[-8:]
    return "FAIL", summary, fails[:20]


def log_coverage(log_path: str) -> tuple[dict, dict]:
    """TB 가 출력한 '@@COV <bin>=<hits>' 와 '@@CG <group>=<pct> ...' 를 읽는다 (UVM coverage)."""
    cov, cg = {}, {}
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("@@COV "):
                    name, _, n = ln[6:].strip().rpartition("=")   # bin 이름 안에도 '=' 가 있음
                    if n.isdigit():
                        cov[name] = int(n)
                elif ln.startswith("@@CG "):
                    for kv in ln[5:].split():
                        k, _, v = kv.partition("=")
                        try:
                            cg[k] = float(v)
                        except ValueError:
                            pass
    except OSError:
        pass
    return cov, cg


class Regression:
    def __init__(self, prj: Project, out_dir: str, jobs: int, log=print):
        self.prj = prj
        self.out_dir = out_dir
        self.jobs = jobs
        self.viv = Vivado(prj.vivado_bin)
        self.gen = load_generator(prj.generator)
        self.log = log
        self._lock = threading.Lock()
        self._gen_lock = threading.Lock()

    # ------------------------------------------------------------------
    def compile(self, build_dir: str, rtl: list[str] | None = None) -> float:
        return self.viv.compile(build_dir, rtl or self.prj.rtl, self.prj.tb, self.prj.top,
                                self.prj.timescale, self.prj.defines, SNAPSHOT,
                                self.prj.include_dirs, self.prj.uvm)

    def job_list(self, tests: list[str] | None, seeds: list[int] | None, skip_tags: list[str]):
        out = []
        for t in self.prj.tests:
            if tests and t.name not in tests:
                continue
            if not tests and set(t.tags) & set(skip_tags):
                continue
            for s in (seeds or t.seeds):
                out.append((t, s))
        if tests:
            unknown = set(tests) - {t.name for t in self.prj.tests}
            if unknown:
                raise ValueError(f"project.yaml 에 없는 테스트: {', '.join(sorted(unknown))}")
        return out

    # ------------------------------------------------------------------
    def run_job(self, build_dir: str, jobs_root: str, spec, seed: int) -> JobResult:
        job_dir = os.path.join(jobs_root, f"{spec.name}__s{seed}")
        os.makedirs(job_dir, exist_ok=True)
        res = JobResult(test=spec.name, seed=seed, status="ERROR", job_dir=job_dir)
        try:
            t0 = time.time()
            with self._gen_lock:   # 생성기는 순수 Python(GIL) -> 직렬화해도 손해 없음
                info = self.gen.generate(spec.name, seed, job_dir, self.prj.generator_cfg)
            res.gen_s = time.time() - t0
            res.checks = info.get("checks", info.get("pixels", 0))
            res.coverage = info.get("coverage", {})
            res.description = info.get("description", "")
            plusargs = dict(info["plusargs"])
            if spec.dump and "DUMP" not in plusargs:
                plusargs["DUMP"] = os.path.join(job_dir, "dut_out.mem").replace("\\", "/")

            rc, log_path, res.sim_s = self.viv.simulate(build_dir, SNAPSHOT, job_dir, plusargs,
                                                        self.prj.data_files, spec.timeout_s,
                                                        info.get("sim_opts"))
            if rc == -1:
                res.status, res.fail_lines = "TIMEOUT", [f"{spec.timeout_s}s 초과로 강제 종료"]
            else:
                res.status, res.summary, res.fail_lines = judge(log_path, self.prj)

            # UVM 처럼 TB 가 자극을 만드는 경우: 비교 수 / coverage 는 로그에서
            if not res.checks:
                res.checks = int(res.summary.get("checks", res.summary.get("pixels_out", 0)) or 0)
            if not res.coverage:
                res.coverage, res.covergroups = log_coverage(log_path)

            # 생성기의 사후 검사 (예: Python golden model 로 SV scoreboard 결과 교차 검증)
            if res.status == "PASS" and hasattr(self.gen, "check"):
                errs = self.gen.check(spec.name, seed, job_dir, self.prj.generator_cfg, res.summary) or []
                if errs:
                    res.status, res.fail_lines = "FAIL", ["[cross-check] " + e for e in errs[:20]]

            if spec.dump and hasattr(self.gen, "postprocess"):
                res.artifacts = self.gen.postprocess(spec.name, seed, job_dir, self.prj.generator_cfg) or {}
        except Exception as e:  # 생성기/도구 오류도 결과에 남긴다
            res.status = "ERROR"
            res.error = f"{type(e).__name__}: {e}"
            res.fail_lines = traceback.format_exc().splitlines()[-6:]
        with open(os.path.join(job_dir, "result.json"), "w", encoding="utf-8") as f:
            json.dump(asdict(res), f, ensure_ascii=False, indent=2)
        return res

    def run_jobs(self, build_dir: str, jobs_root: str, job_specs, label: str = "") -> list[JobResult]:
        results = []
        total = len(job_specs)
        with ThreadPoolExecutor(max_workers=self.jobs) as ex:
            futs = {ex.submit(self.run_job, build_dir, jobs_root, t, s): (t, s) for t, s in job_specs}
            for i, fut in enumerate(as_completed(futs), 1):
                r = fut.result()
                results.append(r)
                mark = {"PASS": "PASS", "FAIL": "FAIL", "TIMEOUT": "TIME", "ERROR": "ERR "}[r.status]
                extra = ""
                if r.summary.get("mismatch"):
                    extra = f"  mismatch={r.summary['mismatch']}"
                elif r.status != "PASS" and r.fail_lines:
                    extra = "  " + r.fail_lines[0][:70]
                with self._lock:
                    self.log(f"  [{i:>3}/{total}] {mark}  {label}{r.test:<15} seed={r.seed:<4} "
                             f"{r.checks:>7} {self.prj.unit}  {r.sim_s:5.1f}s{extra}")
        order = {(t.name, s): k for k, (t, s) in enumerate(job_specs)}
        return sorted(results, key=lambda r: order[(r.test, r.seed)])

    # ------------------------------------------------------------------
    def run_mutation(self, mut: Mutation, root: str, job_specs) -> MutantResult:
        mres = MutantResult(name=mut.name, description=mut.description,
                            file=os.path.basename(mut.file), status="ERROR")
        mdir = os.path.join(root, mut.name)
        try:
            rtl = make_mutant_rtl(self.prj.rtl, mut, os.path.join(mdir, "rtl"))
            self.compile(os.path.join(mdir, "build"), rtl)
        except (ToolError, Exception) as e:
            mres.error = f"{e}\n{getattr(e, 'log', '')}"[-1500:]
            self.log(f"  [mutant] ERR   {mut.name:<22} {str(e)[:60]}")
            return mres
        # mutant 하나 안에서는 job 을 순차 실행 (mutant 끼리 병렬)
        for spec, seed in job_specs:
            r = self.run_job(os.path.join(mdir, "build"), os.path.join(mdir, "jobs"), spec, seed)
            mres.jobs.append({"test": r.test, "seed": r.seed, "status": r.status,
                              "first_fail": (r.fail_lines or [""])[0]})
            if r.status != "PASS":
                mres.killed_by.append(f"{r.test}/s{r.seed}")
        mres.status = "KILLED" if mres.killed_by else "SURVIVED"
        self.log(f"  [mutant] {mres.status:<8} {mut.name:<22} "
                 f"{'killed by ' + ', '.join(mres.killed_by[:4]) if mres.killed_by else '테스트가 버그를 못 잡음!'}")
        return mres

    def run_mutations(self, root: str, names: list[str] | None, seed: int = 1) -> list[MutantResult]:
        muts = [m for m in self.prj.mutations if not names or m.name in names]
        specs = [(t, seed) for t in self.prj.tests if t.name in self.prj.mutation_tests]
        out = []
        with ThreadPoolExecutor(max_workers=max(1, self.jobs)) as ex:
            futs = [ex.submit(self.run_mutation, m, root, specs) for m in muts]
            for f in futs:
                out.append(f.result())
        return out
