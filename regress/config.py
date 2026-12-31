# -*- coding: utf-8 -*-
"""project.yaml 읽기 + 경로 해석 + 검증."""
from __future__ import annotations

import glob
import os
import shutil
from dataclasses import dataclass, field

import yaml


class ConfigError(Exception):
    pass


@dataclass
class TestSpec:
    name: str
    seeds: list[int]
    tags: list[str] = field(default_factory=list)
    dump: bool = False
    timeout_s: int = 600


@dataclass
class Mutation:
    name: str
    file: str          # 수정할 RTL 파일 (rtl 목록 중 하나)
    find: str
    replace: str
    description: str = ""


@dataclass
class Project:
    name: str
    description: str
    path: str                      # project.yaml 위치
    root: str                      # project.yaml 이 있는 폴더
    vivado_bin: str
    rtl: list[str]
    tb: list[str]
    top: str
    timescale: str
    defines: dict
    data_files: list[str]
    generator: str
    generator_cfg: dict
    tests: list[TestSpec]
    pass_regex: str
    fail_regex: list[str]
    summary_regex: str
    mutations: list[Mutation]
    mutation_tests: list[str]
    jobs: int
    include_dirs: list[str] = field(default_factory=list)
    uvm: bool = False
    unit: str = "항목"             # 리포트에 표시할 비교 단위 (cycle, transaction ...)


def _resolve(root: str, p: str) -> str:
    p = os.path.expandvars(os.path.expanduser(p))
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(root, p))


def _glob_all(root: str, patterns: list[str], what: str) -> list[str]:
    out = []
    for pat in patterns:
        hits = sorted(glob.glob(_resolve(root, pat)))
        if not hits:
            raise ConfigError(f"{what}: '{pat}' 에 해당하는 파일이 없습니다")
        out += hits
    return out


def load(path: str) -> Project:
    path = os.path.abspath(path)
    root = os.path.dirname(path)
    with open(path, encoding="utf-8") as f:
        c = yaml.safe_load(f) or {}

    for key in ("name", "rtl", "tb", "top", "generator", "tests"):
        if key not in c:
            raise ConfigError(f"{path}: '{key}' 항목이 필요합니다")

    # 우선순위: 환경변수 VIVADO_BIN > project.yaml > PATH
    vivado_bin = _resolve(root, os.environ.get("VIVADO_BIN") or c.get("vivado_bin")
                          or os.path.dirname(shutil.which("xsim") or ""))
    if not os.path.isfile(os.path.join(vivado_bin, "xsim.bat")) and \
       not os.path.isfile(os.path.join(vivado_bin, "xsim")):
        raise ConfigError(f"Vivado bin 폴더에 xsim이 없습니다: {vivado_bin} "
                          "(project.yaml 의 vivado_bin 또는 환경변수 VIVADO_BIN 설정)")

    gen_cfg = dict(c.get("generator_cfg") or {})
    for k, v in list(gen_cfg.items()):            # 경로처럼 보이는 값은 절대경로로
        if isinstance(v, str) and ("/" in v or "\\" in v):
            gen_cfg[k] = _resolve(root, v)

    tests = []
    for t in c["tests"]:
        seeds = t.get("seeds", 1)
        seed_list = list(seeds) if isinstance(seeds, list) else list(range(1, int(seeds) + 1))
        tests.append(TestSpec(name=t["name"], seeds=seed_list, tags=list(t.get("tags", [])),
                              dump=bool(t.get("dump", False)), timeout_s=int(t.get("timeout_s", 600))))

    rtl = _glob_all(root, c["rtl"], "rtl")
    mut_entries = list(c.get("mutations") or [])
    if c.get("mutations_from"):                    # 다른 프로젝트의 버그 목록 재사용
        src = _resolve(root, c["mutations_from"])
        if os.path.isfile(src):                    # 비공개 파일이라 없을 수 있음 -> 버그 주입만 생략
            with open(src, encoding="utf-8") as f:
                extra = (yaml.safe_load(f) or {}).get("mutations") or []
            # 파일 경로는 버그 목록이 적힌 yaml 기준
            mut_entries += [{**m, "file": _resolve(os.path.dirname(src), m["file"])} for m in extra]
    muts = []
    for m in mut_entries:
        target = _resolve(root, m["file"])
        if target not in rtl:
            raise ConfigError(f"mutation '{m['name']}': {target} 는 rtl 목록에 없는 파일입니다")
        muts.append(Mutation(name=m["name"], file=target, find=m["find"], replace=m["replace"],
                             description=m.get("description", "")))

    pr = c.get("pass_rule") or {}
    return Project(
        name=c["name"], description=c.get("description", ""), path=path, root=root,
        vivado_bin=vivado_bin,
        rtl=rtl, tb=_glob_all(root, c["tb"], "tb"), top=c["top"],
        timescale=c.get("timescale", "1ns/1ps"), defines=dict(c.get("defines") or {}),
        data_files=_glob_all(root, c.get("data_files") or [], "data_files"),
        generator=_resolve(root, c["generator"]), generator_cfg=gen_cfg, tests=tests,
        pass_regex=pr.get("pass_regex", r"^@@RESULT PASS"),
        fail_regex=list(pr.get("fail_regex", [r"MISMATCH", r"^ERROR", r"Fatal", r"@@RESULT FAIL"])),
        summary_regex=c.get("summary_regex", r"^@@SUMMARY (.*)"),
        mutations=muts, mutation_tests=list(c.get("mutation_tests") or [t.name for t in tests]),
        jobs=int(c.get("jobs", max(1, (os.cpu_count() or 2) // 2))),
        include_dirs=[_resolve(root, p) for p in c.get("include_dirs") or []],
        uvm=bool(c.get("uvm", False)), unit=str(c.get("unit", "항목")),
    )
