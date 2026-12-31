# -*- coding: utf-8 -*-
"""
Mutation testing (버그 주입 검증).

"테스트가 PASS 했다"는 말은 테스트가 버그를 잡을 능력이 있을 때만 의미가 있다.
그래서 RTL에 일부러 버그(mutant)를 하나씩 넣은 복사본을 만들고 regression 을 돌려,
테스트가 FAIL 로 잡아내는지(killed) 확인한다. 원본 RTL 파일은 절대 수정하지 않는다.

파일은 latin-1 로 읽고 써서 원본 인코딩(CP949 한글 주석 등)을 바이트 그대로 보존한다.
"""
from __future__ import annotations

import os

from .config import Mutation


class MutationError(Exception):
    pass


def make_mutant_rtl(rtl: list[str], mut: Mutation, out_dir: str) -> list[str]:
    """mut.file 만 수정된 복사본으로 바꾼 RTL 목록을 돌려준다."""
    os.makedirs(out_dir, exist_ok=True)
    with open(mut.file, encoding="latin-1", newline="") as f:
        src = f.read()
    # yaml 의 find 문자열은 LF 기준 -> 원본이 CRLF 면 맞춰 준다
    find, repl = mut.find, mut.replace
    if "\r\n" in src and "\n" in find and "\r\n" not in find:
        find, repl = find.replace("\n", "\r\n"), repl.replace("\n", "\r\n")
    count = src.count(find)
    if count != 1:
        raise MutationError(f"mutation '{mut.name}': '{mut.find.strip()}' 가 "
                            f"{os.path.basename(mut.file)} 에 {count}번 나옵니다 (정확히 1번이어야 함)")
    dst = os.path.join(out_dir, os.path.basename(mut.file))
    with open(dst, "w", encoding="latin-1", newline="") as f:
        f.write(src.replace(find, repl))
    return [dst if p == mut.file else p for p in rtl]
