<!-- i18n: source=docs/workflow.md source-sha256=1a52db2c4298 translation-sha256=5606316179af -->
# 에이전트 개발 워크플로

원문(영어): [workflow.md](workflow.md)

이 저장소는 코딩 에이전트(Claude Code, Codex, Pi를 똑같이 지원)가 개발하고 사람 메인테이너가
결정을 승인하는 방식으로 만들어졌다. 이 문서는 그 구성 요소들이 어떻게 맞물리는지 설명한다.

## 1. 원본 하나, 에이전트 셋

```
.agents/                      도구 중립적인 원본 (여기를 고친다)
├── rules/*.md                경로별 규칙
├── agents/*.md               서브에이전트 정의
└── skills/*/SKILL.md         워크플로 (Agent Skills 표준)
        │
        │  make agents-sync  (tools/agentsync.py; 어긋나면 CI 실패)
        ▼
.claude/rules, .claude/agents, .claude/skills      Claude Code
.codex/agents/*.toml                               Codex   (스킬은 .agents/skills에서 읽음)
.pi/agents/*.md                                    Pi      (스킬은 .agents/skills에서 읽음)
AGENTS.md 인덱스 블록                               Codex, Pi (Claude는 CLAUDE.md를 거쳐)
```

| 기능 | Claude Code | Codex | Pi |
|---|---|---|---|
| 프로젝트 지침 | `CLAUDE.md` -> `@AGENTS.md` | `AGENTS.md` | `AGENTS.md` |
| 규칙 | `.claude/rules/` (자동, 경로별) | `AGENTS.md`의 규칙 인덱스 | `AGENTS.md`의 규칙 인덱스 |
| 스킬 | `.claude/skills/` | `.agents/skills/` | `.agents/skills/` |
| 서브에이전트 | `.claude/agents/` (Agent 도구) | `.codex/agents/*.toml` (에이전트 역할) | `.pi/extensions/subagent`를 통한 `.pi/agents/` (`agentScope: "project"`) |
| 편집 훅 | `.claude/settings.json` | `.codex/hooks.json` | `.pi/extensions/platina-guard.ts` |

세 편집 훅은 모두 같은 스크립트 `tools/hooks/agent_hook.py`를 부른다.
- **pre**: 생성된 파일의 편집을 막는다(`.agents/`를 고쳐야 한다).
- **post**: 편집한 파일에 `tools/guards`와 `ruff check`를 돌려 위반 사항을 에이전트에게 바로
  돌려준다.

## 2. 기능 루프

모든 변경은 `feature-loop` 스킬을 따른다.

```
 frame ──► open facts ──► design check ──► red tests ──► implement ──► refactor
 (issue,    (run-spike,     (architect;      (test-writer)  (hook feedback
  design     pg-researcher,  ADR if needed)                  on every edit)
  section)   type-reviewer)                                         │
                                                                    │
   close ◄──────────────── review-change ◄──────────────────────────┘
 (docs-sync: design + KO,  (arch-guardian + code-reviewer + test-reviewer
  architecture, CHANGELOG)  + type-reviewer, in parallel)
```

게이트: 가드 통과 -> 테스트가 올바른 이유로 실패 -> `make check`(DB가 관련되면 `make test-int`
포함) 통과 -> 열린 BLOCKER/MAJOR 리뷰 지적 없음 -> `make check-all`.

**코드보다 사실이 먼저.** 설계에는 실험으로만 답이 나오는 열린 질문이 남아 있다(설계 §9:
pyright·mypy에서의 타입 표면, SSI 거짓 충돌, Alembic 왕복, 유스케이스 10개를 종이에 옮기기).
`run-spike` 스킬은 각 질문을 `spikes/` 아래의 버리는 코드와 `docs/spikes/` 아래의 남는 기록으로
바꾸고, 설계 체크리스트에 표시한 뒤, 결론이 결정을 바꾸면 설계를 고치거나 ADR을 쓴다.

문서는 코드와 함께 움직인다. `docs-sync` 규칙이 변경 종류마다 같은 변경 안에서 고쳐야 할
문서를 정해 두었고, `arch-guardian`은 빠뜨린 것을 MAJOR로 보고한다.

작업은 GitHub에서 추적한다. 단계마다 마일스톤 하나(`Phase 0 - Experiments`, `Phase 1a - Core execution path`, `Phase 1b - Events, queries and tooling`, `Phase 2 - Event pipeline`, `Later`.
단계는 이슈 #6에서 결정된 설계 §9.6의 단계다), 로드맵 항목마다 설계 절·범위 체크리스트·의존 이슈를 적은
이슈 하나, 라벨은 종류(`feature`, `spike`, `test`, `ci`, `documentation`), 영역(`area:*`),
절차(`needs-decision`, `blocked`)로 단다. PR은 `Closes #N`으로 이슈를 닫는다.

사람이 정하는 것: ADR 수락, 가드·규칙 변경, 단계 범위(설계 §9.6), 릴리스.

**ADR은 가볍다.** 설계 문서가 아직 정하지 않은, 되돌리기 비싼 결정에만 쓴다. 짧게(맥락, 결정,
결과, 검토한 대안) 쓰고, 메인테이너가 읽고 납득하면 수락된다. 리뷰어 판정 필수 조건이나 개정
절차 같은 형식은 없다. 에이전트는 `Proposed`로 쓰고, 메인테이너의 말이 있을 때만 `Accepted`가
된다. 자세한 내용은 `docs-and-adr` 규칙과 `write-adr` 스킬.

브랜치: 작업은 `develop`에서 딴 `<prefix>/<kebab-summary>` 브랜치에서 하고 `develop`으로 PR을
보낸다. `main`은 릴리스 병합만 받는다. GitHub 룰셋이 이를 강제한다. `develop` 병합에는 코드
오너(@devgyurak)의 승인이 필요하고 메인테이너는 PR에서 이를 우회할 수 있다. `main`에는 누구도
푸시할 수 없고, `develop`에서 온 PR만 CI `check` 잡과 free-threaded 잡이 통과했을 때 받는다(`branch-policy.yml`). 릴리스는 `main`의 태그다:
`vX.Y.ZrcN`을 푸시하면 릴리스 후보가 TestPyPI에, `vX.Y.Z`를 푸시하면 릴리스가 PyPI에 게시되고
`CHANGELOG.md`의 해당 절로 GitHub Release가 만들어진다(`release.yml`, 버전은 태그에서 나오며 그 밖의
`v*` 태그는 실패한다).
CI(`ci.yml`)는 모든 PR과 `develop`·`main` 푸시에서 돈다: 3.14.1(지원하는 가장 낮은 릴리스, [ADR-0015](adr/0015-python-3-14-1-floor.md))·3.15의 `make check`,
free-threaded 3.14t의 단위 테스트(`make test-unit-ft`), 통합 테스트, 설치한 wheel(`make test-wheel`). 커밋·PR 제목은 접두어 하나를 쓴다:
`ADD:` `FIX:` `REF:` `DEL:` `DOCS:` `UPT:` (`commit` 스킬).

## 3. 서브에이전트

| 에이전트 | 권한 | 루프에서의 역할 |
|---|---|---|
| `architect` | read-only | 설계 검토, 스파이크 결론, ADR 초안 |
| `pg-researcher` | review | 문서와 실험으로 확인한 PostgreSQL / psycopg 사실 |
| `test-writer` | write | red 단계: 명세에서 실패하는 테스트 작성 |
| `arch-guardian` | review | diff의 아키텍처·불변식 리뷰, 문서 어긋남 |
| `code-reviewer` | review | 정확성 리뷰 (엔진, 트랜잭션, SSI, 취소) |
| `test-reviewer` | review | 테스트 규칙과 충분성 |
| `type-reviewer` | review | pyright와 mypy에서의 공개 타입 표면 |
| `translator` | write | `-XX` 번역을 원문과 맞춤 |

`review` 에이전트는 명령(테스트, 타입 체커, DB 실험)을 실행할 수 있지만 저장소 파일은 고치지
않는다.

## 4. 기계적 강제

| 계층 | 도구 | 시점 |
|---|---|---|
| 포맷, 린트 | ruff | 편집 훅, `make lint`, pre-commit, CI |
| 타입 | pyright(`src`는 strict) + mypy `--strict` | `make typecheck`, CI |
| 공개 타입 표면 | `tools/typetests.py` (`# expect-error[<pyright 규칙>, <mypy 코드>]`로 표시한 `tests/typing/pass_*`, `fail_*`를 두 체커로 검사) | `make test-types`, CI |
| 레이어 | import-linter (`exhaustive`: 모든 패키지가 레이어에 있어야 함) | `make guard`, pre-commit, CI |
| 영역(A101-A106: `core`/`sql`은 허용 목록의 표준 라이브러리 모듈만 import, `async` 금지, 별칭을 거쳐도 시계·난수 ID 호출 금지, psycopg는 `drivers.psycopg`에서만, SQLAlchemy/Alembic은 `migrate`에서만, 껍데기는 asyncio가 아니라 anyio) | `tools/guards` | 편집 훅, `make guard`, pre-commit, CI |
| 테스트 규칙: GWT, 제어 흐름 금지 (T1xx-T3xx) | `tools/guards` | 위와 같음 |
| 언어: 영어 + 번역, 양방향 낡음 감지 (L1xx/L2xx) | `tools/guards` | 위와 같음 |
| `main` / `develop` 푸시 금지 | `tools/hooks/pre_push.py` (git pre-push, `make hooks-install`) | 훅을 설치한 클론의 모든 푸시 |
| 생성된 동기 모듈(실행기와 psycopg 드라이버의 `sync_.py`)이 낡음 | `tools/syncgen.py --check` | `make sync-check`, pre-commit, CI |
| 에이전트 설정 어긋남 | `tools/agentsync.py --check` | `make agents-check`, pre-commit, CI |
| DB 의미 | 실제 PostgreSQL 위의 pytest | `make test-int`, CI |
| 사용자가 설치하는 패키지 | `tools/wheel_check.py`: wheel만 설치한 환경에서 `examples/quickstart.py` 실행 | `make test-wheel`, CI |
| free-threaded CPython에서의 스레드 안전성: 3.14t에서 단위 테스트를 테스트마다 8개 스레드로 실행(pytest-run-parallel), 실행 전후에 GIL이 켜져 있거나, `thread_unsafe(reason=...)` 없이 한 스레드로 돈 테스트가 있거나, 경고가 기록됐거나, ADR-0002의 카운터 테스트가 통과하지 않았거나, 안전하지 않은 `n += 1` 대조 카운터에서 경합이 보이지 않으면 실패 | `tools/freethreaded.py` | `make test-unit-ft`, CI |
| 브랜치 흐름 | GitHub 룰셋 + `branch-policy.yml` + `CODEOWNERS` | `develop`·`main`으로의 모든 푸시·PR |
| 릴리스가 태그와 맞음: `vX.Y.Z` / `vX.Y.ZrcN`만, 정식 릴리스의 `CHANGELOG.md` 절이 있음(`tools/release.py`), 태그가 가리키는 커밋이 `main`에 있음, 빌드한 버전이 태그와 같음(워크플로 단계) | `release.yml` | 푸시된 모든 `v*` 태그 |

가드에는 인라인 예외 처리가 없다. 가드가 아니라 코드를 고치고, 가드 변경은 메인테이너가 정한다.

## 5. 테스트 규칙 한 문단

모든 테스트에는 `# given` / `# when` / `# then` 표시가 있고, `for`, `while`, `if`, `try`,
`match`, 컴프리헨션, 조건식이 없다. 변형은 `pytest.mark.parametrize`나 Hypothesis로 만들고,
보조 로직은 `tests/support/`에 둔다(도구도 쓰는 보조 로직은 `tools/`에 두며, `tools/`는 `tests/`를
import하지 않는다). 코어는 DB 없이 테스트하고(법칙, 모든 yield 지점에 오류를
넣는 엔진 재생, 컴파일러 스냅샷), DB 의미는 실제 PostgreSQL로만 테스트하며 인메모리 가짜 DB는
쓰지 않는다. 공개 타입 표면은 pyright와 mypy 둘 다로 검사한다.

## 6. 언어

코드, 주석, 문서, 에이전트 파일의 원본 언어는 영어다. `docs/i18n.toml`에 적힌 사람용 문서는
`<stem>-<LANG>.md` 이름의 번역을 함께 둔다(예: `README-KO.md`, `docs/design/design-KO.md`).
번역은 원문의 리비전을 고정해 두므로, 영어 원문이 바뀌면 가드가 번역을 오래된 것으로 표시한다.

## 7. 일상 명령

```bash
make hooks-install                # 클론마다 한 번: pre-commit 검사 + pre-push 가드
make check                        # 세션 시작 (DB 불필요)
make db-up && make test-int       # PostgreSQL이 관련될 때
make db-up-durable                # 비율·처리량·지연을 재는 스파이크
make test-types                   # 공개 시그니처를 건드린 뒤
make test-unit-ft                 # free-threaded 3.14t에서 단위 테스트 (별도 .venv-ft)
make agents-sync                  # .agents/를 고친 뒤
uv run python -m tools.guards --changed
```

## 8. GitHub 설정 (메인테이너, 한 번)

**현재 상태(2026-11-26):** 이 절 끝의 릴리스 설정(#44)을 빼고 완료.
`develop`이 기본 브랜치이고, 룰셋 두 개가 활성 상태이며,
마일스톤·라벨·로드맵 이슈(#1-#105, #47·#53·#56·#62·#66·#67·#68·#69·#75·#77·#78·#80·#81·#82·#84·#85·#86·#87·#90·#93·#96·#97·#98·#99·#100·#101·#102·#104·#105는 풀 리퀘스트)가 있다. 로컬 pre-push 훅(`make hooks-install`)은 두 번째
방어선으로 남는다. 에이전트는 메인테이너가 요청할 때만 GitHub 설정·마일스톤·라벨을 바꾼다.

- [x] `main`에 첫 커밋, 그다음 거기서 `develop` 생성, `develop`을 기본 브랜치로.
- [x] `develop` 룰셋: PR 필수, 코드 오너(`.github/CODEOWNERS`) 승인 1개, 새 푸시 시 기존 승인
      무효, squash 또는 merge commit, 저장소 관리자는 PR에서 우회 가능, force push 금지, 삭제 금지.
- [x] `main` 룰셋: PR 필수, merge commit만, 우회 없음, 필수 상태 검사
      "main accepts PRs from develop only"(`.github/workflows/branch-policy.yml`)와
      "lint, types, guards, unit, type tests (py3.14)" / "(py3.15)", "unit tests, free-threaded (py3.14t)"(`ci.yml`), force push 금지,
      삭제 금지. CI 잡 이름을 바꾸면 룰셋에서도 바꿔야 한다.
- [x] 마일스톤: `Phase 0 - Experiments`, `Phase 1a - Core execution path`, `Phase 1b - Events, queries and tooling`, `Phase 2 - Event pipeline`, `Later` (1단계는 2026-11-26에 #6에서 나눔).
- [x] 라벨: `feature`, `spike`, `test`, `ci`, `documentation`, `needs-decision`, `blocked`,
      `area:core`, `area:sql`, `area:app`, `area:runners`, `area:drivers`, `area:outbox`,
      `area:migrate`, `area:codegen`, `area:testing`, `area:integrations`, `area:cli`,
      `area:tooling`.
- [x] 로드맵 이슈 #1-#105: 설계 §9 실험, 그리고 설계 §3-11의 모든 패키지·기능을 의존 관계와 함께
      (#1은 이 설정 작업, #48-#52와 #54, #55는 스파이크 0001에서, #57-#61은 스파이크 0002에서, #63은 스파이크 0004에서, #64-#65는 스파이크 0003에서, #70-#74는
      1단계 범위 결정 #6에서, #76은 스파이크 0006에서 나옴, #79는 스파이크 0007을 추적, #83은 ADR-0011에서, #88과 #89는 #9의 결정에서, #92는 #9 필드 디스크립터의 리뷰에서, #94는 #12 범위를 다시 나누며, #95는 #93의 CI 실패에서 나옴,
      #47·#53·#56·#62·#66·#67·#68·#69·#75·#77·#78·#80·#81·#82·#84·#85·#86·#87·#90·#93·#96·#97·#98·#99·#100·#101·#102·#104·#105는 풀 리퀘스트).
- [x] 첫 구현 전에 ADR-0001(조립 패키지와 seal)과 ADR-0002(새 ID를 주입된 소스에서 받기) 결정 - 둘 다 수락.

**릴리스(#44): 워크플로는 있고, 계정과 퍼블리셔는 아직 없다.**
`.github/workflows/release.yml`은 푸시된 모든 `v*` 태그에서 돈다. build 잡은 `tools/release.py`로
태그를 검사하고(`vX.Y.Z`와 `vX.Y.ZrcN`만), 태그가 가리키는 커밋이 `main`에 있는지 검사하며(릴리스
후보도 마찬가지), `uv version --frozen`으로 태그의 버전을 쓰고(`pyproject.toml`의 `version`은
자리표시자로 남고 `uv.lock`은 건드리지 않는다), `uv build`를 돌린 뒤 wheel과 sdist를 빈 환경에
설치해 `importlib.metadata.version`을 태그와 비교하고, `psycopg[binary]`와 함께 설치한 각각으로 `platina internal-schema print`도 실행한다. 그다음 `vX.Y.ZrcN`은 TestPyPI(environment
`testpypi`)에, `vX.Y.Z`는 PyPI(environment `pypi`)에 trusted publishing과 PEP 740 attestation으로
게시된다(`uv publish`는 attestation을 올리기만 하고 만들지는 않으므로 `astral-sh/attest-action`을
쓴다). `id-token: write`는 게시 잡에만 있다. 정식 태그는 그 뒤 `CHANGELOG.md`의 `## [X.Y.Z]` 절과
배포 파일을 붙인 GitHub Release를 받고, 릴리스 후보는 받지 않는다.

태그 푸시는 태그가 가리키는 커밋에 있는 그대로의 `release.yml`을 실행하므로, 리뷰되지 않은 커밋의
태그는 검사가 빠진 워크플로를 가져올 수 있다. trusted publisher가 보는 것은 저장소, 워크플로 파일
이름, environment뿐이다. 그래서 그런 커밋이 인덱스에 오르지 못하게 하는 것은 아래 GitHub 설정이며,
모두 필수다:

- [ ] GitHub environment `testpypi`와 `pypi`(Settings -> Environments). 둘 다 배포 규칙
      "selected tags" `v*`(브랜치 없음), `pypi`에는 메인테이너를 필수 리뷰어로도 둔다.
- [ ] `v*` 태그 룰셋: 생성·갱신·삭제는 메인테이너만(우회 목록), force update 금지.
- [ ] TestPyPI와 PyPI: 프로젝트 `platina`에 (pending) trusted publisher를 추가한다. 저장소 소유자와
      이름은 **등록하는 시점**의 것, 워크플로는 `release.yml`, environment는 `testpypi` / `pypi`.
      퍼블리셔는 소유자/저장소, 워크플로 파일 이름, environment에 묶인다. 다른 소유자로 옮기거나
      (계획된 `platina-orm` 조직), 저장소나 `release.yml`의 이름을 바꾸거나, environment 이름을
      바꾸면 두 인덱스 모두에 새 퍼블리셔를 등록하고 옛 것을 지운다. 그 전까지 게시는 OIDC 클레임
      불일치로 실패한다. 워크플로 자체는 소유자나 저장소 이름을 쓰지 않는다.
- [ ] 첫 실행: `develop` -> `main` 병합 뒤 `main`에 `v0.0.1rc1`을 푸시한다. TestPyPI에 올라가면
      끝이다(#44의 "Done when"을 닫고, 그다음 #30이 `0.0.1`을 PyPI에 릴리스한다).

릴리스 절차(메인테이너): 릴리스 후보는 파일을 바꿀 필요가 없다 - `main` 커밋에 `vX.Y.ZrcN` 태그를
단다. 정식 릴리스는 `develop`으로 가는 브랜치에서 `CHANGELOG.md`의 `## [Unreleased]`를
`## [X.Y.Z] - YYYY-MM-DD`로 바꾸고 그 위에 빈 `## [Unreleased]`를 새로 둔 뒤, `develop`을 `main`에
병합하고 그 `main` 커밋에 `vX.Y.Z` 태그를 단다. 그 절이 없으면 아무것도 게시되기 전에 build가
실패한다. 태그는 한 번에 하나씩 푸시한다(`git push origin vX.Y.Z`). 태그를 세 개보다 많이 한꺼번에
푸시하면 GitHub은 워크플로를 시작하지 않는다. 한 버전은 인덱스마다 한 번만 올릴 수 있다. 실패한 게시 잡은 Actions 페이지에서 다시
돌리고("Re-run failed jobs"는 빌드한 아티팩트를 그대로 쓰며, `--check-url`이 인덱스에 이미 있는
파일을 건너뛴다), 잘못된 릴리스는 새 버전을 받는다.

항목을 마치면 같은 변경에서 이 절(과 영어 원문)을 고친다.
