# SystemVerilog/UVM RTL Verification Automation Environment

**English** | [한국어](#한국어)

A general-purpose regression runner that executes SystemVerilog self-checking testbenches and UVM 1.2 testbenches
in parallel across every **test × seed** combination and summarizes the results in an HTML report.
It runs on Vivado xsim and Python.

Drop RTL into a folder and an AI agent builds and runs the UVM environment for you, or connect your own testbench
through a `project.yaml` file. No sample RTL or testbench is included.

- Compiles once, then runs all test × seed jobs in parallel
- Judges each job from its log (PASS / FAIL / TIMEOUT / ERROR) and prints a command to reproduce failures
- Merges functional coverage across seeds and highlights bins that were never hit
- **Mutation testing**: injects bugs into a copy of the RTL to check that the tests really catch them

## AI verification: drop RTL into a folder

A folder watcher detects new RTL and calls an AI agent (Claude Code), which reads the design, writes a UVM environment,
runs it, and leaves a report. No testbench is needed.

```
rtl_in/my_dut.v  →  watcher  →  AI agent  →  UVM environment + simulation  →  rtl_out/my_dut/<timestamp>/
```

1. Install [Claude Code](https://code.claude.com/docs) and sign in once with `claude auth login`.
2. Run `start_watch.bat` (or `python watch_rtl.py`) and keep the window open.
3. Put the RTL in `rtl_in/`: a single file as is, or a folder for a multi-file design.
4. Optionally add a specification as `.md` or `.txt` (same name as the RTL file, or inside the folder). Recommended.
5. Read the results in `rtl_out/<name>/<timestamp>/`: `REPORT.md` (findings, cause, suggested fix) and `report.html` (numbers).

Good to know:

- The agent never edits your RTL. It reports suspected bugs and leaves the result as FAIL.
- Without a specification, expected behavior comes from RTL comments and the code itself. Items inferred only from code are
  listed separately in the report and need your review. A PASS covers only what was checked.
- Each design uses your Claude quota and can take from several minutes to an hour. Watching alone uses none.
- `rtl_in/`, `rtl_out/`, `projects/` and `out/` are in `.gitignore`, so your RTL is not committed. The agent does send the RTL
  to Claude for analysis, so check your confidentiality rules first.
- Inside Claude Code you can also run `/verify-rtl <RTL path>` directly.

## Structure

```
├─ watch_rtl.py          Folder watcher that calls the AI agent (start_watch.bat runs it)
├─ .claude/skills/       Instructions the agent follows (/verify-rtl, in Korean)
├─ run_regression.py     CLI
├─ nightly.bat           Example nightly run for Windows (uses the date as the seed)
└─ regress/
   ├─ config.py          Loads project.yaml and validates paths
   ├─ vivado.py          Runs xvlog / xelab / xsim in batch mode
   ├─ runner.py          Parallel jobs, pass/fail judgment, mutation runs
   ├─ mutate.py          Creates RTL copies with injected bugs (originals are never modified)
   └─ report.py          HTML / Markdown / JSON reports
```

## Usage

Requirements: Vivado 2019.2 or later (xsim), Python 3.10 or later

```powershell
pip install -r requirements.txt
$env:VIVADO_BIN = "C:/Xilinx/Vivado/2022.1/bin"    # change to your install path

python run_regression.py projects/my_dut/project.yaml --list               # list tests and mutations
python run_regression.py projects/my_dut/project.yaml                      # run everything
python run_regression.py projects/my_dut/project.yaml --quick              # skip tests tagged "long"
python run_regression.py projects/my_dut/project.yaml --mutants            # also run mutation testing
python run_regression.py projects/my_dut/project.yaml --tests smoke --seed 7    # reproduce a failure
```

- Results are saved to `out/<project>/<timestamp>/report.html`, with a log for each job.
- Exit codes: 0 PASS, 1 FAIL, 2 configuration error, 3 compile failure. They can be used directly in CI or a task scheduler.
- Console messages and reports are currently in Korean.

## Connecting your own testbench

Prepare the following three items in `projects/<name>/`. Paths are absolute or relative to `project.yaml`.

### 1. project.yaml

```yaml
name: my_dut
uvm: true                        # UVM testbenches only; adds -L uvm to xvlog/xelab
unit: transaction                # unit of comparison shown in the report

rtl: [rtl/*.v]
tb:  [tb/my_if.sv, tb/my_pkg.sv, tb/tb_top.sv]    # in compile order
include_dirs: [tb]
top: tb_top
timescale: 1ns/1ps
data_files: []                   # files read by $readmemh, etc.

generator: stimulus.py
tests:
  - { name: smoke,  seeds: 3 }
  - { name: stress, seeds: 10, tags: [long], timeout_s: 900 }

pass_rule:
  pass_regex: '^@@RESULT PASS'
  fail_regex: ['^UVM_(ERROR|FATAL)\s+(?!:)', '@@RESULT FAIL', 'Fatal', '^ERROR']

mutations:                       # optional; run with --mutants
  - name: bug_name
    file: rtl/my_dut.v
    find: "original code (must appear exactly once in the file)"
    replace: "code with the bug"
    description: "what the bug does"
```

The mutation list can also be kept in a separate file with `mutations_from: <other yaml>`.

### 2. stimulus.py

`generate(test, seed, outdir, cfg)` returns the following dict.

| Key | Description |
|---|---|
| `plusargs` | Plusargs passed to the simulator; include `UVM_TESTNAME` for UVM (required) |
| `sim_opts` | Extra xsim options, e.g. `["--sv_seed 7"]` |
| `checks` | Number of items compared |
| `coverage` | `{bin name: hit count}` |
| `description` | Description shown in the report |

Optional functions: `coverage_bins()` (full bin list), `check()` (extra checks after simulation), `postprocess()` (result images)

### 3. Testbench

The runner reads these lines from the simulation log.

| Output | Meaning |
|---|---|
| `@@RESULT PASS` / `@@RESULT FAIL` | Verdict (required) |
| `@@SUMMARY checks=100 mismatch=0` | Summary shown in the report |
| `@@COV <bin>=<hits>` | Functional coverage, merged across all seeds |
| `@@CG <covergroup>=<percent>` | Covergroup coverage |

## Implementation notes

- **Parallel isolation**: the snapshot is copied into each job folder, so xsim runs never conflict over files.
- **The `=` problem in Windows `.bat` files**: `xsim.bat` splits arguments such as `+FILE=C:/...` at `=`, so all options are passed through an `-f` option file.
- **timescale**: fixed with `xelab --timescale`, so files without a timescale do not change results or break UVM elaboration.
- **UVM verdict**: the regex matches only errors that were actually reported and ignores the final summary line `UVM_ERROR :    0`.
- **Encoding**: mutated copies keep the original bytes, including non-UTF-8 comments.
- A Linux code path exists, but the runner has only been tested on Windows.

---

## 한국어

SystemVerilog 자가검사 테스트벤치와 UVM 1.2 테스트벤치를 **테스트 × seed** 조합으로 병렬 실행하고,
결과를 HTML 리포트로 정리하는 범용 regression 러너입니다. Vivado xsim과 Python으로 동작합니다.

폴더에 RTL을 넣으면 AI가 UVM 환경을 만들어 돌려 주고, 직접 만든 테스트벤치를 `project.yaml`로 연결할 수도 있습니다.
예제 RTL이나 테스트벤치는 들어 있지 않습니다.

- 컴파일 1회 후 테스트 × seed job을 병렬 실행
- 로그 기반 자동 판정(PASS / FAIL / TIMEOUT / ERROR)과 실패 재현 명령 표시
- functional coverage 합산, 한 번도 실행되지 않은 bin 표시
- **버그 주입(mutation testing)**: RTL 복사본에 버그를 넣어 테스트가 실제로 잡아내는지 확인

### AI 검증: 폴더에 RTL 넣기

폴더 감시 프로그램이 새 RTL을 인식하면 AI(Claude Code)를 불러 설계를 읽고, UVM 환경을 만들어 돌리고, 보고서를 남깁니다.
테스트벤치를 준비하지 않아도 됩니다.

```
rtl_in/my_dut.v  →  감시 프로그램  →  AI  →  UVM 환경 생성 + 시뮬레이션  →  rtl_out/my_dut/<시각>/
```

1. [Claude Code](https://code.claude.com/docs)를 설치하고 `claude auth login`으로 한 번 로그인합니다.
2. `start_watch.bat`(또는 `python watch_rtl.py`)을 실행하고 창을 켜 둡니다.
3. `rtl_in/`에 RTL을 넣습니다. 파일 하나면 그대로, 여러 개면 폴더째 넣습니다.
4. 동작을 적은 스펙을 `.md`나 `.txt`로 함께 넣으면 더 정확합니다(RTL과 같은 이름, 또는 폴더 안). 추천합니다.
5. `rtl_out/<이름>/<시각>/`에서 `REPORT.md`(버그 의심, 원인, 수정 제안)와 `report.html`(수치)을 봅니다.

알아둘 점:

- AI는 RTL을 고치지 않습니다. 버그가 의심되면 보고하고 결과를 FAIL로 남깁니다.
- 스펙이 없으면 RTL 주석과 코드에서 기대 동작을 정합니다. 코드만 보고 추정한 항목은 보고서에 따로 표시되니 직접 확인해야 합니다.
  PASS는 확인한 범위에서 문제가 없었다는 뜻입니다.
- 설계마다 Claude 사용량이 들고, 몇 분에서 한 시간까지 걸릴 수 있습니다. 감시만 할 때는 사용량이 들지 않습니다.
- `rtl_in/`, `rtl_out/`, `projects/`, `out/`은 `.gitignore`에 있어 RTL이 커밋되지 않습니다. 다만 분석을 위해 RTL 내용이
  Claude로 전송되므로, 보안 규정을 먼저 확인하세요.
- Claude Code 안에서 `/verify-rtl <RTL 경로>`로 직접 실행할 수도 있습니다.

### 구성

```
├─ watch_rtl.py          AI를 부르는 폴더 감시 프로그램 (start_watch.bat으로 실행)
├─ .claude/skills/       AI가 따르는 검증 지침 (/verify-rtl)
├─ run_regression.py     CLI
├─ nightly.bat           Windows 야간 실행 예시 (날짜를 seed로 사용)
└─ regress/
   ├─ config.py          project.yaml 로딩과 경로 검증
   ├─ vivado.py          xvlog / xelab / xsim 배치 실행
   ├─ runner.py          job 병렬 실행, 판정, 버그 주입 실행
   ├─ mutate.py          버그를 넣은 RTL 복사본 생성 (원본은 수정하지 않음)
   └─ report.py          HTML / Markdown / JSON 리포트
```

### 사용법

준비물: Vivado 2019.2 이상(xsim), Python 3.10 이상

```powershell
pip install -r requirements.txt
$env:VIVADO_BIN = "C:/Xilinx/Vivado/2022.1/bin"    # 설치 위치에 맞게 수정

python run_regression.py projects/my_dut/project.yaml --list               # 테스트와 버그 목록
python run_regression.py projects/my_dut/project.yaml                      # 전체 실행
python run_regression.py projects/my_dut/project.yaml --quick              # long 태그 테스트 제외
python run_regression.py projects/my_dut/project.yaml --mutants            # + 버그 주입
python run_regression.py projects/my_dut/project.yaml --tests smoke --seed 7    # 실패 재현
```

- 결과는 `out/<project>/<시각>/report.html`에 저장되고, job마다 로그가 남습니다.
- 종료 코드는 PASS 0, FAIL 1, 설정 오류 2, 컴파일 실패 3입니다. CI나 작업 스케줄러에 연결할 수 있습니다.

### 직접 만든 테스트벤치 연결하기

`projects/<이름>/`에 아래 세 가지를 준비합니다. 경로는 `project.yaml` 기준 상대경로나 절대경로를 씁니다.

#### 1. project.yaml

```yaml
name: my_dut
uvm: true                        # UVM TB일 때만. xvlog/xelab에 -L uvm 추가
unit: transaction                # 리포트에 표시할 비교 단위

rtl: [rtl/*.v]
tb:  [tb/my_if.sv, tb/my_pkg.sv, tb/tb_top.sv]    # 컴파일 순서대로
include_dirs: [tb]
top: tb_top
timescale: 1ns/1ps
data_files: []                   # $readmemh 등으로 읽는 파일

generator: stimulus.py
tests:
  - { name: smoke,  seeds: 3 }
  - { name: stress, seeds: 10, tags: [long], timeout_s: 900 }

pass_rule:
  pass_regex: '^@@RESULT PASS'
  fail_regex: ['^UVM_(ERROR|FATAL)\s+(?!:)', '@@RESULT FAIL', 'Fatal', '^ERROR']

mutations:                       # 선택: --mutants로 실행
  - name: bug_name
    file: rtl/my_dut.v
    find: "원본 코드 (파일에 정확히 한 번 나와야 함)"
    replace: "버그를 넣은 코드"
    description: "버그 설명"
```

버그 목록은 `mutations_from: <다른 yaml>`로 따로 둘 수도 있습니다.

#### 2. stimulus.py

`generate(test, seed, outdir, cfg)`가 다음 dict를 반환합니다.

| key | 내용 |
|---|---|
| `plusargs` | 시뮬레이터에 넘길 plusarg. UVM이면 `UVM_TESTNAME` 포함 (필수) |
| `sim_opts` | 추가 xsim 옵션 (예: `["--sv_seed 7"]`) |
| `checks` | 비교할 항목 수 |
| `coverage` | `{bin 이름: 횟수}` |
| `description` | 리포트에 표시할 설명 |

선택 함수: `coverage_bins()`(전체 bin 목록), `check()`(시뮬레이션 뒤 추가 검사), `postprocess()`(결과 이미지)

#### 3. 테스트벤치

로그에 다음 줄을 출력하면 러너가 읽습니다.

| 출력 | 의미 |
|---|---|
| `@@RESULT PASS` / `@@RESULT FAIL` | 판정 (필수) |
| `@@SUMMARY checks=100 mismatch=0` | 리포트에 표시할 요약 |
| `@@COV <bin>=<횟수>` | functional coverage. seed 전체를 합산 |
| `@@CG <covergroup>=<퍼센트>` | covergroup 달성률 |

### 구현 메모

- **병렬 격리**: snapshot을 job 폴더로 복사해 실행하므로 xsim끼리 파일이 충돌하지 않습니다.
- **Windows `.bat`의 `=` 문제**: `xsim.bat`이 `+FILE=C:/...`의 `=`를 인자 구분자로 자르므로 모든 옵션을 `-f` 옵션 파일로 넘깁니다.
- **timescale**: timescale이 없는 파일 때문에 결과가 달라지거나 UVM elaboration이 실패하지 않도록 `xelab --timescale`로 고정합니다.
- **UVM 판정**: UVM이 마지막에 출력하는 요약줄 `UVM_ERROR :    0`을 실패로 세지 않도록, 실제로 보고된 줄만 잡는 정규식을 씁니다.
- **인코딩 보존**: 버그 주입 복사본은 원본 바이트(CP949 주석 등)를 그대로 유지합니다.
- Linux용 분기는 있지만 실제 실행은 Windows에서만 확인했습니다.
