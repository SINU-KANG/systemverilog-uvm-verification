# -*- coding: utf-8 -*-
"""결과를 results.json / report.md / report.html 로 정리."""
from __future__ import annotations

import html
import json
import os
from dataclasses import asdict


def merge_coverage(results, bins: list[str]) -> dict:
    cov = {b: {"hits": 0, "tests": set()} for b in bins}
    for r in results:
        for b, n in r.coverage.items():
            cov.setdefault(b, {"hits": 0, "tests": set()})
            cov[b]["hits"] += n
            if n:
                cov[b]["tests"].add(r.test)
    return cov


def _rel(path: str, base: str) -> str:
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def write_all(out_dir: str, meta: dict, results, mutants, bins: list[str]) -> dict:
    cov = merge_coverage(results, bins) if bins else {}
    covered = sum(1 for b in bins if cov[b]["hits"] > 0)
    counts = {s: sum(1 for r in results if r.status == s) for s in ("PASS", "FAIL", "TIMEOUT", "ERROR")}
    killed = sum(1 for m in mutants if m.status == "KILLED")
    stats = {
        "jobs": len(results), **counts,
        "checks": sum(r.checks for r in results),
        "sim_s_total": round(sum(r.sim_s for r in results), 1),
        "coverage_pct": round(100 * covered / len(bins), 1) if bins else None,
        "coverage_bins": len(bins), "coverage_hit": covered,
        "mutants": len(mutants), "mutants_killed": killed,
        "mutation_score_pct": round(100 * killed / len(mutants), 1) if mutants else None,
    }
    ran_something = bool(results) or bool(mutants)
    overall = "PASS" if ran_something and counts["PASS"] == len(results) and killed == len(mutants) else "FAIL"
    stats["overall"] = overall

    data = {"meta": meta, "stats": stats,
            "results": [asdict(r) for r in results],
            "mutants": [asdict(m) for m in mutants],
            "coverage": {b: {"hits": v["hits"], "tests": sorted(v["tests"])} for b, v in cov.items()}}
    with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    _write_md(out_dir, meta, stats, results, mutants, cov, bins)
    _write_html(out_dir, meta, stats, results, mutants, cov, bins)
    return stats


# ----------------------------------------------------------------------------
def _repro(meta, r) -> str:
    return f"python run_regression.py {meta['config_rel']} --tests {r.test} --seed {r.seed}"


def _write_md(out_dir, meta, st, results, mutants, cov, bins):
    L = [f"# Regression report - {meta['project']}", "",
         f"- 실행 시각: {meta['started']}  (총 {meta['wall_s']:.0f}s, 병렬 {meta['jobs']})",
         f"- 시뮬레이터: {meta['simulator']}",
         f"- 결과: **{st['overall']}**  |  job {st['jobs']} (PASS {st['PASS']}, FAIL {st['FAIL']}, "
         f"TIMEOUT {st['TIMEOUT']}, ERROR {st['ERROR']})  |  비교한 {meta['unit']} {st['checks']:,}"]
    if bins:
        L.append(f"- Functional coverage: {st['coverage_hit']}/{st['coverage_bins']} bins "
                 f"({st['coverage_pct']}%)")
    if mutants:
        L.append(f"- Mutation score: {st['mutants_killed']}/{st['mutants']} ({st['mutation_score_pct']}%)")
    L += ["", "| test | seed | 결과 | 비교 수 | mismatch | latency | sim(s) |", "|---|---|---|---|---|---|---|"]
    for r in results:
        s = r.summary
        lat = f"{s.get('latency_min', '-')}" if s.get("latency_min") == s.get("latency_max") \
            else f"{s.get('latency_min', '-')}~{s.get('latency_max', '-')}"
        L.append(f"| {r.test} | {r.seed} | {r.status} | {r.checks:,} | {s.get('mismatch', '-')} | {lat} | {r.sim_s:.1f} |")
    bad = [r for r in results if r.status != "PASS"]
    if bad:
        L += ["", "## 실패 상세"]
        for r in bad:
            L += ["", f"### {r.test} seed={r.seed} - {r.status}", f"재현: `{_repro(meta, r)}`", "```"]
            L += (r.fail_lines or [r.error])[:10] + ["```"]
    if mutants:
        L += ["", "## Mutation testing (버그 주입)", "", "| mutant | 파일 | 내용 | 결과 | 잡아낸 테스트 |",
              "|---|---|---|---|---|"]
        for m in mutants:
            L.append(f"| {m.name} | {m.file} | {m.description} | {m.status} | {', '.join(m.killed_by) or '-'} |")
    if bins:
        miss = [b for b in bins if cov[b]["hits"] == 0]
        L += ["", f"## Coverage 미달 bin ({len(miss)})", ""] + ([f"- {b}" for b in miss] or ["- 없음"])
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


# ----------------------------------------------------------------------------
_CSS = """
:root{--ok:#1a7f37;--bad:#cf222e;--warn:#9a6700;--mut:#57606a;--line:#d0d7de;--bg:#f6f8fa}
*{box-sizing:border-box}body{font:14px/1.5 -apple-system,'Segoe UI','Malgun Gothic',sans-serif;margin:0;color:#1f2328;background:#fff}
main{max-width:1100px;margin:0 auto;padding:28px 24px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.meta{color:var(--mut);font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:20px 0}
.card{border:1px solid var(--line);border-radius:8px;padding:12px 14px;background:var(--bg)}
.card b{display:block;font-size:24px;font-variant-numeric:tabular-nums}.card span{color:var(--mut);font-size:12px}
.PASS,.KILLED{color:var(--ok);font-weight:600}.FAIL,.ERROR,.TIMEOUT,.SURVIVED{color:var(--bad);font-weight:600}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{background:var(--bg);font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}
code,pre{font:12px/1.45 Consolas,monospace}pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:10px;overflow:auto;margin:6px 0 14px}
.bar{height:8px;background:#eaeef2;border-radius:4px;overflow:hidden;min-width:80px}.bar i{display:block;height:100%;background:var(--ok)}
.bins{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:4px 14px;font-size:12px}
.bins div{display:flex;justify-content:space-between;border-bottom:1px dotted var(--line)}.bins .miss{color:var(--bad);font-weight:600}
.imgs{display:flex;gap:14px;flex-wrap:wrap}.imgs figure{margin:0}.imgs img{max-width:340px;border:1px solid var(--line);image-rendering:pixelated}
.imgs figcaption{font-size:12px;color:var(--mut)}
"""


def _write_html(out_dir, meta, st, results, mutants, cov, bins):
    e = html.escape
    o = [f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>Regression - {e(meta['project'])}</title>",
         f"<style>{_CSS}</style></head><body><main>",
         f"<h1>Regression report: {e(meta['project'])} <span class='{st['overall']}'>{st['overall']}</span></h1>",
         f"<div class='meta'>{e(meta['description'])}<br>{e(meta['started'])} · {e(meta['simulator'])} · "
         f"총 {meta['wall_s']:.0f}s (병렬 {meta['jobs']}) · {e(meta['host'])}</div>",
         "<div class='cards'>",
         f"<div class='card'><b class='{ 'PASS' if st['PASS'] == st['jobs'] else 'FAIL'}'>{st['PASS']}/{st['jobs']}</b><span>PASS job</span></div>",
         f"<div class='card'><b>{st['checks']:,}</b><span>비교한 {e(meta['unit'])}</span></div>"]
    if bins:
        o.append(f"<div class='card'><b>{st['coverage_pct']}%</b><span>functional coverage "
                 f"({st['coverage_hit']}/{st['coverage_bins']} bin)</span></div>")
    if mutants:
        o.append(f"<div class='card'><b class='{'PASS' if st['mutants_killed'] == st['mutants'] else 'FAIL'}'>"
                 f"{st['mutants_killed']}/{st['mutants']}</b><span>주입한 버그 검출 (mutation)</span></div>")
    o.append(f"<div class='card'><b>{st['sim_s_total']:.0f}s</b><span>시뮬레이션 누적 시간</span></div></div>")

    # job table
    has_cg = any(r.covergroups for r in results)
    o.append("<h2>테스트 결과</h2><table><tr><th>test</th><th>seed</th><th>결과</th><th>설명</th>"
             "<th>비교 수</th><th>mismatch</th><th>latency</th>"
             + ("<th>covergroup %</th>" if has_cg else "") + "<th>sim(s)</th><th>log</th></tr>")
    for r in results:
        s = r.summary
        lat = str(s.get("latency_min", "-")) if s.get("latency_min") == s.get("latency_max") \
            else f"{s.get('latency_min')}~{s.get('latency_max')}"
        log = _rel(os.path.join(r.job_dir, "xsim.log"), out_dir)
        cg = " / ".join(f"{v:.0f}" for v in r.covergroups.values()) if r.covergroups else "-"
        o.append(f"<tr><td>{e(r.test)}</td><td class='n'>{r.seed}</td><td class='{r.status}'>{r.status}</td>"
                 f"<td>{e(r.description)}</td><td class='n'>{r.checks:,}</td><td class='n'>{s.get('mismatch', '-')}</td>"
                 f"<td class='n'>{lat}</td>"
                 + (f"<td class='n' title='{e(', '.join(r.covergroups))}'>{cg}</td>" if has_cg else "")
                 + f"<td class='n'>{r.sim_s:.1f}</td><td><a href='{e(log)}'>log</a></td></tr>")
    o.append("</table>")

    bad = [r for r in results if r.status != "PASS"]
    if bad:
        o.append("<h2>실패 상세</h2>")
        for r in bad:
            o.append(f"<h3 class='{r.status}'>{e(r.test)} seed={r.seed}: {r.status}</h3>"
                     f"<div>재현 명령: <code>{e(_repro(meta, r))}</code></div>"
                     f"<pre>{e(chr(10).join((r.fail_lines or [r.error])[:12]))}</pre>")

    imgs = [r for r in results if r.artifacts]
    if imgs:
        o.append("<h2>결과 이미지</h2>")
        for r in imgs:
            o.append(f"<div class='imgs'>")
            for label, p in r.artifacts.items():
                o.append(f"<figure><img src='{e(_rel(p, out_dir))}' alt='{e(label)}'><figcaption>{e(r.test)} · {e(label)}</figcaption></figure>")
            o.append("</div>")

    if mutants:
        o.append("<h2>Mutation testing: 버그를 일부러 넣었을 때 테스트가 잡아내는가</h2>"
                 "<table><tr><th>mutant</th><th>파일</th><th>주입한 버그</th><th>결과</th><th>잡아낸 테스트</th></tr>")
        for m in mutants:
            o.append(f"<tr><td><code>{e(m.name)}</code></td><td>{e(m.file)}</td><td>{e(m.description)}</td>"
                     f"<td class='{m.status}'>{m.status}</td><td>{e(', '.join(m.killed_by)) or e(m.error[:200]) or '-'}</td></tr>")
        o.append("</table>")

    if bins:
        o.append(f"<h2>Functional coverage ({st['coverage_hit']}/{st['coverage_bins']})</h2><div class='bins'>")
        for b in bins:
            h = cov[b]["hits"]
            o.append(f"<div class='{'' if h else 'miss'}'><span>{e(b)}</span><span>{h:,}</span></div>")
        o.append("</div>")

    o.append("</main></body></html>")
    with open(os.path.join(out_dir, "report.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(o))
