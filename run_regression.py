# -*- coding: utf-8 -*-
"""
RTL regression 러너 (Vivado xsim).

사용 예:
  python run_regression.py projects/my_dut/project.yaml               # 전체 (long 태그 포함)
  python run_regression.py projects/my_dut/project.yaml --quick       # long 태그 테스트 제외
  python run_regression.py projects/my_dut/project.yaml --tests smoke --seed 7   # 실패 재현
  python run_regression.py projects/my_dut/project.yaml --mutants     # + 버그 주입 검증
  python run_regression.py projects/my_dut/project.yaml --list
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import platform
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from regress import config, report  # noqa: E402
from regress.runner import Regression  # noqa: E402
from regress.vivado import ToolError  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    ap = argparse.ArgumentParser(description="Vivado xsim regression runner")
    ap.add_argument("config", help="project.yaml 경로")
    ap.add_argument("--tests", help="실행할 테스트 (쉼표 구분). 생략 시 전체")
    ap.add_argument("--seed", type=int, action="append", help="이 seed 만 실행 (여러 번 지정 가능)")
    ap.add_argument("--seeds", type=int, help="모든 테스트를 seed 1..N 으로 실행")
    ap.add_argument("--base-seed", type=int, default=1, help="--seeds 와 함께: 시작 seed (야간 실행 때 날짜 등)")
    ap.add_argument("-j", "--jobs", type=int, help="병렬 시뮬레이션 수")
    ap.add_argument("--quick", action="store_true", help="tags: [long] 테스트 제외")
    ap.add_argument("--mutants", nargs="?", const="all", help="mutation testing 실행 (이름 쉼표 구분, 생략 시 전체)")
    ap.add_argument("--only-mutants", action="store_true", help="regression 은 건너뛰고 mutation 만")
    ap.add_argument("--out", help="결과 폴더 (기본: out/<project>/<시각>)")
    ap.add_argument("--list", action="store_true", help="테스트/mutation 목록만 출력")
    a = ap.parse_args()

    try:
        prj = config.load(a.config)
    except config.ConfigError as e:
        print(f"[설정 오류] {e}")
        return 2

    if a.list:
        print(f"{prj.name}: {prj.description}\n\n테스트:")
        for t in prj.tests:
            print(f"  {t.name:<16} seeds={t.seeds} {'tags=' + ','.join(t.tags) if t.tags else ''}")
        print("\nmutations:")
        for m in prj.mutations:
            print(f"  {m.name:<24} {os.path.basename(m.file):<32} {m.description}")
        return 0

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.abspath(a.out or os.path.join(HERE, "out", prj.name, stamp))
    os.makedirs(out_dir, exist_ok=True)
    jobs = a.jobs or prj.jobs
    reg = Regression(prj, out_dir, jobs)
    t_start = time.time()

    print(f"== {prj.name} regression  ->  {out_dir}")
    results, mutants = [], []
    tests = [t.strip() for t in a.tests.split(",")] if a.tests else None
    seeds = a.seed or (list(range(a.base_seed, a.base_seed + a.seeds)) if a.seeds else None)

    if not a.only_mutants:
        try:
            specs = reg.job_list(tests, seeds, ["long"] if a.quick else [])
        except ValueError as e:
            print(f"[오류] {e}")
            return 2
        print(f"-- compile ({len(prj.rtl)} RTL + {len(prj.tb)} TB)")
        try:
            sec = reg.compile(os.path.join(out_dir, "build"))
        except ToolError as e:
            print(f"[컴파일 실패] {e}\n{e.log}")
            return 3
        print(f"   ok ({sec:.1f}s)")
        print(f"-- simulate {len(specs)} jobs, 병렬 {jobs}")
        results = reg.run_jobs(os.path.join(out_dir, "build"), os.path.join(out_dir, "jobs"), specs)

    if (a.mutants or a.only_mutants) and not prj.mutations:
        print("[오류] 버그 목록이 없어 mutation testing 을 실행할 수 없습니다 (project.yaml 의 mutations_from 확인)")
        return 2

    if a.mutants or a.only_mutants:
        names = None if (a.mutants in (None, "all")) else [n.strip() for n in a.mutants.split(",")]
        print(f"-- mutation testing ({len(names) if names else len(prj.mutations)} mutants x "
              f"{len(prj.mutation_tests)} tests)")
        mutants = reg.run_mutations(os.path.join(out_dir, "mutants"), names)

    bins = reg.gen.coverage_bins() if hasattr(reg.gen, "coverage_bins") else []
    meta = {"project": prj.name, "description": prj.description, "started": stamp,
            "wall_s": time.time() - t_start, "jobs": jobs, "simulator": reg.viv.version(),
            "host": f"{platform.system()} {platform.release()}",
            "unit": prj.unit, "config_rel": os.path.relpath(prj.path, HERE).replace("\\", "/")}
    st = report.write_all(out_dir, meta, results, mutants, bins)

    try:
        with open(os.path.join(HERE, "out", prj.name, "LATEST.txt"), "w", encoding="utf-8") as f:
            f.write(out_dir + "\n")
    except OSError:
        pass

    print("\n== 결과")
    if results:
        print(f"   job      : {st['PASS']}/{st['jobs']} PASS  (FAIL {st['FAIL']}, TIMEOUT {st['TIMEOUT']}, ERROR {st['ERROR']})")
        print(f"   비교 수  : {st['checks']:,} {prj.unit}")
        if st["coverage_pct"] is not None:
            print(f"   coverage : {st['coverage_hit']}/{st['coverage_bins']} bins ({st['coverage_pct']}%)")
    if mutants:
        print(f"   mutation : {st['mutants_killed']}/{st['mutants']} killed ({st['mutation_score_pct']}%)")
    print(f"   시간     : {meta['wall_s']:.0f}s")
    print(f"   리포트   : {os.path.join(out_dir, 'report.html')}")
    print(f"   OVERALL  : {st['overall']}")
    return 0 if st["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
