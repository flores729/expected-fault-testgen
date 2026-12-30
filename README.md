# 의존 관계 분석과 예상 오류 검증에 기반한 LLM 활용 단위 테스트 생성

Java 메서드의 단위 테스트를 생성하고, 생성된 테스트가 실제 결함을 탐지하는지 Defects4J에서 평가한다.

```
testgen/          소스 코드 (steps: 11단계, flows: 비교 구성, prompts: 프롬프트)
parser/           ①에서 사용하는 Java 파서
config/           방법, 모델, 실행 환경의 설정
data/             실험 대상: Defects4J의 메서드 318개
results/          실험 결과 (실행마다 CSV 하나, 메서드마다 한 줄)
```

## 파이프라인

<img src="figures/pipeline.png" width="420">

| 구간 | 단계 | 수행 |
|---|---|---|
| A. 대상 코드 분석 | ① 문맥 수집 | 도구 |
| | ② 의존 관계 분석 | LLM |
| B. 예상 오류 기반 테스트 설계 | ③ 검증 대상 선정 | LLM |
| | ④ 예상 오류 도출 | LLM |
| | ⑤ 테스트 시나리오 설계 | LLM |
| C. 테스트 생성 | ⑥ 테스트 구현 | LLM |
| | ⑦ 예상 오류 주입 | LLM |
| D. 실행 및 탐지 확인 | ⑧ 테스트 실행 | 도구 |
| | ⑨ 탐지 확인 | 도구 |
| | ⑩ 테스트 구성 | 도구 |
| | ⑪ 생성 테스트 평가 | 도구 |

⑤에서 ⑨까지가 한 회차이며, 회차마다 테스트를 최대 5개 생성하고 3회차까지 반복한다.

## 실행 방법

준비: Linux, Python 3.10 이상(`pip install pyyaml`), JDK 11, Maven, [Defects4J](https://github.com/rjust/defects4j) v3.0.1

```bash
mvn -q -B -f parser/pom.xml package          # Java 파서 빌드
export OPENROUTER_API_KEY=<키>
# config/local.yaml에서 Defects4J의 위치(d4j_home)를 수정

python -m testgen.batch --run-id <run-id> --sample data/methods_318.txt -- --model <모델> --drop-checkout <구성 옵션>
python -m testgen.results runs/<run-id> --csv results/<이름>.csv
python -m testgen.results results/*.csv      # 탐지율, 메서드당 테스트 개수, 메서드당 토큰 사용량
```

| 구성 | 구성 옵션 |
|---|---|
| Zhao 등의 방식 (재구현) | `--flow published` |
| C0 (LLM 단독 생성) | `--flow c0` |
| C1 (관계 분석 구성) | `--flow c1` |
| C2 (본 연구) | 없음 |

모델: `or-muse-ember`, `or-glm-5.3-flash`, `or-deepseek-v4.1-flash`

## 실험 결과

`python -m testgen.results results/*.csv`로 출력되는 값이다.

### RQ1. 생성 효과 (Muse Ember)

| 방법 | 탐지율(%) | 메서드당 테스트 개수(개) | 결과 파일 |
|---|---|---|---|
| Zhao 등의 방식 (재구현) | 56.0 | 17.1 | `results/zhao_reimpl_muse.csv` |
| 본 연구 | 77.7 | 9.8 | `results/c2_muse.csv` |

### RQ2. 구성 요소별 기여 (Muse Ember)

| 구성 | 탐지율(%) | 메서드당 테스트 개수(개) | 결과 파일 |
|---|---|---|---|
| C0 (LLM 단독 생성) | 67.0 | 14.3 | `results/c0_muse.csv` |
| C1 (관계 분석 구성) | 72.6 | 12.5 | `results/c1_muse.csv` |
| C2 (본 연구) | 77.7 | 9.8 | `results/c2_muse.csv` |

### RQ3. 생성 비용 (C2)

| 모델 | 메서드당 토큰 사용량(토큰) | 탐지율(%) | 결과 파일 |
|---|---|---|---|
| Muse Ember | 112,307 | 77.7 | `results/c2_muse.csv` |
| GLM 5.3 Flash | 162,662 | 71.1 | `results/c2_glm.csv` |
| DeepSeek V4.1 Flash | 204,940 | 65.4 | `results/c2_deepseek.csv` |
