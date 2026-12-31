# SystemVerilog/UVM 기반 RTL 검증 자동화 환경

SystemVerilog 자가검사 테스트벤치와 UVM 1.2 테스트벤치를 **테스트 × seed** 조합으로 병렬 실행하고,
결과를 HTML 리포트로 정리하는 범용 regression 러너입니다. Vivado xsim과 Python으로 동작합니다.

이 저장소에는 실행 엔진만 있습니다. 검증할 RTL과 테스트벤치를 `project.yaml`에 적어 연결해서 씁니다.

- 컴파일 1회 후 테스트 × seed job을 병렬 실행
- 로그 기반 자동 판정(PASS / FAIL / TIMEOUT / ERROR)과 실패 재현 명령 표시
- functional coverage 합산, 한 번도 실행되지 않은 bin 표시
- **버그 주입(mutation testing)**: RTL 복사본에 버그를 넣어 테스트가 실제로 잡아내는지 확인

## 구성

```
├─ run_regression.py     CLI
├─ nightly.bat           Windows 야간 실행 예시 (날짜를 seed로 사용)
└─ regress/
   ├─ config.py          project.yaml 로딩과 경로 검증
   ├─ vivado.py          xvlog / xelab / xsim 배치 실행
   ├─ runner.py          job 병렬 실행, 판정, 버그 주입 실행
   ├─ mutate.py          버그를 넣은 RTL 복사본 생성 (원본은 수정하지 않음)
   └─ report.py          HTML / Markdown / JSON 리포트
```

## 사용법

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

## 프로젝트 연결하기

`projects/<이름>/`에 아래 세 가지를 준비합니다. 경로는 `project.yaml` 기준 상대경로나 절대경로를 씁니다.

### 1. project.yaml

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

### 2. stimulus.py

`generate(test, seed, outdir, cfg)`가 다음 dict를 반환합니다.

| key | 내용 |
|---|---|
| `plusargs` | 시뮬레이터에 넘길 plusarg. UVM이면 `UVM_TESTNAME` 포함 (필수) |
| `sim_opts` | 추가 xsim 옵션 (예: `["--sv_seed 7"]`) |
| `checks` | 비교할 항목 수 |
| `coverage` | `{bin 이름: 횟수}` |
| `description` | 리포트에 표시할 설명 |

선택 함수: `coverage_bins()`(전체 bin 목록), `check()`(시뮬레이션 뒤 추가 검사), `postprocess()`(결과 이미지)

### 3. 테스트벤치

로그에 다음 줄을 출력하면 러너가 읽습니다.

| 출력 | 의미 |
|---|---|
| `@@RESULT PASS` / `@@RESULT FAIL` | 판정 (필수) |
| `@@SUMMARY checks=100 mismatch=0` | 리포트에 표시할 요약 |
| `@@COV <bin>=<횟수>` | functional coverage. seed 전체를 합산 |
| `@@CG <covergroup>=<퍼센트>` | covergroup 달성률 |

## 구현 메모

- **병렬 격리**: snapshot을 job 폴더로 복사해 실행하므로 xsim끼리 파일이 충돌하지 않습니다.
- **Windows `.bat`의 `=` 문제**: `xsim.bat`이 `+FILE=C:/...`의 `=`를 인자 구분자로 자르므로 모든 옵션을 `-f` 옵션 파일로 넘깁니다.
- **timescale**: timescale이 없는 파일 때문에 결과가 달라지거나 UVM elaboration이 실패하지 않도록 `xelab --timescale`로 고정합니다.
- **UVM 판정**: UVM이 마지막에 출력하는 요약줄 `UVM_ERROR :    0`을 실패로 세지 않도록, 실제로 보고된 줄만 잡는 정규식을 씁니다.
- **인코딩 보존**: 버그 주입 복사본은 원본 바이트(CP949 주석 등)를 그대로 유지합니다.
- Linux용 분기는 있지만 실제 실행은 Windows에서만 확인했습니다.
