<!-- i18n: source=docs/design/design.md source-sha256=3ff85deb437b translation-sha256=ca39e2469dcb -->
# Platina 설계 문서

> **Platina**: 백금(platinum)의 옛 스페인어 이름. 백금이 산에도 녹지 않고 반응하지 않듯, 도메인 코드는 DB와 반응하지 않는다.
> Spring + JPA에서 넘어온 백엔드 개발자의 시선으로, 기존 Python ORM의 불편함에서 출발해 설계 철학을 정리하고, 열린 질문을 조사해 결정까지 내린 문서.
>
> 작성일: 2026-11-24 · 상태: 설계 확정(프로토타입 전) · 개정: 합성 의미론, 내부 아키텍처, 테스트 전략 추가 → 외부 리뷰 5회 반영(호출·쓰기 문법, 의존 로드, 정체성 모델, 실행 ID, 내부 테이블 규칙, 작업 파이프라인, 스키마 도구 혼합안)

---

## 결정 요약

| 영역 | 결정 |
|---|---|
| 형태 | **독립 ORM**(쿼리 컴파일러·실행 엔진 직접 구현). DDL·리플렉션·마이그레이션만 SQLAlchemy Core + Alembic, 선택 extra `platina[migrate]` |
| 이름 | **Platina** (패키지 `platina`, CLI `platina`). PyPI 비어 있음, GitHub에 동명 라이브러리 없음 |
| 라이선스 | **Apache-2.0** |
| Python | **3.14.1 이상** |
| DB | **PostgreSQL 우선**. MySQL·MariaDB는 지원 계획 있음, 시점 미정 (일부 기능 축소 모드) |
| 드라이버 | **psycopg 3.3 이상** 단일 (sync·async·파이프라인·COPY·t-string) |
| 로드 선언 | `Annotated[Order, Load(...)]` + `type` 별칭. 의존 로드도 선언(`Load.when` 식 / `Load.after` 함수). 제너레이터 없음 → 왕복 단계 수는 seal에서 확정 |
| 검증 시점 | import 시점이 아니라 **seal 시점**(앱 기동 시 `app.seal()`) + CLI `platina check` |
| 기본 격리 수준 | Command는 **SERIALIZABLE + 자동 재시도**(SSI의 읽기/쓰기 의존성 실패에서의 탈출구는 REPEATABLE READ + version), Query는 READ COMMITTED |
| 외부 IO | 유스케이스 안에서는 금지. 외부 IO는 **process 핸들러**에서만 |
| 합성 | 단계는 **`with chain(a, b) as (c, a, b)`**로만. 최신 상태 뷰로 같은 이름 재바인딩, 별칭은 이동 표시로 차단. `+`는 한 단계 안에서만 |
| 호출·쓰기 | `app.run(uc.bind(...), 옵션)`. ref는 타입상 엔티티인 자리표시자(JPA `getReference`, `.set` 불가). 엔티티는 `Entity`를 상속하고, 필드는 `Col[T]`이며 클래스에서는 `Column[Owner, T]`로 읽힌다. 생성은 키워드 생성자 `Order(...)`. 로드한 행은 `.set(Order.status.to(...))`로 수정하고 `.delete()`로 삭제하며, 새 행은 `insert(order, *children)`로 쓴다. owned 행은 루트를 통해서만 쓴다([ADR-0010](../adr/0010-writes-beyond-set.md)). 임베디드 경로는 `Order.total.path(Money.amount)` |
| 커밋 순서 | FK·유니크 키 의존성 그래프 위상 정렬 + 배치 |
| 왕복 | 로드 배치 1회 + 커밋 배치 1회(쓰기·COMMIT·LSN 조회까지) |
| 실행 ID | 모든 `app.run`에 실행 ID(호출자 멱등 키 또는 자동 uuid7). 조회 없이 INSERT로 선점 → 멱등성과 커밋 결과 판정(재실행)을 하나로 |
| 내부 테이블 규칙 | 추가 전용 내부 테이블(실행 ID, outbox, 작업, 완료 기록)은 SERIALIZABLE 안에서 읽지 않음. INSERT만 |
| 프로젝션 | 기본 **inline**. `into`·`key`를 선언하고 본문은 필드 연산만. inline 키는 엔티티 ID만(날짜·상수 키는 async 또는 사유 opt-in), 재시도율 메트릭 |
| 정체성 | 커밋됐는가 = **실행 ID**, 소비 진행 = **xid**, 복제 = **LSN**, 순서 = **version**. 토큰 = (xid, LSN) |
| outbox·소비 | **추가 전용 이벤트 로그**(xid 워터마크). 프로젝션은 직렬 소비자(체크포인트와 효과를 한 트랜잭션), `then`·`@process`는 2계층 작업 파이프라인(짧은 리스, 유니크 INSERT 펜싱, 집계별 순서, dead-letter). `@process`는 서술을 돌려줌 |
| 마이그레이션 | 엔티티 레지스트리 → SQLAlchemy `MetaData` → Alembic autogenerate (선택 extra). 충실도: 부분적으로 성립([스파이크 0004](../spikes/0004-alembic-round-trip.md)). Platina가 rename 재작성(#70)과 트리거 연산을 더한다. 이름과 드리프트 검사는 [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md) |
| 코드젠 | 임시 DB로 타입 추론, **생성물은 커밋** (CI·배포에 DB 불필요) |
| 비동기 | anyio API로 작성, 백엔드는 asyncio(+uvloop). trio 미지원 |
| free-threaded | 코어는 3.14t CI 대상, 드라이버 공식 지원은 psycopg 휠 출시 후 |
| 코드베이스 | sans-IO 코어(명령을 yield하는 엔진) + 얇은 sync/async 실행기, import-linter로 경계 강제 |
| 테스트 | 코어는 DB 없이(속성 기반·오류 전수 주입), DB 의미는 실제 PostgreSQL로. 인메모리 가짜 DB 없음 |

---

## 0. 배경: 왜 새로 만드는가

### 기존 Python ORM의 공통 문제
- **표준 부재**: JPA 같은 스펙이 없어 ORM마다 의미론이 다름 (영속성 컨텍스트가 있는 ORM / 없는 ORM 혼재)
- **트랜잭션·DI 통합 부재**: `@Transactional` 같은 선언적 경계와 전파 속성이 없음
- **캐시·관측·커넥션 풀·감사·멀티테넌시** 등 주변 생태계가 Java 대비 빈약
- **async 생태계 분열**: SQLAlchemy(greenlet 브릿지), Django(스레드풀 위임), Tortoise(얕은 기능)
- **유지보수 리스크**: 핵심 메인테이너 1인 의존 구조가 많음

### SQLAlchemy에 대한 평가
엔진(unit of work, identity map, 로딩 전략)은 Hibernate급. 다만:
- 위험한 기본값 (`lazy="select"`, `expire_on_commit=True`, autoflush)
- 넓은 API 표면 (Core/ORM, 1.x/2.0 공존)
- 세션·트랜잭션 경계를 사용자에게 떠넘김
- async가 sync 코어 + greenlet 래핑
- 타입 지원이 반쯤, 관계 설정에 문자열이 많음
- Repository·페이지네이션·감사·soft delete 등 배터리 부재
- 원인과 발생 지점이 먼 에러 메시지

### 문제들의 공통 뿌리
N+1, `MissingGreenlet`, expire 사고, 흐릿한 레이어 경계, DB 없이 테스트하기 어려운 도메인 로직은 모두 하나로 귀결된다.

> **도메인 코드가 객체를 통해, 예측할 수 없는 시점에 IO를 한다.**

---

## 1. 철학

> **도메인 코드는 DB가 존재한다는 사실을 몰라야 한다.**
> **ORM은 객체를 관리하는 게 아니라 경계를 관리한다.**

- JPA·SQLAlchemy가 IO를 "투명하게" 만드는 데 집중했다면, Platina은 IO가 일어날 수 있는 장소를 **한 곳으로 모은다.**
- 목표는 "실수하기 어려운 ORM"이 아니라 **"실수할 장소가 없는 ORM"**.
- 결과적으로 **CQRS가 기본 구조인 ORM**이 된다. 읽기와 쓰기가 처음부터 다른 경로이고, 그 사이를 ChangeSet과 이벤트가 잇는다.
- 철학은 타협하지 않되, **철학에 이르는 계단**을 만든다.

### 우선순위
**정확성 > 명시성 > 점진적 편의성 > 성능**

이 우선순위는 실제 결정에 쓰인다. 예: 기본 격리 수준을 SERIALIZABLE로 둔 것(§8.3)은 정확성을 성능보다 앞에 둔 결과다.

---

## 2. 원칙

### 세 기둥
1. **선언된 읽기**: 유스케이스가 필요한 데이터를 시그니처에 선언하고, ORM이 함수 진입 전에 전부 로드한다. 로드 계획은 seal 시점에 확정·검증된다.
2. **순수한 도메인**: 엔티티는 불변 스냅샷이다. 도메인 함수는 스냅샷을 받아 변경 내역을 돌려준다. 함수 안에는 세션도 `await`도 없다.
3. **변경은 데이터**: dirty checking 대신 ChangeSet이 일급 값이다. 들여다보고, 합치고, 직렬화할 수 있다.

### 세부 원칙
- **암묵적 IO 금지**: 속성 접근은 절대 DB를 치지 않는다. 미로드 관계 접근은 즉시 에러.
- **안전한 기본값**: `lazy="raise"`, expire 없음, autoflush 없음, SERIALIZABLE. 위험한 건 opt-in.
- **경계는 라이브러리가 소유**: 세션을 인자로 들고 다니지 않는다. 유스케이스 = 트랜잭션.
- **순수/비순수의 두 종류만 존재**: 유스케이스(순수)와 process 핸들러(외부 IO 허용). 그 중간은 없다.
- **설정으로 의미를 바꾸지 않는다**: 같은 코드가 옵션에 따라 다르게 동작하는 기능은 두지 않는다. 의미가 다르면 이름(문법)을 다르게 한다.
- **방법은 하나만**: 연산마다 하나다. 로드한 행은 `.set(...)`으로 수정하고 `.delete()`로 삭제하며, 새 행은 `insert(...)`로 쓴다([ADR-0010](../adr/0010-writes-beyond-set.md)). 단계 합성은 `chain`, 실행은 `app.run`/`app.query`. 같은 일을 하는 두 번째 문법을 두지 않는다.
- **감지보다 제거**: 실수를 사후에 감지하는 장치를 붙이기보다, 실수가 생길 수 있는 구조를 빼거나 타입 에러로 만든다.
- **SQL은 1급 시민**: ORM은 SQL을 숨기지 않고 쓰기 편하게 만든다.
- **문자열 대신 참조, 런타임 대신 코드젠**.
- **관측 가능성 내장**: 쿼리 수, N+1 의심, OpenTelemetry span이 기본.
- **에러는 원인 지점을 알려준다**.
- **코어는 작게, 배터리는 공식 플러그인으로**.
- **점진적 도입**: 각 단계가 혼자서도 가치를 준다.
- **행 변경과 도메인 이벤트를 구분**: 감사 로그는 diff로, 읽기 모델은 도메인 이벤트로.

### 다른 ORM에서 가져오는 것 / 가져오지 않는 것

| 출처 | 가져옴 | 반면교사 |
|---|---|---|
| JPA / Hibernate | 선언적 트랜잭션, `@Version`, 값 객체, DTO 프로젝션, Statistics, 기동 시 스키마 검증, `getReference`(자리표시자 ref) | 암묵적 lazy proxy, OSIV, detached/merge 상태 기계, 메서드 이름 기반 쿼리 |
| EF Core | `AsNoTracking`(조회 전용 모드), Owned types | |
| Prisma | lazy loading 없음, TypedSQL, shadow DB drift 감지 | 사이드카 쿼리 엔진, 생성 시 DB 연결 강제 |
| TypeORM | Active Record / Data Mapper 병행 | 문자열 기반 relation·QueryBuilder |
| Ecto | 스키마는 순수 데이터 / DB 접근은 Repo만, Changeset, `Ecto.Multi` | |
| jOOQ / Drizzle / sqlc | SQL 친화 DSL, `.sql` → 타입 붙은 함수 코드젠 | |
| Rust | 이동(move): `chain`에 넘긴 원본 참조는 더 쓸 수 없음 | |
| SQLAlchemy | `Mapped[T]` 방식의 디스크립터 어노테이션(`Col[T]`), Core의 DDL·리플렉션과 Alembic(선택 extra) | 기본값·세션 경계 |
| Spring Modulith | 모듈 경계 검증, 모듈 간 이벤트 | |

---

## 3. 기능

### 3.1 Command (쓰기) 경로
- `@usecase`: 트랜잭션 시작 → 로드 계획 실행 → 순수 함수 → ChangeSet 커밋. 로드부터 커밋까지 한 트랜잭션이며, 사이에 외부 IO가 없어 트랜잭션이 짧다.
- **로드 계획**: `Annotated` 시그니처 선언 기반, seal 시점에 확정·검증. 선언했지만 안 쓴 관계 경고
- **의존 로드**: `Load.when`(컬럼 식, 서브쿼리로 접혀 추가 왕복 없음) / `Load.after`(타입 단 순수 함수, 로드 단계 1개 추가). 함수는 ref 하나, ref 목록(한 번에 배치 로드), 또는 행 집합(row set. `Entity.where(...)`, 조건에 맞는 행들)을 돌려준다. 선언을 작성할 때 알 수 있는 것(상수 술어를 쓴 부분 로드, `Load.when`)은 대신 자신이 이어 가는 행의 단계에 접힌다(파라미터 자체의 선언 아래에서는 1단계)([ADR-0011](../adr/0011-row-set-loads.md)). 제너레이터는 없고, 왕복 단계 수는 seal에서 확정
- **호출**: `app.run(uc.bind(...))`. `bind`는 유스케이스와 시그니처가 같아 ParamSpec만으로 타입 검사
- **재귀 로드**: `Load.recursive(...)` → `WITH RECURSIVE` (깊이 제한 필수, 순환이 있어도 끝난다)
- **ChangeSet**: 행 단위 변경 / 조건 기반 변경 / 청크 스트림이 모두 같은 타입
- **동시성 제어**: 기본 SERIALIZABLE + 자동 재시도. `version`은 요청 사이 낙관적 락(`expected_version`), 이벤트 순서, 유스케이스 안 겹침 감지, 다른 ORM 공존에 쓴다. owned 자식의 변경은 루트 버전을 올린다
- **실행 ID**: 모든 실행에 ID를 붙여 조회 없이 INSERT로 선점한다. 같은 키의 재요청은 저장된 결과를, COMMIT 중 연결 끊김·페일오버는 같은 ID 재실행으로 처리한다
- **왕복 2회**: 로드 배치 1회 + 커밋 배치 1회(`Load.after`가 있을 때만 로드 단계 추가)
- **비관적 락**: `Load(..., lock=FOR_UPDATE)`는 로드 단계에서 행 락을 잡는다. 핫 로우에서 SERIALIZABLE의 같은 행 40001을 피하지는 못하고, 충돌이 일찍 드러나게 할 뿐이다("fail early"). 스파이크 0003(§9.2)은 이 프로필이 실패를 줄이지 않고 실패 지점만 로드 문장으로 옮긴다는 것을 측정했다. `lock=`을 남길지는 #64에서 정한다([ADR-0005](../adr/0005-hot-rows-under-serializable.md))
- **outbox**: `emit()`한 도메인 이벤트를 같은 트랜잭션에 INSERT. 이벤트는 `@event(aggregate=...)`만 선언하고 순서 번호는 엔진이 채운다
- **재시도**: 순수 함수라 전체 재실행이 안전. 이벤트는 커밋 때만 기록되므로 중복 발행 없음

### 3.2 대량 쓰기

| 종류 | 로드 | 도메인 규칙 | 컴파일 결과 |
|---|---|---|---|
| 대량 삽입 | 없음 | 생성 시점 검증 | `COPY` / multi-row `INSERT`, FK 순서 자동 정렬, 청크 스트리밍 |
| 집합 기반 갱신 | 없음 | SQL 조건식 | `UPDATE … RETURNING` + outbox CTE, `version` 증가 |
| 청크 갱신 | 청크 단위 | Python 순수 함수 | `unnest` 기반 `UPDATE`, 청크 커밋, 충돌 행 식별 |

- `COPY`는 파이프라인 모드에서 쓸 수 없으므로 대량 삽입 경로는 파이프라인 밖에서 실행한다.
- 집합 기반 갱신이 `@invariant`로 보호된 필드를 건드리면 seal 시점에 거부한다 (§8.2).

### 3.3 Query (읽기) 경로
- TypedSQL: `.sql` 파일 → 코드젠 → 타입 붙은 함수
- t-string 즉석 쿼리: `t"SELECT … WHERE id = {x}"` → DTO 매핑 (컬럼 런타임 검증)
- 추적 없는 `READ ONLY` 트랜잭션, READ COMMITTED(레플리카 라우팅 가능), 재시도 없음([ADR-0019](../adr/0019-query-path-and-generated-queries.md))
- 결과는 읽기 전용 Row / DTO. `.set()` 가능한 `Snapshot`은 유스케이스 로드로만 획득 → **CQRS를 타입으로 강제**

### 3.4 CQRS / 프로젝션
- `@projection(on=Event, into=Target, key=Event.field, mode="inline" | "async")`, **기본값 inline**. 본문은 대상 행에 대한 필드 연산만 돌려준다
- inline 프로젝션의 키는 이벤트의 엔티티 ID 필드여야 한다. 날짜·상수 같은 파생 키는 핫 로우를 만들므로 async로 돌리거나 `allow_hot_key="사유"`로 명시한다. 엔티티 ID도 뜨거울 수 있어 실행마다 어떤 프로젝션을 썼고 그중 무엇이 충돌했는지 보고한다(`Observer`, §10.10)
- **일관성 토큰**: 커밋 결과에 불투명 토큰(커밋 직후 WAL 삽입 위치 + 트랜잭션 xid)을 담아 반환. 조회 측이 `after=token`으로 넘기면 레플리카가 그 위치까지 따라왔을 때만 레플리카를, 아니면 프라이머리를 사용. async 프로젝션을 읽을 때는 해당 소비자의 워터마크가 그 xid를 지났는지로 판단
- **async 프로젝션의 멱등성**: 소비자 체크포인트를 프로젝션 변경과 같은 REPEATABLE READ 트랜잭션에 기록하므로, `total = total + amount` 같은 멱등하지 않은 갱신도 정확히 한 번 반영된다. 독성 메시지는 건너뛰지 않고 멈추고 알린다
- 처음엔 같은 테이블을 읽는 논리적 CQRS로 시작하고, 필요한 화면에만 별도 읽기 모델

### 3.5 process 핸들러 (외부 세계와의 경계)
- `@process(on=PaymentRequested)`: 외부 IO가 허용되는 유일한 장소. 결과에 따라 실행할 유스케이스의 **서술을 돌려주고**, 디스패처가 그것을 작업 완료 기록과 한 트랜잭션에 커밋한다. 외부 호출에는 프레임워크가 주는 이벤트 기반 멱등 키를 쓴다
- `then`과 `@process`는 2계층 작업 파이프라인으로 처리한다: 짧은 리스, 유니크 INSERT 펜싱, 집계별 순서, 실패 종류별 처리와 dead-letter(§4.10)
- 결제 승인처럼 "외부 결과가 쓰기를 결정하는" 흐름은 `usecase → 이벤트 → process → usecase`로 표현
- 타임아웃·보상 트랜잭션 헬퍼는 공식 플러그인(`platina-saga`)으로

### 3.6 모듈러 모놀리스 지원
- 패키지 단위 `Module("billing", exposes=[...])` 선언
- **다른 모듈의 엔티티는 로드 선언에 넣을 수 없음** (seal 시점 검증)
- `platina contracts`로 import-linter 독립성 계약 설정을 생성해 import 수준에서도 경계를 강제
- 모듈 간 통신은 이벤트 또는 공개 조회 경로로만

### 3.7 운영·개발 도구
- 작업 단위당 쿼리·왕복 수 계측, 같은 모양 쿼리 반복 시 개발 환경 경고 / 테스트 환경 예외
- OpenTelemetry span·메트릭 기본 제공
- 개발 모드: 엔티티 로드 위치·작업 단위 종료 위치 기록
- CLI: `platina check` / `platina gen` / `platina migrate` / `platina pull` / `platina contracts`
  - **`platina check`**(#26)는 CI용이다. 앱을 seal하고, 최신이 아닌 생성 쿼리를 찾고(§8.5), 데이터베이스의 테이블을 선언과 비교한다(§10.9의 ⑥). `migrations`가 있는 프로젝트는 `--dsn`이나 libpq 환경 변수가 가리키는, 마이그레이션이 적용된 데이터베이스를 비교한다. 그 밖의 프로젝트는 `--dsn`을 줄 때만 비교하며, 다른 도구가 더 만든 것은 받아들인다. `--offline`은 데이터베이스를 뺀다. `SealError`를 빼면 찾은 것을 한꺼번에 알리고 종료 상태는 1이다. 선언된 테이블을 스키마 하나에 만들었다가 롤백하므로 롤에는 데이터베이스의 `CREATE` 권한과, `platina internal-schema apply --grant-to`가 주는 Platina 자체 테이블의 권한이 필요하다.

### 3.8 공식 플러그인 (코어 밖)
soft delete, 감사, 멀티테넌시, 페이지네이션, Pydantic DTO 생성, saga 헬퍼

---

## 4. 문법

> 아래 코드는 설계안이다. 이름과 시그니처는 프로토타입에서 바뀔 수 있다. §4.2-§4.6의 타입 표면과 §11.8의 오용 목록은 타입 스텁 스파이크([스파이크 0001](../spikes/0001-type-surface.md), ADR-0003, ADR-0004)로, §4.2와 §4.7의 owned 자식 부모 키와 비교 피연산자는 [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md)으로 pyright와 mypy에서 확인했다. 나머지 절은 아직 타입 스파이크로 검사하지 않았다.
> 예제 도메인: 쇼핑몰의 `billing` 모듈 (주문, 주문 항목, 지갑).

### 4.0 개념 한눈에

| 개념 | 정체 | 누가 실행하나 |
|---|---|---|
| 엔티티 스냅샷 | 한 시점의 행을 담은 불변 객체 | — |
| ref (`Order.ref(id)`, `orders.by_number(n)`) | 타입상 엔티티로 보이는 **자리표시자**. "이걸 로드해 달라"는 뜻 (JPA `getReference`에 해당) | 실행기가 로드해서 스냅샷으로 바꿈 |
| `Changes` | 변경의 서술 (값) | 실행기가 커밋 |
| `@usecase` | 스냅샷을 받아 `Changes`를 돌려주는 순수 함수 + 로드 선언 | `app.run(uc.bind(...))` |
| `@step` | 로드 선언 없는 합성 전용 순수 함수 | `chain` 안에서만 |
| Repository | 찾는 법·로드 프로필·조회·집합 변경의 **서술**만 담음 | `app`이 실행 |
| 실행 ID | 모든 `app.run`에 붙는 ID. 호출자가 준 멱등 키, 없으면 자동 uuid7 | 실행기가 멱등성·커밋 결과 판정에 사용 |
| 작업(job) | 이벤트를 `then`·`@process` 핸들러별로 나눈 처리 단위 | 워커 + 디스패처 |

모든 것이 "서술"이고 실행은 `app` 한 곳에서만 일어난다. `@process` 핸들러조차 유스케이스를 직접 실행하지 않고 서술을 돌려준다(§4.10).

### 4.1 앱 구성

```python
# shop/app.py
from platina import App, Pool, TxDefaults, Retry, SERIALIZABLE

app = App(
    dsn="postgresql://app@primary/shop",
    replicas=["postgresql://app@replica-1/shop"],   # Query 경로 + 일관성 토큰 라우팅
    pool=Pool(min_size=2, max_size=20),
    modules=["shop.billing", "shop.catalog"],       # 모듈 단위로 엔티티·Repository·usecase 수집
    defaults=TxDefaults(
        isolation=SERIALIZABLE,
        retry=Retry(max_attempts=4, base_ms=10, cap_ms=200),
        timeout="5s",                                 # 실행 전체에 대한 예산 (ADR-0008)
    ),
)

app.seal()   # 로드 계획·모듈 경계·불변식·프로젝션 키·DTO 매핑·집계 선언을 전부 검증. 실패하면 기동 중단
```

- `App`은 설정과 레지스트리일 뿐이고, 커넥션은 `run`/`query` 호출 안에서만 잡힌다.
- 같은 `App`이 async(`await app.run(...)`)와 sync(`app.run_sync(...)`) API를 모두 제공한다. 둘은 같은 엔진을 돌리는 별도 실행기다.
- **적은 이름이 뜻하는 것**(#21): 모듈은 그 모듈 자신이고, 패키지는 자신과 그 아래의 모든 모듈이다. 이름 순서로 읽으며 `__main__`은 뺀다. `seal()`이 전부 import한다. import할 수 없는 모듈이 있으면 그 이름을 담은 `SealError`다. 앱이 import하지 말아야 할 모듈(테스트)을 담은 패키지는 모듈 단위로 적는다. 일부를 빼는 옵션은 없다. `__init__.py`가 없는 디렉터리는 패키지 아래의 모듈이 아니다. 아무도 적지 않은 모듈의 엔티티, 값, 유스케이스는 앱의 일부가 아니다. 그것을 가리키는 선언은 `SealError`이고, 그런 유스케이스를 실행하거나 그런 엔티티를 쓰면 `UsageError`다.
- **`seal()`은 기동할 때 한 번 부른다**(#21): seal하지 않은 앱의 `run`은 `UsageError`다. 잘못을 첫 요청이 아니라 앱이 뜰 때 찾기 위해서다. 다시 부르면 같은 `SealedRegistry`를 준다. `seal()`이 import하는 모듈이 다시 `seal()`을 부르면 `SealError`다. 다른 스레드에서 부르면 먼저 부른 쪽을 최대 60초 기다리고, 그래도 끝나지 않으면 지금 import 중인 모듈을 알려 주는 `SealError`가 난다.
- **커넥션**(#21): `run`과 `run_sync`는 풀을 하나씩 가지며, 첫 실행이 연다. 커넥션을 기다리는 시간은 그 실행의 예산에 든다. `await app.aclose()`는 둘 다 닫고 `app.close()`는 `run_sync`의 것을 닫는다. `async with app:`과 `with app:`도 블록 끝에서, 취소로 끝날 때도, 같은 일을 한다. `run`의 풀은 그것을 연 이벤트 루프의 것이고 그 루프가 끝날 때 닫히므로, 다음 루프에서 앱을 다시 실행할 수 있다. (`asyncio.run`과 달리 태스크를 취소하지 않고 닫은 루프는 커넥션을 가비지 컬렉터에 남긴다.) 같은 시각에 다른 루프에서 실행하면 `UsageError`다. 실행은 커넥션을 최대 30초 기다리고, 예산이 더 짧으면 예산만큼 기다린다. 에러는 마지막 접속 시도가 실패한 이유를 알려 준다. fork된 프로세스는 자기 커넥션을 새로 연다. 그래서 gunicorn 같은 서버가 워커를 fork하기 전에 앱을 seal해도, 이미 사용했어도 괜찮다. `run`에 준 `timeout=`이 유스케이스의 것보다, 유스케이스의 것이 `TxDefaults`보다 앞선다.
- `replicas=`는 레플리카 지원(#34)과 함께 온다. 쿼리의 `after=`도 그렇다. 그 전까지 모든 쿼리는 `dsn`에서 실행된다.

### 4.2 엔티티, 값 객체, 이벤트

```python
# shop/billing/entities.py
from decimal import Decimal
from datetime import UTC, datetime
from platina import (
    Entity, value, event, Col, Id, Rel, Owned, pk, column, embedded, fk, parent_fk,
    many_to_one, owns_many, version_column, invariant, Check, Index, server_now,
)

@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")

class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")          # 기본값: 클라이언트에서 UUIDv7 생성
    number: Col[str] = column(unique=True, length=20)
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING, enum_as="text")
    paid_with: Col[PaymentMethod | None] = column(default=None)
    paid_at: Col[datetime | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")        # total_amount, total_currency 컬럼
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id,       # owned 자식 (ADR-0010)
                                         order_by=lambda: Item.position)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())

    class Meta:
        indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)
        checks = (Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)   # DB CHECK 제약으로 생성

    @invariant(fields=lambda: (Order.status, Order.total))  # Python에서만 검증하는 불변식
    def paid_requires_total(self) -> bool:
        return self.status is not OrderStatus.PAID or self.total.amount > 0

class Item(Entity, table="items"):                         # Order의 owned 자식
    id: Col[Id[Item]] = pk(generated="uuid7")
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)   # 생성자 파라미터가 아니라 Order.items.add(...)가 채운다
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()

@event(aggregate=lambda: OrderPaid.order_id)               # 어느 집계의 이벤트인지만 선언
class OrderPaid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    total: Col[Money]
    paid_at: Col[datetime]
    # 순서 번호(집계 버전, 트랜잭션 안 순번)는 엔진이 커밋 때 채운다. 손으로 쓰지 않는다.
```

- **엔티티는 `Entity`를 상속하고**, 테이블 옵션은 클래스 키워드로 넘긴다(ADR-0003). 클래스 데코레이터는 타입 체커가 생성자를 합성하게 할 수는 있지만 멤버를 추가하지는 못한다. 그래서 `Order.ref`, `Order.where`, `Order.stub`, `order.set`, `order.delete`에는 기반 클래스가 필요하다(스파이크 0001). `table=`은 필수이며 비어 있지 않은 문자열이고, `aggregate_root=`는 bool이며, 엔티티는 `Entity`만 상속한다. 클래스 키워드가 빠졌거나 알 수 없는 키워드이면 Python의 `TypeError`이고 두 체커 모두에서 타입 에러다. 값이 잘못된 경우와 다음 경우는 클래스를 만들 때 `UsageError`다(메인테이너, 2026-11-30):
  - `ref`, `where`, `stub`, `set`, `delete`라는 이름의 필드나 메서드;
  - `pk()` 필드가 정확히 하나가 아닌 것, 그리고 `"uuid7"`, `"identity"`, `"projection"`(읽기 모델, §4.10)이 아닌 `pk(generated=...)`; 둘 이상의 `version_column()` 필드(메인테이너, 2026-12-01);
  - `column(default=..., server_default=...)`을 함께 쓴 것;
  - 지정자가 어노테이션과 맞지 않는 관계(메인테이너, 2026-11-30): 관계 지정자가 없거나 컬럼 지정자를 쓴 `Rel[...]` / `Owned[...]`, 관계 지정자를 쓴 `Col[...]`, `Rel[...]` 아래의 `owns_many`나 `Owned[...]` 아래의 `one_to_many` / `many_to_one`, 정확히 `Rel[list[E]]` / `Owned[list[E]]`가 아닌 컬렉션 관계와 정확히 `Rel[E]` / `Rel[E | None]`이 아닌 `many_to_one`(`E`는 엔티티 클래스 하나의 이름이고, 그 둘레에 union, `Annotated`, 별칭, 중첩 리스트가 없어야 한다), 그리고 이미 정의된 `E`가 엔티티 클래스가 아니거나(`int`, `object`, 값) `Entity` 자신인 경우. 클래스보다 나중에 정의되는 이름만 seal에 남긴다. `Rel` / `Owned` 안의 따옴표로 감싼 타입이나 평가할 수 없는 타입은 `Col` 안에서처럼 거부한다(아래);
  - `@value`도 거부하는 것: `Col[...]`도 관계도 아닌 어노테이션(`ClassVar` 포함), 문자열이나 따옴표로 감싼 어노테이션, 어노테이션 없는 `Col`, 평범한 기본값이나 해시할 수 없는 기본값, `__post_init__`(직접 정의했든 상속했든), 그리고 `__init__`, `__eq__`, `__hash__`, `__setattr__`, `__delattr__`, `__init_subclass__`, `__slots__`를 정의한 클래스(`__repr__`은 유지한다);
  - `__copy__`, `__deepcopy__`, `__reduce__`, `__reduce_ex__`, `__replace__`, `__signature__`를 정의한 클래스(`Entity`가 거부하는 것, 즉 아래에서 다루는 복사와 pickle을 되살리게 된다), 그리고 `Entity`가 생성하는 멤버나 내부 이름을 이름으로 쓴 필드(`__eq__: Col[int]`, `__platina_state__: Col[int]`);
  - 엔티티에 붙인 `@value`나 `@event`, 그리고 `Entity(...)` 자체를 호출하는 것;
  - 베이스 없는 클래스가 아니거나, 던더 이름을 빼면 속성이 `indexes`(`Index(lambda: ...)`의 튜플)와 `checks`(`Check(lambda: ...)`의 튜플)뿐이 아닌 `Meta`, 그리고 `staticmethod`, `classmethod`, `property`, `cached_property`로 감싼 `@invariant`(#9 부분 E3, 메인테이너 2026-12-01). `Meta`나 `@invariant`를 가진 `@value`나 `@event` 클래스는 데코레이트할 때 `UsageError`다: 제약은 엔티티의 것이다.

  `Entity` 앞에 놓인 믹스인이 `super().__init_subclass__()`를 호출하지 않으면 이 검사들을 건너뛴다. 그러면 그 클래스는 처음 쓰일 때 "`Entity`만 상속한다" 에러로 거부된다. 이미 만든 엔티티에 `__init__`을 다시 호출하는 것은 값 객체와 마찬가지로 `UsageError`다.
- **이벤트**(`@event`, #9)는 키워드 생성자로 만들고, 불변이며, 필드로 동등성과 해시를 정한다. 순서 비교는 없다. Phase 1a에서 이벤트 필드에는 아무것도 붙지 않는다(`order_id: Col[Id[Order]]`): 기본값이나 필드 지정자는 `column()`을 포함해 클래스를 데코레이트할 때 `UsageError`다. 나머지 선언 규칙은 `@value`의 것이다: 엔티티에 붙이거나 두 번 적용한 `@event`, 문자열이나 따옴표로 감싼 어노테이션, `Col[...]`이 아닌 어노테이션(관계 포함: 이벤트에는 관계가 없다), 생성되는 멤버, `__post_init__`, 상속한 필드는 클래스를 데코레이트할 때 거부되고, 이벤트의 서브클래스는 정의할 때 거부된다. `aggregate=`(`lambda: OrderPaid.order_id`, 타입은 `Callable[[], Column[Any, Any]]`)는 평가하지 않은 채 저장하고, seal이 이를 검사한다(메인테이너, 2026-11-30).
- **모든 필드는 `Col[T]`로 선언한다.** 평범한 어노테이션(`status: OrderStatus = column(...)`)으로는 타입 체커가 클래스 접근(`Order.status`)도 `OrderStatus`로 본다. 클래스에서는 `Column[Order, OrderStatus]`(컬럼이 자신을 선언한 클래스를 안다), 인스턴스에서는 `OrderStatus`로 보이려면 어노테이션 자체가 디스크립터 타입이어야 한다. SQLAlchemy 2.0이 `Mapped[T]`를 쓰는 이유와 같다. 이벤트 필드와 값 객체 필드도 마찬가지다(프로젝션 키의 `OrderPaid.user_id`, 임베디드 경로의 `Money.amount`, ADR-0004).
- **값 객체**(`@value`, #9)는 키워드 생성자로 만들고(`Money(amount=Decimal("1000"))`), 불변이며, 필드를 선언 순서대로 비교해 동등성과 순서를 정한다(ADR-0003 Decision 5). 지정자가 없는 필드는 평범한 컬럼이고, `column(default=...)`이 기본값을 준다. 다음은 클래스를 데코레이트할 때 `UsageError`다: `Col[...]`이 아닌 어노테이션(`ClassVar` 포함, 그리고 관계: 값에는 관계가 없다), 그 밖의 지정자, 서버 기본값, `unique=True`(어떤 행끼리 값이 겹칠 수 없는지는 테이블의 규칙이다), 평범한 `= default`, 해시할 수 없는 기본값(모든 값이 이를 공유하게 된다), 베이스에서 상속한 필드, `Col` 안의 따옴표로 감싼 타입(`Col["Later"]`, `Col[Annotated["Later", 7]]`: 따옴표로 감싼 이름은 끝내 평가되지 않는다. `Annotated`의 메타데이터와 `Literal`의 값은 타입이 아니므로 `Col[Annotated[int, "x"]]`와 `Col[Literal["a", "b"]]`는 선언된다. 이 검사는 클래스를 만들 때 Python이 평가한 것만 보므로, 나중에 정의되는 제네릭의 인자나 `type` 별칭 안의 따옴표는 남은 빈틈이다, §8.2), 클래스를 만들 때 Python이 일부조차 평가할 수 없었던 `Col[...]`(`Later`를 나중에 정의하는 `Col[Annotated[Later, 7] | None]`은 전체가 전방 참조 하나로 돌아온다. 오류는 `Later`를 짚고, `Col[Annotated[Later | None, 7]]`은 선언된다), `@value`가 생성하는 멤버(`__init__`, `__eq__`, 순서 비교, `__setattr__`, `__slots__`, ...), 그리고 `@value`가 결코 호출하지 않는 `__post_init__`(직접 정의했든 상속했든. 값에는 검증 훅이 없다, [ADR-0016](../adr/0016-when-an-invariant-runs.md)). 클래스가 정의한 `__repr__`은 유지한다. Phase 1a에서 값 클래스는 서브클래싱할 수 없고, `from __future__ import annotations`를 쓴 모듈은 거부한다: 그 어노테이션은 코어가 평가할 수 없는 문자열이다(메인테이너, 2026-11-30).
- **스냅샷은 불변이다.** `order.status = PAID`는 에러이고, 쓰기는 오직 `.set(...)`, `insert(...)`, `.delete()`로 한다(§4.4). 컬렉션 필드는 인스턴스에서 읽기 전용 `Sequence[Item]`이다.
- **생성은 키워드 생성자다**: `Order(number="A-1", total=..., user_id=...)`. 이벤트, 값과 같다. 필수 필드 누락은 두 체커 모두에서 타입 에러이고, 생성되는 키, `version_column()`, 서버 기본값, 관계, owned 자식의 부모 키는 파라미터가 아니다(§8.2 "생성 문법", ADR-0003).
- **owned 자식의 키는 부모가 채운다.** 자식은 이 키를 `parent_fk(lambda: Order)`로 선언하므로, `Item(sku=..., price=..., position=...)`은 `order_id`를 받지 않고 부모가 `Order.items.add(item)`로 그 키를 공급한다. 키를 넘기면 두 체커 모두에서 타입 에러이므로, 새 자식을 다른 부모의 키로 만들 수 없다. owned가 아닌 관계의 자식은 키를 `fk`로 선언하고 다른 컬럼처럼 생성자에 넘긴다(#49, [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md)). 새 루트의 owned 자식은 `insert(t, Transfer.legs.add(...))`에서 추가하고, owned가 아닌 관계에는 `add`가 없다(§4.4, [ADR-0010](../adr/0010-writes-beyond-set.md)). seal은 `owns_many`, `parent_fk`, `aggregate_root=True`를 서로 대조해 검사한다([ADR-0010](../adr/0010-writes-beyond-set.md)). 두 선언은 모두 남는다. 자식의 생성자에는 자신의 필드 지정자가 필요하고, 루트의 연산에는 `Owned[...]` 어노테이션이 필요하기 때문이다. `parent_fk`, `owns_many`, `Owned`가 최종 이름이다(#9). **자식은 다른 부모로 옮겨지지 않는다**(#9): `parent_fk` 컬럼에 대한 `.to()`는 호출 시점에 `UsageError`이고, 이것이 키를 다른 부모로 가리키게 할 모든 경로 - 자식 갱신(`Order.items.update(item, Item.order_id.to(...))`), 집합 변경, `item.set(...)` - 를 덮는다(스파이크 0006 O9). 로드한 자식의 `add`도 `UsageError`다([ADR-0010](../adr/0010-writes-beyond-set.md)). 다른 부모에 속해야 할 자식은 제거하고 새 자식을 추가한다. **생성한 자식은 키를 보여 주지 않는다**(#76): `Order.items.add(item)`은 자식을 담아 둘 뿐이고, 키는 변경을 만들 때 `order.set(...)`이나 `insert(t, ...)`의 수신자가 공급한다. 그래서 키는 변경으로부터 만들어지는 스냅샷(`r.inserted(Item)`, 뒤 `chain` 단계의 뷰, 이후의 로드)에 있고, `item`에는 결코 없다(`add`도 객체를 바꾸지 않는다). 생성한 자식에서 `item.order_id`를 읽으면 `UsageError`이고, 그 힌트는 언제나 스코프 안에 있는 부모의 id(`order.id`)를 알려 준다.
- **동등성**(#54): 두 스냅샷은 엔티티 타입이 같고 모든 컬럼 값(임베디드 값 포함)이 같으면 같다. 관계와 무엇이 로드됐는지는 비교하지 않는다. 아직 값이 없는 컬럼(새 엔티티의 서버 기본값, `version`, `identity` 키, 생성한 owned 자식의 부모 키)은 양쪽 모두 값이 없을 때만 같다. 해시는 엔티티 타입과 기본 키다. ref에 대한 `==`와 `hash()`는 `UnloadedReference`를 낸다(ADR-0003 Decision 4). 호출자가 생성한 owned 자식의 부모 키도 이런 컬럼이며, 예외는 없다(#76): 생성한 자식과 나중에 그 행에 대해 만들어지는 스냅샷은 같지 않으므로, 같은 행인지 검사할 때는 id를 비교한다. 부모 키는 결코 기본 키의 일부가 아니므로 해시에는 영향이 없다.
- **값이 없는 컬럼은 읽을 수 없다**(#76): 새 엔티티에서 아직 값이 없는 컬럼 - 커밋 전의 `identity` 키, 서버 기본값, `version`, 호출자가 생성한 owned 자식의 부모 키 - 을 읽으면 엔티티와 필드를 알려 주는 평범한 `UsageError`다. `version`도 값 없이 시작한다. `==`는 에러를 내지 않고(위의 규칙), `repr()`은 그 컬럼을 값 없음(unset)으로 보여 주며, 그런 컬럼으로 만든 이벤트나 `returning(...)`은 명시적인 읽기이므로 그 줄에서 에러를 낸다.
- **`owns_many(...)`**(어노테이션 `Owned[list[Item]]`)는 집계에 속한 자식을 선언한다. 자식이 바뀌면 루트의 `version`도 함께 오른다(JPA `OPTIMISTIC_FORCE_INCREMENT`). 그래서 편집 화면이 주문과 항목을 같이 다룰 때 항목만 바뀐 경우도 요청 사이 낙관적 락(§4.6)에 걸린다. owned 관계의 행은 루트를 통해서만 쓰고, 루트를 삭제하면 함께 삭제된다(§4.4). 일반 FK 자식(예: 게시글의 댓글)은 `one_to_many(...)`로 `Rel[list[...]]`를 선언한다. 이들은 루트를 건드리지 않고, 관계에 쓰기 연산이 없으며, 직접 쓴다(`insert(Comment(post_id=...))`). `owned=` 플래그는 없다. 동작이 다르므로 이름이 다르다([ADR-0010](../adr/0010-writes-beyond-set.md)). [ADR-0010](../adr/0010-writes-beyond-set.md)에서 정했다: 소유는 한 단계 깊이다. `aggregate_root=True` 클래스만 `owns_many`를 선언하므로, owned 자식은 스스로 아무것도 소유하지 않는다.
- **클래스와 인스턴스에서의 관계**(#9): `Order.items`는 `OwnedRelation[Order, Item]`, `Post.comments`는 읽기 전용 `Relation[Post, Comment]`, `Order.user`는 `RelColumn[Order, User]`다. 인스턴스에서 컬렉션은 읽기 전용 `Sequence[E]`이고, 단일 관계는 그 `T`다. 관계 지정자의 타입은 키 컬럼이 정한다: `owns_many(lambda: Item.order_id, ...)`와 `one_to_many(...)`는 자식 엔티티를 컬럼에서, `many_to_one(via=...)`는 대상을 `Id[T]` 키에서 얻는다(§8.2). 관계는 생성자 파라미터가 아니고 - 넘기면 타입 에러이자 `TypeError`다 - `==`, `hash()`, `repr()`에도 들어가지 않는다. 클래스 접근 객체는 불변이라 `copy`와 `deepcopy`는 같은 객체를 돌려준다. **인스턴스에서 관계를 읽으면**(#11) 로드된 것만 돌려주고, 읽는 시점에 로드하지는 않는다: 유스케이스가 선언하지 않은 관계는 `RelationNotLoaded`, ref는 `UnloadedReference`다. 새 엔티티에는 로드된 관계가 없으므로 읽으면 평범한 `UsageError`다. 빈 목록을 주지 않는 이유는, 같은 `insert(...)`에 자식이 들어 있는 루트에는 틀린 답이기 때문이다.
- **클라이언트 생성 ID가 기본값이다.** Python 3.14의 `uuid.uuid7()` 덕분에 순수 함수 안에서 새 엔티티의 ID를 안다. `generated="identity"`도 지원하지만, 그 경우 ID는 커밋 결과(`result.created(Tick)`)로만 얻는다. 코어는 `uuid7()`을 직접 부르지 않는다. `Order(...)`는 엔진이 호출마다 설치한 소스에서 ID를 받고, 테스트의 직접 호출과 `Order.stub()`은 결정적인 대체 시퀀스를 쓰며, 유스케이스나 step 밖에서 부른 `Order(...)`는 `UsageError`다(ADR-0002). `identity` 키를 쓰는 엔티티도 그렇다. 기준은 호출이 활성 상태인지이기 때문이다(메인테이너, 2026-11-30). 키는 로드한 행의 키처럼 평범한 `UUID`로 저장하고, `Id[E]`는 타입 수준에서만 이를 구별해 표시(brand)한다. SERIALIZABLE에서 계속 커지는 키(uuid7, identity)는 테이블의 최근 행을 읽고(새 부모를 가리키는 자식의 외래 키 검사 포함) 같은 테이블에 INSERT하는 커맨드끼리 충돌하게 만든다. [ADR-0007](../adr/0007-ever-increasing-entity-keys.md)(Proposed)은 무작위 기본값을 제안한다.
- 다른 클래스를 참조하는 곳은 `lambda`로 늦게 평가한다. 문자열 참조는 쓰지 않는다.
- 테스트용 인스턴스는 `Order.stub(...)`(#11)이고, 로드한 스냅샷이다. **stub은 값을 지어내지 않는다.** 채워 주는 것은 `uuid7` 키, NULL이 될 수 없는 외래 키의 UUID(둘 다 대체 시퀀스에서 얻는다), 선언된 기본값, 그리고 관계가 정하는 키뿐이다(`Order.stub(user=user)`는 `user_id`를 정하고, 컬렉션의 자식은 owned이든 아니든 자신을 받은 stub의 키를 가진다). 테스트가 준 키는 결코 바꾸지 않는다. 관계와 모순되는 키는 `UsageError`이고, 한 컬렉션에 같은 행을 두 번 넣는 것도 그렇다. 이렇게 키를 채운 자식은 새 객체이고 넘긴 stub은 그대로이므로, 테스트는 자식을 부모에게서 읽는다(`order.items[0]`). 주지 않은 다른 컬럼을 읽으면 값을 넘기라고 알려 주는 `UsageError`가 나므로, 아무도 고르지 않은 값으로 테스트가 통과하는 일이 없다. 주지 않은 관계는 `RelationNotLoaded`다. 이름과 값은 stub을 만들 때 검사한다(키워드는 타입으로 검사되지 않는다, #50).

### 4.3 Repository: 찾는 법, 로드 프로필, 조회, 집합 변경

**Repository도 IO를 하지 않는다.** 쿼리와 변경을 서술할 뿐이고, 실행은 `app`이 한다.

```python
# shop/billing/repos.py
from platina import Repository, Profile, Finder, query, dto, select, Select, count, Changes

@dto
class OrderSummary:
    id: Id[Order]
    number: str
    total: Decimal
    item_count: int

class OrderRepo(Repository[Order]):
    # 1) 찾는 법: 호출하면 타입이 붙은 ref(자리표시자)를 돌려준다
    by_number = Finder(Order.number)            # orders.by_number("A-1") -> Order (Finder[Order, str])

    # 2) 로드 프로필: 이름 붙은 EntityGraph
    payable = Profile(Order.items, Order.user)
    with_item_count = Profile(Order.items.count())
    # for_update = Profile(Order.items, lock="for_update")   로드 단계에서 행 락: 일찍 실패할 뿐 40001을 피하지 못한다 (ADR-0005); 아직 없음: 남길지는 #64에서 정한다

    # 3) 조회: Query 경로 전용, 결과는 DTO (읽기 전용)
    @query
    def summaries(self, user_id: Id[User], limit: int = 20) -> Select[OrderSummary]:
        return (
            select(OrderSummary,
                   id=Order.id, number=Order.number,
                   total=Order.total.path(Money.amount), item_count=count(Item.id))
            .join(Order.items, outer=True)
            .where(Order.user_id == user_id)
            .group_by(Order.id)
            .order_by(Order.created_at.desc())
            .limit(limit)
        )

class WalletRepo(Repository[Wallet]):
    by_user = Finder(Wallet.user_id)            # wallets.by_user(uid) -> Wallet. user_id는 fk(..., unique=True)

orders, wallets = OrderRepo(), WalletRepo()
```

```python
class OrderRepo(Repository[Order]):
    # 4) 집합 변경 팩토리: 순수 함수, Changes를 돌려줄 뿐
    def expire_older_than(self, cutoff: datetime) -> Changes:
        return (
            Order.where(Order.status == OrderStatus.PENDING, Order.created_at < cutoff)
                 .set(Order.status.to(OrderStatus.EXPIRED))
                 .emit_each(OrderExpired, order_id=Order.id)   # 이벤트 순서 번호는 RETURNING으로 채움
        )
```

- **ref는 자리표시자다.** `Order.ref(id)`와 `orders.by_number("A-1")`는 타입상 `Order`지만, 실제로는 "이 행을 로드해 달라"는 표시다. 호출 측에서 ref의 필드를 읽거나 **ref에 `.set`이나 `.delete()`를 하면** 즉시 `UnloadedReference` 에러다. `.set`을 막는 이유는, 로드와 `@invariant` 검사를 건너뛰는 쓰기가 되기 때문이다. 로드 없이 쓰고 싶으면 `Order.where(Order.id == x).set(...)` 집합 변경으로 명시한다(seal에서 불변식 검사를 받는다).
- **`Order.where(pred, *preds)`는 `RowSet[Order]`다**: 조건에 맞는 `Order`의 행들이며, `.set(...)`(집합 변경)과 `.delete()`를 가진다. `Changes`가 아니므로 그 자체로 반환하거나 `+`로 더할 수 없다. 술어는 하나 이상 필요하다. `Order.where()`는 두 체커 모두에서 타입 에러이고, 언팩한 리스트가 런타임에 비어 있으면(`Order.where(*preds)`) `UsageError`다(스파이크 0007; [ADR-0010](../adr/0010-writes-beyond-set.md)). 바뀌는 것은 `Entity.where`뿐이고, 관계의 `.where(...)`(부분 로드, §4.7)와 쿼리의 `where`는 바뀌지 않는다. 행 집합은 로드이기도 하다: 조건에 맞는 행을 로드하려고 `Load.after` 함수가 이것을 돌려준다(§4.7, [ADR-0011](../adr/0011-row-set-loads.md)). 이 부분은 구현되었고(#83), 행 집합의 `.set(...)`과 `.delete()`는 #33에서 들어온다. 행 집합은 값이다: 엔티티와, 쓴 순서대로의 술어로 같음과 해시가 정해지므로, 테스트는 함수가 돌려준 것을 `==`로 비교한다. 참거짓 값은 없고, 다른 엔티티의 컬럼에 대한 술어는 `UsageError`다(타입이 먼저 거부한다).
- **술어**(#9): 컬럼을 정확히 그 타입의 값, 또는 값 타입이 같은 컬럼과 `==`, `!=`, `<`, `<=`, `>`, `>=`로 비교한다. null을 허용하는 컬럼에는 `Order.paid_at.is_null()` / `.is_not_null()`이 있다. `Order.status.in_(PAID, SHIPPED)`는 타입상 값을 하나 이상 받으므로 리스트는 별표로 풀어 넘긴다(`Order.sku.in_(*skus)`) - 런타임에 비어 있는 것으로 드러난 언팩은 항상 거짓인 술어다(메인테이너, 2026-12-01). `bool` 컬럼은 `==`로 검사한다(`Order.active == True`. ruff에서는 `# noqa: E712`가 필요하다). 술어에도 컬럼에도 진릿값이 없다: `if Order.active:`, `not Order.active`, `pred1 and pred2`는 `UsageError`를 낸다. 타입이 닿지 않는 곳의 규칙은 §8.2에 있다.
- **요청 사이 낙관적 락**: `Order.ref(id, expected_version=v)`로 넘기면, 로드한 버전이 다를 때 `VersionMismatch`다. 편집 화면을 열 때 받은 버전을 저장 요청에 실어 보내는 패턴(HTTP `If-Match`)이다.
- Finder 인자는 컬럼 타입으로 검사되고, 호출할 때도 검사한다. 키워드 문자열이 없다. `Repository[Order]`의 Finder는 `Order`의 컬럼으로 만들어야 하고, 다른 엔티티의 컬럼은 Finder를 읽는 곳에서 타입 에러이고(ADR-0004), 클래스를 만들 때 `UsageError`다(#11). 리포지토리는 엔티티 하나를 지정한다(`Repository[Order]`). ref의 에러 메시지에는 ref의 컬럼만 나오고 값은 나오지 않는다. 클래스는 엔티티의 컬럼 하나면 무엇이든 받는다. Finder가 한 행을 찾도록, 그 컬럼이 기본 키이거나 `unique=True`로 선언됐는지는 seal이 검사한다(#14). 사용자마다 지갑이 하나인 경우처럼 `fk(...)`도 `unique=True`를 받는다.
- **쿼리는 자신이 select하거나 join한 엔티티만 참조할 수 있다.** 그 밖의 엔티티 컬럼은 쿼리 서술을 만들 때 거부된다. 이는 타입으로 검사하지 않는다. 여러 엔티티의 컬럼을 받는 호출에서 pyright와 mypy가 소유자를 다르게 추론하기 때문이다(ADR-0004). seal에서도 잡을 수 있는지는 열린 질문이다(#52).
- **`@query`가 반환하는 것**(#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md)): `Select[Dto]` 또는 `Query[Dto]`. `@dto`는 행의 클래스를 만들며, 고정된 키워드 전용 dataclass다. `select(Dto, 필드=컬럼, ...)`은 모든 필드를 적는다. `join`은 관계를 받으므로 조건은 선언된 것이고, 뒤의 `join`은 이미 join한 엔티티에서 시작할 수 있다. 한 쿼리에서 엔티티는 한 번씩만 읽고 집계는 `count(...)`뿐이다. 나머지는 SQL로 쓴다(§4.9). 필드와 맞지 않는 타입, 그룹에 없는 컬럼, outer join 뒤의 컬럼을 `None` 없는 필드에 담는 것은 서술을 만들 때 `UsageError`다.
- **Repository는 선택이다.** 처음엔 유스케이스 시그니처에 `Load(...)`를 직접 쓰다가, 같은 로드가 반복되면 `Profile`로 옮긴다.
- **모듈 경계**: Repository는 자기 모듈의 엔티티만 다룬다. `Module("billing", exposes=[orders.summaries])`로 공개한 조회만 다른 모듈에서 쓸 수 있다.

### 4.4 쓰기 문법: `.set`, `insert`, `.delete()`

> 메인테이너가 #57과 #60에서 [ADR-0010](../adr/0010-writes-beyond-set.md)으로 결정했다(2026-11-26 수락).

| 연산 | 의미 | 생성 SQL |
|---|---|---|
| `Order.status.to(v)` | 값 대입 (`v`는 `Column[Order, T]`의 `T`로 검사). 기본 키, 부모 키, `version`은 그 호출에서 `UsageError`이고, `@value`나 `@event`의 필드도 마찬가지다: 행을 쓰는 것은 엔티티뿐이다(#9) | `SET status = $1` |
| `Product.stock.add(n)` | 값 타입이 정확히 `int`, `float`, `Decimal`인 컬럼의 DB 쪽 증가. 다른 컬럼은 타입 에러이고, 기본 키, 외래 키, 부모 키, `version`, null을 허용하는 숫자, `@value`나 `@event`의 필드는 그 호출에서 `UsageError`다(#9, §8.2) | `SET stock = stock + $1` |
| `Wallet.balance.path(Money.amount).add(n)` | 임베디드 값 일부의 DB 쪽 증감 (현재 값을 읽지 않음. 같은 행을 동시에 쓰는 쪽끼리는 여전히 40001로 충돌, ADR-0005) | `SET balance_amount = balance_amount + $1` |
| `Order.items.add(item)` | owned 관계에 새 자식 추가. 부모가 자식의 `parent_fk` 키를 채운다(§4.2) | `INSERT` + 루트 version 증가 |
| `Order.items.remove(item)` | owned 관계의 로드한 자식 삭제 | `DELETE` + 루트 version 증가 |
| `Order.items.update(item, Item.price.to(p))` | owned 관계의 로드한 자식 갱신. 컬럼 연산만(소유는 한 단계 깊이) | `UPDATE` + 루트 version 증가 |
| `insert(payment)` | 새 행 하나 삽입. 컬럼 값은 생성자에서 온다 | `INSERT` |
| `insert(t, Transfer.legs.add(leg), ...)` | 새 루트를 그 owned 자식과 함께 삽입 (`add`만) | 루트의 `INSERT`, 그다음 자식의 `INSERT` |
| `order.delete()` | 로드한 행 삭제. 루트라면 그 owned 관계의 모든 행도(로드 여부와 무관) | 루트 키로 owned 관계와 루트를 삭제하는, 엔진이 내는 문장 하나(§10.7) |

```python
order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))   # 로드한 행
Order.where(...).set(Order.status.to(OrderStatus.EXPIRED))             # 집합 변경, 같은 연산
insert(Payment(order_id=order.id, amount=order.total))                 # owned가 아닌 새 행
t = Transfer(amount=amount)
insert(t, Transfer.legs.add(Leg(account_id=src.id, side=LegSide.CREDIT, amount=amount)),
          Transfer.legs.add(Leg(account_id=dst.id, side=LegSide.DEBIT, amount=amount)))
src.delete()                                                           # 주문과 그 항목, 티켓
user.set(User.addresses.add(Address(line1=..., city=...)), User.addresses.update(old, Address.city.to(city)),
         User.addresses.remove(gone), User.default_address_id.to(new_default.id))   # 유스케이스 9: 로드된 루트의 owned 자식, .set 하나로
```

- **연산마다 동사 하나.** `.set`은 로드한 스냅샷을 수정한다(컬럼 연산, 그리고 그 스냅샷의 owned 관계에 대한 관계 연산). `insert`는 새 행을 쓰고, `.delete()`는 로드한 행을 삭제한다. 생성, 수정, 삭제는 서로 다른 연산이다(ADR-0003). `insert_all`은 대량 경로로, 또 다른 연산이다(§4.8).
- **owned 행은 루트를 통해서만 쓴다.** `owns_many` 관계의 행은 루트의 `version`을 올리는 `Order.items.add / update / remove`로 쓴다. 그 밖의 행은 모두 직접 쓴다: `insert(Payment(...))`, `payment.set(...)`, `payment.delete()`. owned가 아닌 관계에는 쓰기 연산이 없다. `Order.payments.add(...)`는 두 체커 모두에서 타입 에러다(스파이크 0007). 타입이 막지 못한 호출자가 `Order.items.add / remove / update`에 자식 클래스의 엔티티가 아닌 것을 넘기거나, `update`에 자식 클래스의 컬럼 연산이 아닌 연산을 넘기면 그 호출에서 `UsageError`다(#9, 메인테이너 2026-11-30). 연산 없는 `update(item)`은 유효하다. owned 자식을 직접 쓰는 것 - `item.set(...)`, `item.delete()`, `insert(Item(...))` - 은 그 호출에서 `UsageError`이고, 대신 쓸 루트 연산을 알려 준다. 자식의 부모 키는 쓰지 않는다: `parent_fk` 컬럼에 대한 `.to()`는 연산을 만들 때 `UsageError`다(§4.2, #9).
- **새 엔티티, 로드한 엔티티, ref**는 한 타입을 공유하므로, 이들의 오용은 호출 시점에 검사하는 런타임 규칙이다: 새 엔티티에 대한 `.set`은 `UsageError`다(값은 생성자에, owned 자식은 `insert`에 넣는다). ref에 대한 `.set`과 `.delete()`는 `UnloadedReference`를 낸다. 단계에서 만들고 끝내 삽입하지 않은 엔티티는 그 단계가 반환할 때 `UsageError`다. 코어는 받을 행을 알기 전에 관계 연산을 만들므로, 자식의 오용은 `Order.items.add(...)`가 연산을 만들 때가 아니라 그 연산을 받는 `.set`이나 `insert`에서 실패한다(#13). 새 엔티티의 `.delete()`, 로드한 스냅샷이나 stub의 `insert`, 로드한 스냅샷의 `add`, 새 엔티티나 다른 루트의 자식에 대한 `update` / `remove`, 새 엔티티에서 아직 값이 없는 컬럼(커밋 전의 `identity` 키, 서버 기본값, `version`, 호출자가 생성한 owned 자식의 부모 키. §4.2, #76) 읽기는 `UsageError`다. ref의 `insert`, `add`, `update`, `remove`는 `UnloadedReference`를 낸다. 빈 `.set()`이나 연산 없는 `update(item)`은 아무것도 바꾸지 않고 `version`도 올리지 않는다. `identity` 키를 가진 루트의 owned 자식은 Phase 1a에서 거부한다. 새 루트의 자식에는 `RETURNING`으로 받는 루트의 키가 필요하기 때문이다(`owns_many`를 선언한 `identity` 키 클래스는 `SealError`). 전체 표는 ADR-0010에 있다.
- **삭제.** `order.delete()`는 유스케이스가 그 행들을 로드했는지와 무관하게 루트와 그 owned 관계의 모든 행을 삭제한다. owned가 아닌 행은 건드리지 않으므로, 삭제된 행을 여전히 참조하는 행이 있으면 커밋이 `ForeignKeyViolation`으로 실패한다(§10.12). 같은 유스케이스에서 그 행을 먼저 삭제하거나 다른 행을 가리키게 한다. DELETE는 엔진이 낸다(`ON DELETE CASCADE` 없음). 삭제되는 루트의 테이블마다 문장 하나가 모든 owned 관계와 루트를 삭제한다: `WITH c1 AS (DELETE FROM items WHERE order_id = ANY($1)), ... DELETE FROM orders WHERE id = ANY($1)`. 그래서 루트가 자기 owned 테이블을 가리키는 FK(`User.default_address_id`)와 owned 테이블 사이의 FK에는 순서가 필요 없고(NO ACTION FK는 문장 전체가 끝난 뒤 검사한다. PostgreSQL 18), 이 문장은 집계 안을 가리키는 참조를 없애는 모든 변경 뒤에 실행된다(§10.7). `expected_version`은 모든 쓰기와 마찬가지로 로드에서 검사하고, DELETE는 UPDATE처럼 기본 키로 한다. 삭제되는 루트에 대한 동시 `add`는 SERIALIZABLE에서도 REPEATABLE READ에서도 재시도되는 `40001`이다(`add`가 루트의 `version`을 올린다). 이 경합을 `ForeignKeyViolation`으로 바꿀 수 있는 것은 그 증가를 건너뛰거나 READ COMMITTED로 실행하는 Platina 밖의 쓰기 쪽뿐이다. owned가 아닌 행의 동시 삽입(`insert(Payment(order_id=...))`. `version`을 올리지 않는다)은, 그것이 먼저 커밋하면 어느 수준에서든 삭제 쪽에 `ForeignKeyViolation`을 주고, 삭제가 먼저 커밋하면 그 자신이 `40001`을 받는다. `ForeignKeyViolation`은 재시도하지 않는다. 재시도해도 커밋된 그 행을 다시 만나기 때문이다. 한 단계 안에서 한 스냅샷의 삭제와 `.set`은 `ConflictingWrites`다. `chain`에서 앞 단계의 `.set`과 뒤 단계의 `.delete()`는 삭제를 남긴다. 집합 단위의 `Order.where(...).delete()`는 집계 규칙을 결코 조용히 건너뛰지 않는다. 그 규칙을 어떻게 지키는지는 #33에서 정한다. 삭제된 집계의 이벤트는 #23에서 정한다.
- **연산 모으기.** 관계 연산(`RelOp[Order]`)은 컬럼 연산(`Op[Order]`)이 아니므로, 집합 변경은 이를 타입으로 거부한다. 한 `.set`을 위해 둘을 모으는 리스트는 `list[Op[Order] | RelOp[Order]]`이고, 공개 별칭 `SetOp[O]`(#13. `.set`이 받는 것이다. `insert`와 `.delete()`도 쓰기라서 작업용 이름 `Write`는 실제보다 많은 것을 뜻했다)로 `list[SetOp[Order]]`라고 쓴다.
- 필드 이름은 속성 참조라 오타가 타입 에러가 되고, 값 타입도 검사된다. 연산은 자신이 속한 엔티티도 함께 지닌다. `order.set(Wallet.balance.to(m))`, `Order.where(...)` 안의 다른 엔티티 연산이나 `Order.items.update(item, ...)` 안의 다른 엔티티 연산, 잘못된 타입의 자식은 타입 에러다(ADR-0004).
- 한 단계 안에서는 `+`로 변경을 모은다: `order.set(...) + wallet.set(...) + emit(...)`. 한 함수는 하나의 스냅샷만 보므로 오래된 값을 읽을 여지가 없다. 같은 필드를 두 번 쓰면 `ConflictingWrites`다. `+`는 순서와 관계없이 합칠 수 있는 것을 합친다. 서로 다른 컬럼을 쓰는 한 행의 두 `.set`은 쓰기 하나가 되고, 임베디드 값과 그 일부는 같은 필드이며, 한 행의 자식에 대한 연산은 그 행의 쓰기에 합쳐진다. `Changes()`는 아무것도 바꾸지 않고(반복문의 시작), 반환하지 않은 `Changes`에는 효과가 없다. `emit(event)`는 `@event` 클래스의 인스턴스를 받고, 이벤트는 `+`의 순서를 지킨다(#13).
- **임베디드 경로**는 `Order.total.path(Money.amount)`(`Column[Order, Decimal]`)로 쓴다. 다른 클래스의 필드를 넘기면 타입 에러다. 값 객체의 일부는 경로를 통해 증감하고(`Wallet.balance.path(Money.amount).add(n)`), 값 전체는 `Order.total.to(Money(...))`로 쓴다. `Order.total.amount`는 제네릭 컬럼으로 타입을 붙일 수 없고, 값 객체에 두 번째 증감 문법을 두는 안은 기각했다(ADR-0004). `path()`는 수신자가 `embedded(...)` 필드이고 인자가 그 값 클래스의 필드인지도 그 호출에서 검사한다(`UsageError`). 경로는 한 필드 깊이까지만 가므로, 경로 컬럼에는 `path`가 없다. Phase 1a에서는 일부에 대입하지 않는다: `Order.total.path(Money.amount).to(x)`는 그 호출에서 `UsageError`이고, 힌트는 값 전체 쓰기다(메인테이너, 2026-11-30. #33에서 다시 검토한다).
- **값은 결코 피연산자가 아니다.** `.to()`나 `.add()`에 넘긴 컬럼, 경로, 술어는 그 호출에서 `UsageError`다: 컬럼은 결코 다른 컬럼으로부터 쓰지 않는다(ADR-0004).

### 4.5 유스케이스: 시그니처와 호출

```python
# shop/billing/usecases.py
from typing import Annotated
from platina import usecase, step, Load, Now, INJECTED, Changes, emit

type PayableOrder = Annotated[Order, orders.payable]          # Repository 프로필 재사용
type ChargeableWallet = Annotated[Wallet, Load()]             # 루트만 로드

@usecase
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    if order.status is not OrderStatus.PENDING:
        raise AlreadyPaid(order.id)
    if wallet.balance < order.total:
        raise InsufficientBalance(wallet.id)
    return (
        order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))
        + wallet.set(Wallet.balance.path(Money.amount).add(-order.total.amount))
        + emit(OrderPaid(order_id=order.id, user_id=order.user_id, total=order.total, paid_at=now))
    )
```

**호출: 서술(`bind`)과 실행(`app.run`)을 나눈다**

```python
result = await app.run(
    pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user.id)),
    idempotency_key=request_id,        # 실행 옵션은 bind가 아니라 run에. 없으면 자동 uuid7
)
result.run_id           # 실행 ID
result.token            # 일관성 토큰 (xid, LSN)
result.created(Tick)    # identity 키 엔티티의 새 행에 데이터베이스가 만든 키
result.events           # 커밋된 도메인 이벤트
result.value            # Changes.returning(v)로 돌려준 값
result.already_done     # 같은 ID의 실행이 이미 커밋돼 있었고, 이번 실행은 아무것도 바꾸지 않았다
```

- **`Load()`는 관계 없이 행만 로드한다.** 타입이 엔티티뿐인 파라미터 `wallet: Wallet`도 같은 뜻이다. 아무것도 로드하지 않는 `@step`은 이 형태를 쓴다.
- **타입 검사가 ParamSpec만으로 된다.** `Usecase[P]`의 `bind(*args: P.args, **kwargs: P.kwargs)`는 `pay`와 시그니처가 같다. ref가 타입상 엔티티이고, 실행기가 넣어 주는 파라미터(`Now`, `Actor`, `RequestId`)는 기본값 `INJECTED`를 가지므로 `bind`에서 빠진다(그리고 `bind`에 넘길 수 없다).
- **실행기가 채우는 파라미터는 모두 표시 하나로**(#48): 주입 타입(`Now`, `Actor`, `RequestId`)이나 의존 로드(`Load.when`, `Load.after`, §4.7). seal은 기본값과 선언을 양방향으로 검사한다. 그런 파라미터에 `= INJECTED`가 없는 것도, 다른 파라미터에 `= INJECTED`가 붙은 것도 고칠 방법을 보여 주는 `SealError`다. 실행기가 채우는 파라미터를 `bind`에 명시적으로 넘기면 `UsageError`로 거부한다. 실행기는 시도마다 그 값을 새로 넣는데, 바인딩된 값은 재시도마다 조용히 같은 값이 되기 때문이다(테스트는 테스트 키트로 시계를 고정한다, §11.11). 직접 호출(§4.12)은 모든 파라미터를 넘긴다. 실행기가 채우는 파라미터를 빠뜨리면 함수 본문에 `INJECTED` 센티널을 넘기는 대신 그 파라미터 이름을 담은 `UsageError`로 즉시 실패한다. 이 파라미터들은 기본값이 있으므로, Python 규칙상 호출자가 바인딩하는 파라미터 뒤에 오거나 키워드 전용이어야 한다. 두 검사기 모두에서 `bind`의 파라미터를 생략 가능하게 만드는 방법은 기본값뿐이다. `ParamSpec`은 파라미터를 뺄 수 없다(PEP 612).
- **`bind`와 직접 호출이 검사하는 것**(#94): `bind`는 `Bound`를 돌려준다. 유스케이스의 레지스트리 이름과 파라미터 이름별 인자(선언된 기본값 포함)를 담은 불변 데이터이고, `repr`은 인자의 이름만 보여 주고 값은 보여 주지 않는다. `bind`에 넘기는 엔티티는 ref다. 실행은 자기 트랜잭션에서 행을 로드하므로, 로드된 스냅샷이나 새 엔티티를 넘기면, 리스트·튜플·집합·`dict` 안에 넣어 넘겨도 `UsageError`다. 레지스트리 이름은 모듈과 qualified name(`shop.billing.usecases.pay`)이고, 모든 에러가 `usecase`로 갖는 문자열이다. 유스케이스의 모든 파라미터에는 이름이 있어야 하고(`*args`·`**kwargs`는 선언할 때 `UsageError`), `@usecase`는 코루틴, 제너레이터, 클래스, 클래스 안의 함수에는 쓸 수 없다. seal은 어노테이션이 없는 파라미터, 다른 타입 안에 든 주입 타입(`Now | None`, `list[Now]`), 이름이 같은 두 유스케이스, 앱에 속하지 않은 선언 클래스(엔티티, 값, 이벤트, `Id[E]`의 `E`)도 거부한다(ADR-0014).
- 실행 옵션(`idempotency_key`, `after`, `timeout`)은 `app.run`의 키워드라 `bind`의 시그니처와 섞이지 않는다.
- **유스케이스가 변경 말고 호출자에게 주는 값**은 단계의 결과에 한 번 적는다. `return insert(order).returning(order.id)`. 값은 아무 객체나 되고 `result.value`로 도착한다(타입은 `object`, 스파이크 0002 X9). 한 단계에 값이 둘이면 `ConflictingWrites`다. `chain` 안에서는 `c.run(step, ...)`이 그 단계의 값을 돌려주고, chain을 쓰는 단계는 자기 값을 따로 돌려준다. 직접 호출하면 `StepResult.value`로 받는다.
- **`result.created(Tick)`** 은 `pk(generated="identity")` 엔티티의 키를 순서 보장 없이 준다. 다른 엔티티면 `UsageError`다. 클라이언트가 만든 ID는 유스케이스가 이미 알기 때문이다. 멱등 키가 있으면 이 키들도 저장되는 결과에 들어가는데, 커밋 배치가 데이터베이스 안에서 이를 합친다. INSERT마다 자기가 만든 키를 트랜잭션과 함께 끝나는 설정에 남기고 결과를 저장하는 INSERT가 이를 읽으므로, 왕복은 여전히 둘이다. 키가 도착하기 전에 연결이 끊겼고 실행은 커밋된 것으로 밝혀지면 `created`가 `DatabaseError`를 내며, 결과 자체는 돌려준다.
- 주입값은 시도(attempt)마다 새로 넣는다. 재시도하면 `Now`도 갱신된다.
- 호출자가 멱등 키를 준 실행에서는 `Changes.returning(v)`의 값이 저장되므로 단순한 값이어야 하고(숫자, 텍스트, `UUID`, 날짜와 시각, `bytes`, 그리고 이들의 list, tuple, dict. 반복된 요청은 타입까지 같은 값을 받는다(`datetime`은 시간대 이름이 아니라 오프셋을 유지한다). 그 밖의 값은 커밋 전에 `UsageError`가 된다), 바인딩된 인자의 핑거프린트를 남기므로(§4.6) 각 인자에 정규 직렬화가 있어야 한다. 호출자 키와 함께 정규 직렬화가 없는 인자를 받으면 `app.run`이 `UsageError`를 낸다. 자동 ID 실행은 값도 핑거프린트도 저장하지 않으므로 이 조건이 없다.

### 4.6 트랜잭션 관리

**원칙: `app.run()` 한 번 = 트랜잭션 하나.** 유스케이스 안에는 트랜잭션 API가 없다.

#### 옵션

```python
@usecase(
    isolation=SERIALIZABLE,          # 기본값. 탈출구는 REPEATABLE_READ (아래 참조)
    retry=Retry(max_attempts=4, on_unique=False),
    timeout="2s",                    # 실행 전체에 대한 예산 하나: 모든 시도·왕복·백오프 (ADR-0008)
)
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes: ...
```

- 쓰지 않은 옵션은 앱의 기본값(`TxDefaults`, §4.1)을 따른다. `isolation=`은 `Isolation`의 두 멤버인 `SERIALIZABLE`이나 `REPEATABLE_READ`를 받는다. `Retry(max_attempts=4, on_unique=False, base_ms=10, cap_ms=200)`는 키워드 전용이고, `max_attempts=1`이면 한 번만 실행하며, `cap_ms`는 `base_ms` 이상이어야 한다. `timeout=`은 숫자와 단위(`ms`, `s`, `min`)이며 1ms 이상이다. 그 밖의 값은 유스케이스를 선언할 때 `UsageError`다(#94).
- **탈출구는 READ COMMITTED가 아니라 REPEATABLE READ + `version`이다.** 이는 SSI의 읽기/쓰기 의존성 실패에서의 탈출구일 뿐, 핫 로우에서 생기는 같은 행의 40001에서의 탈출구는 아니다([ADR-0005](../adr/0005-hot-rows-under-serializable.md)). READ COMMITTED에서는 로드 계획의 문장마다 스냅샷이 달라 "로드한 스냅샷은 한 시점의 모습"이라는 전제가 깨진다. REPEATABLE READ는 한 스냅샷을 보장하지만 **write skew는 막지 못한다.**

#### 실행 순서: 왕복 2회

```
attempt 1..N:
  [왕복 1] BEGIN ISOLATION LEVEL SERIALIZABLE; set_config('statement_timeout', <남은 예산>, true)
           INSERT INTO run_claim(id) VALUES ($run_id)      ← 실행 ID 선점. 조회 없이 INSERT
           로드 계획 1단계
  (Load.after가 있으면 [왕복 1+k] 로드 단계 k — 단계 수는 seal에서 확정)
  usecase 실행 (순수 함수)        ← 도메인 예외 → ROLLBACK, 그대로 전파
  [왕복 2] set_config('statement_timeout', <남은 시간>, true) → 행 변경(FK·유니크 의존성 순) → inline 프로젝션 → outbox
           → INSERT INTO run_result(...)                   ← 호출자 키일 때만 (결과 + 핑거프린트)
           → SELECT pg_current_xact_id() → COMMIT → SELECT pg_current_wal_insert_lsn()
           ← 40001/40P01 (또는 SSI의 53200) → ROLLBACK, 백오프 후 다음 attempt
```

- 쓰기·COMMIT·LSN 조회를 한 배치로 보낸다. 파이프라인에서 앞 문장이 실패하면 뒤 문장은 실행되지 않으므로 안전하다. 대가로 커밋 결과를 모르는 구간이 넓어지는데, 이는 실행 ID가 덮는다(아래).
- 취소를 막는 shield는 왕복 2 전체에 걸린다.
- **`timeout=`은 실행 하나에 대한 예산이다**([ADR-0008](../adr/0008-run-timeout-budget.md); #61). `app.run`이 시작된 때부터 모든 시도와 백오프에 걸친다. 실행기는 마감 시각을 쥐고 사실을 보고하고, 판단은 엔진이 한다. 엔진은 `COMMIT` 전 각 왕복의 맨 앞에 `set_config('statement_timeout', $1, true)`를 두고, 실행기가 남은 시간을 바인딩한다(PostgreSQL은 이를 문장마다 적용하며, 파이프라인 안에서도 마찬가지다. 그 문장들에 대해서는 이 로컬 값이 세션, 롤, 데이터베이스 기본값으로 설정된 더 작은 `statement_timeout`을 대체한다). 실행기는 마감이 지났음을 yield 지점에서 보고하는데, 끝나는 시각이 마감을 넘을 백오프를 하는 대신 보고하는 경우도 포함한다. 엔진은 이 보고나 `COMMIT` 전에 예산 때문에 난 57014를 `RunTimeout`으로 바꾸고, 이는 재시도하지 않는다. 예산은 `COMMIT` 전의 문장들을 덮는다. `COMMIT` 자체는 PostgreSQL이 타임아웃시키지 않고 커밋 배치는 shield되므로, 실행은 `COMMIT`에 걸린 시간만큼 예산을 넘을 수 있다. 배치가 커밋됐는지는 SQLSTATE가 아니라 어느 문장이 실패했는지로 판정한다. `COMMIT` 이전이나 `COMMIT`에서 난 오류는 롤백이다. `COMMIT`이 응답을 돌려준 뒤라면, 그 뒤의 LSN 조회가 무엇을 보고하든 실행은 커밋된 것이다. 응답이 전혀 없으면 알 수 없음이고, 이는 먼저 같은 실행 ID의 claim(`ResolveClaim`. 시도로 세지 않고 마감의 제한도 받지 않는다)으로 판정한다. 23505가 나면 커밋된 것이다(재생 경로). claim이 성공하면 커밋되지 않은 것이고, 엔진은 롤백한 뒤 `BEGIN`과 claim부터 정상 시도를 시작한다. 마감이나 재시도 한도가 실행을 끝내는 것은 그 다음이다.
- "첫 문장"(실행 ID claim, 이 문서 전체에서)은 `BEGIN`과 예산의 `set_config` 다음에 테이블에 대해 실행하는 첫 문장을 뜻한다.

#### 실행 ID: 멱등성과 커밋 결과 판정을 하나로

모든 `app.run`은 실행 ID를 가진다(호출자의 `idempotency_key`, 없으면 자동 uuid7). 첫 문장에서 `run_claim`에 INSERT하고, 호출자 키인 경우 결과를 `run_result`에 INSERT한다.

| 상황 | 처리 |
|---|---|
| 같은 키와 같은 인자로 다시 호출 (재요청, 더블 클릭) | `run_claim` INSERT가 23505 → 롤백 → 별도 READ COMMITTED 트랜잭션에서 `run_result`를 읽어 핑거프린트를 비교하고 저장된 결과 반환 |
| 같은 키와 **다른 인자**로 다시 호출 (클라이언트가 실수로 키를 재사용) | 같은 경로지만 핑거프린트가 다름 → `IdempotencyKeyReuse`, 재시도 없음 |
| 같은 키가 지금 실행 중 | `run_claim` INSERT가 유니크 키에서 대기 → 상대가 결정되면 위 두 경우 중 하나 |
| COMMIT 도중 연결 끊김, 페일오버 | **같은 실행 ID로 다시 실행**. 이미 커밋됐으면 23505(호출자 키면 저장된 결과, 자동 ID면 실행기가 메모리의 결과를 반환), 롤백·유실됐으면 그냥 실행됨 |

- **INSERT를 먼저, 조회 없이** 하는 이유가 둘 있다. ① 호출자 키의 중복 확인은 업무 로직보다 앞에 있어야 한다. 더블 클릭의 두 번째 요청이 유스케이스를 먼저 실행하면, 이미 PAID인 주문을 보고 `AlreadyPaid`를 내버린다. ② "조회해서 없으면 INSERT"는 SERIALIZABLE에서 거짓 충돌을 만든다(아래 내부 테이블 규칙).
- 결과는 `run_claim`을 UPDATE하지 않고 **별도 추가 전용 테이블 `run_result`에 INSERT**한다. UPDATE는 행을 찾느라 인덱스를 읽어 같은 거짓 충돌을 다시 만든다.
- **핑거프린트**(#58): 호출자 키인 경우 `run_result`는 호출의 핑거프린트도 저장한다. 유스케이스의 레지스트리 이름과 바인딩된 인자의 정규 직렬화다(ref는 엔티티 타입과 키, `expected_version` 포함. Finder ref는 로드 전에는 키가 없으므로 찾는 컬럼과 그 값. 일반 값, enum, `@value` 객체, dataclass, 그리고 이들의 컬렉션). 실행기가 채우는 파라미터는 바인딩되지 않으므로 포함되지 않고, 유스케이스의 코드 버전도 포함되지 않는다. 핑거프린트는 결과와 함께 기록되고, 23505 재생 경로에서만 비교한다. 이 경로는 이미 SERIALIZABLE 트랜잭션 밖에서 `run_result`를 읽으므로 내부 테이블 규칙을 지키고, `run_claim`은 바뀌지 않는다. 다른 인자로 재사용된 키는 저장된 결과가 아니라 오류다. 다른 요청의 결과를 돌려주면 클라이언트는 자기 요청이 실행됐다고 믿게 된다(Stripe, AWS `IdempotentParameterMismatch`, IETF 멱등 키 초안도 같다). 이를 끄는 옵션은 없다.
- 재생으로 얻은 토큰의 LSN은 새로 조회한다. 저장된 값은 커밋 전에 잡힌 것이라 낮다.
- `then`과 `@process` 디스패처는 **작업 ID를 실행 ID로** 쓴다. 그래서 작업 완료 기록과 펜싱도 `run_claim` 하나로 끝난다(§4.10).
- 반복된 호출은 `already_done=True`인 `RunResult`를 받는다. 이번 실행은 아무것도 바꾸지 않았다는 뜻이다. `run_id`는 호출자의 키이고 `xid`는 첫 실행의 것이다. 첫 호출이라도 `COMMIT`의 응답을 잃었다면 같은 결과를 받는다. 자기 커밋인지, 자기 claim을 기다리던 두 번째 호출의 커밋인지 구분할 수 없기 때문이다. 키는 출력 가능한 문자 1-255자의 텍스트이며, 그 밖의 값은 실행 전에 `UsageError`가 된다(#22).
- 타입이 같은 인자가 서로 같으면 표기가 달라도 핑거프린트가 하나다. `Decimal("1.0")`과 `Decimal("1.00")`, 시간대만 다른 같은 시각, 순서가 다른 집합이 그렇다. 타입이 다른 숫자는 Python이 같다고 하더라도(`1`, `1.0`, `True`) 다르다. 항목이 같은 리스트와 튜플은 하나로 보고, set과 frozenset도 그렇다. 핑거프린트는 앞에 버전 바이트를 붙인 해시다. 그래서 뒤의 릴리스가 인코딩을 바꿔도 반복된 요청을 다른 요청으로 여기지 않을 수 있다.
- 앞선 실행의 결과를 읽지 못하면 `ResolveClaim`처럼 다시 시도하고, 끝내 실패하면 그 실행이 커밋됐음을 알리는 `DatabaseError`로 끝난다. 테이블이나 권한이 없는 경우는 바로 알린다. claim과 읽기 사이에 그 실행이 정리됐다면 키가 비었으므로 다음 시도가 실행된다.
- 두 테이블은 보존 기간(재실행이 일어날 수 있는 최대 기간보다 길게)이 지나면 정리한다. `platina expire-runs --days 30` 또는 `platina.migrate.expire_runs(dsn, older_than=...)`을 사용자가 주기적으로 실행한다(#22). 최소 하루는 남기고, 10,000개씩 나눠 지우며, 실행을 막지 않는다. 만료된 키는 다시 실행된다. 작업 ID는 건드리지 않는다. 작업은 그 실행보다 훨씬 오래됐을 수 있으므로 작업과 함께 지운다(`platina expire-jobs`, §4.10).

> **내부 추가 전용 테이블 규칙**: `run_claim`, `run_result`, outbox 로그, 작업 테이블은 **SERIALIZABLE 트랜잭션 안에서 읽지 않는다.** (내부 스키마의 버전 테이블은 스키마를 적용하는 명령만 건드리고, 실행은 건드리지 않는다. ADR-0009.) SERIALIZABLE은 B-tree 리프 페이지 단위로 읽기 잠금을 걸고, uuid7처럼 커지는 키는 모든 INSERT가 맨 오른쪽 페이지에 몰린다. 그 페이지를 읽는 트랜잭션들끼리 서로의 읽기를 무효로 만드는 순환이 생겨, 서로 무관한 커맨드들이 직렬화 실패로 재시도된다. SERIALIZABLE 트랜잭션 안에서 이 테이블들에 하는 일은 INSERT뿐이고, 읽기는 별도 READ COMMITTED 트랜잭션에서 한다. (소비자 체크포인트와 작업 리스는 갱신하지만, SERIALIZABLE이 아닌 별도 트랜잭션에서만 한다, §8.4.)

#### 합성: 단계는 `chain`으로만 (JPA `REQUIRED`에 해당)

```python
# shop/billing/usecases.py
@step
def apply_coupon(order: Order, coupon: Coupon) -> Changes:
    return order.set(Order.total.to(coupon.apply(order.total))) + coupon.set(Coupon.used.to(True))

@usecase
def checkout(order: PayableOrder, coupon: Annotated[Coupon, Load()],
             wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    with chain(order, wallet) as (c, order, wallet):    # 같은 이름으로 다시 묶인다
        c.run(apply_coupon, order, coupon)
        c.run(pay, order, wallet, now)                  # order: 쿠폰이 반영된 최신 상태
    return c.changes
```

- **위치 인자 + 같은 이름 재바인딩.** `chain(*snapshots)`은 TypeVarTuple로 타입이 붙어, 돌려받는 `order`, `wallet`이 각각 `Order`, `Wallet`으로 보인다. 원래 이름을 덮어쓰므로 "원본을 실수로 읽는" 경우가 구조적으로 대부분 사라진다.
- 돌려받는 값은 **항상 chain의 최신 상태를 가리키는 뷰**다. 평범한 스냅샷이면 `c.run` 다음 줄에서도 예전 값이라 재바인딩이 의미가 없다. `c.run`에 넘길 때는 그 시점의 불변 스냅샷으로 바뀌어 전달된다.
- **이동 표시**는 별칭 방어용으로 남는다. `o = order`처럼 chain 전에 만든 별칭으로 필드를 읽으면 `MovedSnapshotAccess`다. 변경 전 값이 필요하면 `c.original(order)`를 쓴다. 표시가 없는 원본 행의 사본을 준다. 단계가 받아서 쓴 스냅샷에도, 그리고 단계가 바꾼 행에 대해 chain이 가진 다른 객체(chain 전에 주문에서, 또는 두 단계 사이에 뷰에서 읽어 둔 자식 등. 그 객체를 준 관계를 더는 읽을 수 없게 된 뒤에도 그렇다)에도 표시가 남는다. `c.run`은 매번 새 스냅샷을 넘긴다(#13). 어떤 단계도 바꾸지 않은 관련 행은 예전 이름으로 계속 읽을 수 있다. 삭제된 루트와 함께 사라진 자식은 예전 이름으로 읽을 수 없지만, 루트의 뷰에는 계속 보인다. 표시는 chain이 아니라 단계에 속한다. 한 단계 안에서 한 chain이 바꾼 것은 다음 chain에서도 거부되며, 그 뷰나 `c.original`로 읽어도 마찬가지다. 같은 단계에서 다른 chain의 블록 안에 연 chain도 그런 chain이므로, 중첩된 작업은 별도의 `@step`에서 실행한다.
- **뷰가 보여 주는 것**(#13): 지금까지의 모든 단계가 반영된 컬럼 값, 그리고 단계가 추가·수정·제거한 owned 자식이다. 자식은 로드한 순서를 유지하고 추가한 것은 맨 뒤에 온다(`order_by`를 다시 적용하지 않는다). `version`은 로드한 값 그대로다. 커밋할 때 한 번 올라가기 때문이다. 단계가 어떤 행을 가졌는지를 chain이 계산할 수 없는 방식으로 바꿨을 수 있는 로드된 관계 - owned가 아닌 관계의 행이 삽입되거나 다른 행을 가리키게 됐거나, 그 행 자신의 외래 키가 바뀌었거나, 가리키던 한 행이 삭제된 경우 - 를 읽으면 낡은 값이 아니라 `UsageError`다. 삭제된 행은, 자신을 소유한 루트와 함께 지워진 행도, 로드된 컬렉션에서 빠질 뿐이다. 다른 유스케이스에서 다시 로드하거나, 그 행을 쓴 단계에서 읽는다.
- **쓰기가 일어나는 곳**(#13)은 단계다. 블록 안에서 뷰에 `.set`, `.delete()`, `insert`를 하면 `c.changes`에 들어가지 않을 쓰기이므로 `UsageError`다. 단계나 유스케이스 밖의 `chain(...)`, 같은 행을 두 번 넘기는 것, 새 엔티티를 `chain`에 넘기는 것, step이 아닌 함수를 `c.run`에 넘기는 것도 `UsageError`다.
- **블록을 벗어난 뒤**: 뷰는 최종 상태로 고정되어 **읽기는 허용**(`Changes.returning(order.total)` 등), **`.set`과 `.delete()`는 에러**다. 블록 밖의 쓰기는 `c.changes`에 들어가지 않고 조용히 사라지기 때문이다.
- `c.changes`는 원래 스냅샷 대비 최종 차이로 합쳐진다. 행마다 한 번만 쓰고, 컬럼에 대한 뒤의 대입은 앞의 것을 대신하며, 증가는 더해진다(대입 뒤의 증가는 합의 대입이다). 이벤트는 발생 순서대로 모두 남는다. 한 단계의 변경은 전부 받아들이거나, 그중 하나라도 이어질 수 없으면 하나도 받아들이지 않는다(#13).
- **chain 안의 삽입과 삭제**([ADR-0010](../adr/0010-writes-beyond-set.md)): 앞 단계의 `.set`과 뒤 단계에서 같은 행의 `.delete()`는 삭제를 남기고, 앞 단계가 그 루트의 owned 자식에 한 연산은 버려진다(연쇄 삭제가 이를 덮는다). 앞 단계가 삭제한 행에 쓰면 `UsageError`이고, 그 뷰를 읽는 것은 여전히 허용된다. 새 엔티티는 chain 뷰가 아니다. 새 엔티티에 대한 `.set`과 `.delete()`는 어느 단계에서든 `UsageError`이므로, 새 엔티티를 만드는 단계가 그 owned 자식 전부와 함께 삽입한다.
- **단계끼리 `+`는 타입 에러다.** 단계 호출 결과(`StepResult`)에는 `+`가 없다. 데코레이터 없는 헬퍼끼리의 `+`는 린트(`PRL001`)로 잡는다.

#### 커밋 후 별도 트랜잭션 (JPA `REQUIRES_NEW`, `AFTER_COMMIT`에 해당)

```python
@usecase
def pay(order: PayableOrder, wallet: ChargeableWallet, now: Now = INJECTED) -> Changes:
    return (
        order.set(Order.status.to(OrderStatus.PAID))
        + then(issue_receipt.bind(order=Order.ref(order.id)))   # 커밋 성공 후 별도 트랜잭션
    )
```

`then`은 유스케이스를 그 실행의 커밋 배치에서 작업으로 저장하고([ADR-0021](../adr/0021-jobs-of-then-and-process.md), #32), 커밋 뒤에 작업 파이프라인(§4.10)이 새 트랜잭션으로 실행한다. 바깥 트랜잭션이 롤백되면 아무것도 저장되지 않는다. 인자는 저장한 그대로 돌아온다. 엔티티는 `Order.ref(...)`로, 그 밖에 일반 값, enum, `@value` 객체, dataclass, 이들의 컬렉션을 쓸 수 있다. 테스트에서는 단계 호출 결과의 `result.then`에 묶인 유스케이스가 들어 있고, 같은 유스케이스를 같은 인자로 실행할 두 바인딩은 서로 같다.

#### 요청 사이 낙관적 락

```python
@api.put("/orders/{order_id}")
async def edit_order(order_id: UUID, body: EditOrder, if_match: int = Header()):
    await app.run(edit.bind(order=Order.ref(order_id, expected_version=if_match), patch=body))
```

두 요청을 잇는 트랜잭션이 없으므로 DB가 감지할 수 없는 lost update를 `version`으로 막는다. owned 자식(`owns_many`)의 변경도 루트 버전을 올리므로, 항목만 바뀐 경우도 걸린다.

#### 조회 트랜잭션

```python
rows = await app.query(orders.summaries(user_id=uid))                # 서술을 만들고

async with app.read(consistency="snapshot") as r:                    # REPEATABLE READ READ ONLY
    summary = await r.query(orders.summaries(user_id=uid))
    stats   = await r.query(sql.order_stats(since=midnight))
```

```python
rows = await app.query(orders.summaries(user_id=uid), after=token)   # 실행 옵션은 따로
```

- 단일 조회는 READ COMMITTED(레플리카 가능), 여러 조회를 한 시점으로 묶을 때는 `app.read(consistency="snapshot")`.
- `app.read(consistency="serializable")`는 `SERIALIZABLE READ ONLY DEFERRABLE`로 실행한다.
- **모든 쿼리는 `READ ONLY`이고 한 번만 실행된다**(#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md)). 재시도가 없으므로 실패는 호출한 쪽이 다룬다. `query`의 `timeout=`은 `run`과 같은 예산이며 다 쓰면 `RunTimeout`이다. `read`의 `timeout=`은 블록이 시작될 때부터 블록 전체에 적용되는 하나의 예산이고, `"serializable"` 읽기가 기다리는 시간도 제한한다. 주지 않으면 `TxDefaults`의 값을 쓴다. 동기 형태는 `app.query_sync(...)`와 `with app.read_sync(...) as r:`이다.
- `app.read`의 시점은 첫 쿼리의 시점이다. PostgreSQL이 거부한 쿼리가 나오면 블록은 끝난 것이며, 그 안에서 또 쿼리하면 `UsageError`다.

#### 예외 처리

| 상황 | 동작 |
|---|---|
| 도메인 예외 (usecase가 raise. `DomainError`는 써도 되고 안 써도 되는 기반 클래스, #32) | 롤백, 그대로 전파, 재시도 없음 (작업 러너에서의 처리는 §4.10) |
| 40001 직렬화 실패 / 40P01 데드락 | 롤백 후 처음부터 재시도. 한도 초과 시 `RetryExhausted` |
| SSI가 낸 53200: SERIALIZABLE의 읽기를 기록하는 서버의 테이블이 가득 참 | 위와 같다. 한도를 넘으면 `RetryExhausted`가 오래 열려 있는 트랜잭션을 찾아보라고 알려 준다([ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md)). 그 밖의 53200은 롤백 후 `DatabaseError` |
| 실행의 `timeout=` 예산 소진: 마감이 지남, 백오프가 마감을 넘음, `COMMIT` 전 문장이 57014 | 롤백, `RunTimeout`, 재시도 없음 (ADR-0008) |
| 23505 (실행 ID 테이블) | 멱등 경로: 저장된 결과 반환 |
| 23505 (그 외) | `retry.on_unique=True`일 때만 재시도, 아니면 `UniqueViolation` |
| 루트 ref나 필수 의존 로드의 행이 없음 | `NotFound` |
| `expected_version` 불일치 | `VersionMismatch`, 재시도 없음 (사용자에게 충돌을 알려야 함) |
| 호출자 키를 다른 인자로 재사용 (재생 경로에서 핑거프린트 불일치) | `IdempotencyKeyReuse`, 재시도 없음 (#58) |
| 이벤트 로그의 소비자가 적용할 수 없는 이벤트를 만남 | 남은 소비자가 없으면 `app.work()`가, 그리고 `app.catch_up()`이 `ConsumerStopped`를 낸다. 다시 시작하면 같은 이벤트부터 이어 간다 (#31) |
| 호출자 키와 함께 정규 직렬화가 없는 인자 | 아무것도 실행하기 전에 `app.run`이 `UsageError` (#58) |
| COMMIT 중 연결 끊김 | 같은 실행 ID를 다시 선점해 보고 커밋 여부를 안다 (위 참조). 8번 시도해도 답이 없으면 실행 ID를 담은 `OutcomeUnknown` (#17) |
| 커밋 배치 전에 연결 끊김 | `DatabaseError`, 재시도 없음. 아무것도 쓰이지 않았다 |
| 저장할 수 없는 값을 담은 이벤트 필드 | 롤백, 필드를 알려 주는 `UsageError` |
| 행이 없는 루트의 순서 있는 이벤트 | 롤백, `NotFound` |
| 실행기가 채우는 파라미터, 로드된 스냅샷, 새 엔티티를 `bind`에 넘김; 실행기가 채우는 파라미터를 빠뜨린 직접 호출; `@usecase`에 맞지 않는 옵션 값(#94) | `UsageError` |
| ref의 필드 읽기 / ref에 `.set`이나 `.delete()` / ref에 `==`나 `hash()` (ref의 `insert`, `add`, `update`, `remove`) | `UnloadedReference` |
| 이동된 원본(별칭)으로 필드 읽기 (`==`, `hash()` 포함) | `MovedSnapshotAccess` |
| 커밋 전 `identity` 키 새 엔티티의 `hash()` | `UsageError` (ADR-0003) |
| chain 블록이 끝난 뒤 뷰에 `.set`, `.delete()`, `insert`, 또는 `c.run` | `ChainClosed` |
| 블록 안이지만 단계 밖에서 뷰에 같은 것을 함; 앞 단계가 관계의 행을 바꾼 뒤 뷰의 로드된 그 관계를 읽음(#13) | `UsageError` |
| 한 단계 안에서 같은 필드를 두 번 씀; 한 단계 안에서 한 스냅샷의 `.delete()`와 `.set`(또는 `.delete()` 두 번); 한 새 엔티티를 두 번 삽입(`add`도 센다: 한 자식을 두 번, 또는 두 루트에 추가) | `ConflictingWrites` |
| 새 엔티티에 `.set`; 끝내 삽입하지 않은 새 엔티티(단계가 반환할 때); `Entity.where(*preds)`에서 언팩한 술어 리스트가 빔; [ADR-0010](../adr/0010-writes-beyond-set.md)에 따라: 새 엔티티에 `.delete()`, 로드한 스냅샷의 `insert`, 로드한 스냅샷의 `add`, 다른 루트의 자식에 대한 `update` / `remove`, owned 자식을 직접 씀(`item.set`, `item.delete()`, `insert(Item(...))`), 새 엔티티에서 아직 값이 없는 컬럼 읽기(`identity` 키, 서버 기본값, `version`, 호출자가 생성한 owned 자식의 부모 키. #76), chain의 앞 단계가 삭제한 행에 씀; 어떤 유스케이스나 step 밖에서, 활성 ID 소스 없이 엔티티를 만듦(ADR-0002 Decision 4); 엔티티의 `copy`, `deepcopy`, `pickle`(#9) | 호출 시점에 `UsageError`, 재시도 없음 |
| 단계가 반환할 때, 쓴 행의 `@invariant`가 `False`를 반환([ADR-0016](../adr/0016-when-an-invariant-runs.md)) | `InvariantViolation`, 재시도하지 않음. 메서드가 직접 낸 예외는 그대로 전파 |
| 23503 / 23001 외래 키 위반 (삭제된 행을 여전히 참조하는 행, 또는 손으로 넘긴 키가 가리키는 행이 없음) | `ForeignKeyViolation`(`DatabaseError`), 재시도 없음 ([ADR-0010](../adr/0010-writes-beyond-set.md)) |
| 같은 유스케이스 안의 집합 변경·행 변경 겹침 (플래너가 해소하는 삭제의 연쇄는 제외, [ADR-0010](../adr/0010-writes-beyond-set.md)) | `IntraUsecaseConflict` |
| 취소 (클라이언트 끊김, 바깥 cancel scope) | 로드·계산 중이면 롤백하고, 실행 중인 문장은 서버에서도 끝낸다. 커밋 배치는 shield돼서 끝까지 진행 |

#### Spring/JPA 대응표

| Spring / JPA | Platina |
|---|---|
| `@Transactional` (REQUIRED) | `app.run(uc.bind(...))` 1회. 내부 합성은 `chain` |
| `propagation = REQUIRES_NEW` | `then(uc.bind(...))` |
| `@TransactionalEventListener(AFTER_COMMIT)` | async 프로젝션 / `@process` |
| `propagation = NESTED` (savepoint) | 미지원 |
| `readOnly = true` | `app.query` / `app.read` |
| `isolation`, `timeout` | `@usecase(isolation=..., timeout=...)` |
| `rollbackFor` | 도메인 예외는 항상 롤백 |
| `@Retryable` | 내장 (40001/40P01, SSI의 53200) |
| `@Version` + detached 엔티티 병합 | `Order.ref(id, expected_version=v)` |
| `LockModeType.OPTIMISTIC_FORCE_INCREMENT` | `owns_many(...)` |
| `EntityManager.persist()` | `insert(entity)` (owned 자식은 `insert(root, Root.children.add(...))`로) |
| `EntityManager.remove()`와 `cascade = REMOVE` | `order.delete()`: owned 관계는 루트와 함께 삭제되고, 그 밖의 것은 건드리지 않는다([ADR-0010](../adr/0010-writes-beyond-set.md)) |
| `@Lock(PESSIMISTIC_WRITE)` | `Profile(..., lock="for_update")`: 아직 없으며 남길지는 #64에서 정한다. SERIALIZABLE에서 대기하던 쪽은 락을 쥔 쪽이 그 행을 갱신하고 커밋하면 여전히 40001로 실패하고 재시도된다 - 탈출구가 아니다(ADR-0005) |
| `EntityManager.getReference()` | `Order.ref(id)`, `orders.by_number(n)` |
| 영속성 컨텍스트 flush | 없음. 커밋 배치에서 ChangeSet이 한 번에 적용 |

### 4.7 부분 로드와 의존 로드

제너레이터는 없다. 추가로 필요한 데이터도 **선언**한다. 로드 단계 수는 seal 시점에 확정된다. 형태는 규칙 하나가 정한다([ADR-0011](../adr/0011-row-set-loads.md)): 선언된 행의 컬럼과 **선언을 작성할 때 알 수 있는** 상수에 대한 SQL로 표현할 수 있는 것은 자신이 이어 가는 행의 단계에 접히며 자기 단계를 갖지 않는다(중첩 경로, 부분 로드, `Load.when`). **실행마다만 알 수 있는** 값(로드되지 않는 유스케이스 파라미터, `Now`)이 필요한 것, 로드한 값에 대한 Python 로직, `Load.when`이 허용하지 않는 경우는 `Load.after` 함수이며, 이는 입력 다음에 로드 단계 하나를 실행한다(빨라도 2단계이고, 깊이가 같은 함수들은 단계를 공유한다). 호출자가 이미 가진 키로 고르며 없으면 에러인 행 하나는 어느 쪽도 아니다: `bind`에 넘기는 ref 파라미터이며(`wallet=wallets.by_user(user_id)`), 1단계에서 로드된다(ref에는 `missing="none"`이 없다. 키로 고르는 선택적 행은 ref 하나의 `Load.after`로 남는다).

```python
# 부분 로드: 컬렉션 전체를 읽지 않음. 술어가 상수다(1단계에 접힘)
type OrderWithCount = Annotated[Order, orders.with_item_count]

@usecase
def add_item(order: OrderWithCount, sku: str, price: Money) -> Changes:
    if len(order.items) >= 100:
        raise TooManyItems(order.id)
    # Item은 order_id를 받지 않는다: 부모가 add할 때 parent_fk 키를 채운다(§4.2, #49)
    return order.set(Order.items.add(Item(sku=sku, price=price, position=len(order.items))))
```

```python
# 중첩 경로: 자신이 이어 가는 관계 위에 쓴다(평평한 Profile(Order.items, Item.allocations)는 SealError)
releasable = Profile(Order.items.load(Item.allocations.load(Allocation.stock)))
```

```python
# 식 형태: 조건과 매칭이 컬럼 식이면 서브쿼리로 접혀 추가 왕복이 없다
point_wallet_when = Load.when(Order.paid_with == PaymentMethod.POINT,
                              match=Wallet.user_id == Order.user_id, missing="none")
type PointWallet = Annotated[Wallet | None, point_wallet_when]
    # match는 값 타입이 같은 두 컬럼을 비교한다: Wallet | Order에 대한 술어(§8.2 "필드 타입 표면", #51)

# 함수 형태(Load.after): 함수는 ref 하나, ref 목록, 행 집합 중 하나를 돌려주며, 로드 단계를 하나 더한다.
# 인자 이름이 유스케이스 파라미터에 바인딩됨(seal)
def dst_wallet(dst: Order) -> Wallet | None:    # ref 하나: refund_merge는 Order 파라미터가 둘이라 Load.when으로는 어느 쪽인지 말할 수 없다(§4.13)
    return wallets.by_user(dst.user_id) if dst.paid_with is PaymentMethod.POINT else None

def variants_of(order: Order) -> list[Variant]:                  # ref 목록: 한 문장으로 로드
    return [variants.by_sku(i.sku) for i in order.items]

def other_holds(seat: Seat, user_id: Id[User], now: Now) -> RowSet[SeatHold]:   # 행 집합: 조건에 맞는 행들
    return SeatHold.where(SeatHold.seat_id == seat.id, SeatHold.user_id != user_id,
                          SeatHold.expires_at > now)

dst_wallet_load = Load.after(dst_wallet, missing="none")
variants_with_stock = Load.after(variants_of).load(Variant.stocks.load(Stock.warehouse))  # 로드 인자는 결과 위에
holds_load = Load.after(other_holds)

type DstWallet = Annotated[Wallet | None, dst_wallet_load]
type VariantsWithStock = Annotated[Sequence[Variant], variants_with_stock]
type OtherHolds = Annotated[Sequence[SeatHold], holds_load]

@usecase
def refund(order: Annotated[Order, Load(Order.items)], wallet: PointWallet = INJECTED) -> Changes:
    changes = order.set(Order.status.to(OrderStatus.REFUNDED))
    if wallet is not None:
        changes += wallet.set(Wallet.balance.path(Money.amount).add(order.total.amount))
    return changes

@usecase
def refund_merge(src: Order, dst: Order, wallet: DstWallet = INJECTED) -> Changes:
    changes = src.delete() + dst.set(Order.status.to(OrderStatus.REFUNDED))
    if wallet is not None:
        changes += wallet.set(Wallet.balance.path(Money.amount).add(dst.total.amount))
    return changes

@usecase
def reorder(order: Annotated[Order, Load(Order.items)], variants: VariantsWithStock = INJECTED) -> Changes:
    if any(not variant.stocks for variant in variants):
        raise OutOfStock(order.id)
    return order.set(Order.status.to(OrderStatus.PENDING))

@usecase
def hold_seat(seat: Seat, user_id: Id[User], others: OtherHolds = INJECTED, now: Now = INJECTED) -> Changes:
    if others:
        raise SeatTaken(seat.id)
    return insert(SeatHold(seat_id=seat.id, user_id=user_id, expires_at=now + timedelta(minutes=5)))

# 재귀 로드
type RoleTree = Annotated[Sequence[Role], Load.recursive(start=User.roles, via=Role.parent, max_depth=10)]

@usecase
def make_top(user: User, roles: RoleTree = INJECTED) -> Changes:     # user's roles and every role above them
    if not roles:
        raise NoRole(user.id)
    return roles[0].set(Role.parent_id.to(None))
```

- **로드 선언은 이름 붙은 값으로 쓰고** `Annotated[...]`에서는 그 이름을 쓴다: 메타데이터 안에서는 pyright만 선언을 타입 검사하고 mypy는 아무것도 검사하지 않는다(스파이크 0002 X1). seal은 어느 쪽이든 선언을 검증한다.
- **중첩 경로**는 자신이 쓰인 관계를 이어 간다, `Order.items.load(Item.allocations.load(Allocation.stock))`. 다른 엔티티의 경로, 건너뛴 단계, 컬럼은 수신자가 소유자를 고정하는 곳(`relation.load(...)`, `Load.after(...).load(...)`)이면 어디서든 타입 에러다. `Profile(...)` / `Load(...)` 최상위의 평평한 형태는 `SealError`다(거기서는 seal만 파라미터의 엔티티를 안다). `.count()` / `.exists()`는 로드 경로가 아니므로 `Profile` / `Load`의 최상위에만 오고 중첩되지 않는다(#14는 이 제한을 유지한다). 한 행에서 관계는 한 번씩만 쓰고 표기는 하나다: `where`는 `load` 앞에 오고, `load` 하나에 모든 경로를 쓴다(`.load(a).load(b)`, `.load()`, `.where(...).where(...)`는 타입 에러다).
- **부분 로드가 남기는 것**(#14): `.count()` 다음에는 `len(order.items)`가 행의 수다. `.exists()` 다음에는 `if order.items:`가 행이 있는지를 알려 준다(`len`은 에러다). `.where(...)` 다음에는 조건에 맞는 행들이다. 수만 센 관계의 행을 읽으면 `RelationNotLoaded`다. `chain` 안에서 수는 루트가 추가하고 제거한 자식을 따라간다. 데이터베이스만 답할 수 있는 것(추가나 수정 뒤에 어느 행이 조건에 맞는지, 제거 뒤에 남은 행이 있는지)은 스텝이 바꿨을 수 있는 다른 관계와 마찬가지로 `UsageError`다.
- **부분 `.where(...)`**는 상수 술어를 받는다. 로드 선언에 쓴 술어(깊이와 무관한 부분 `.where`, `Load.when`의 조건과 `match`) 안의 날짜나 날짜-시각 상수는 `SealError`다 - `date` / `datetime` 값, 또는 `date` / `timestamp` / `timestamptz` 컬럼과 비교한 `None`이 아닌 모든 값. 모듈 수준에 쓰면 `datetime.now()`는 import 때 한 번 평가되고, 모든 실행과 재시도가 그 값을 다시 쓴다. 시계에 달린 시각은 `now: Now`에 대한 행 집합이고, 고정된 날짜도 행 집합이다(로드 단계 하나 더). seal은 그 밖의 상수가 어디서 왔는지도, `Load.after` 함수 안도 볼 수 없다(ADR-0011).
- **식 형태**는 같은 엔티티 타입의 파라미터가 하나일 때만 허용한다. 둘 이상이면 seal 에러를 내고 `Load.after`를 안내한다. `match`는 `==` 하나이며, 로드할 엔티티의 컬럼(기본 키이거나 `unique=True`여야 한다)과 그 파라미터의 컬럼을 비교한다. 조건은 그 파라미터의 컬럼만 읽는다. 조건이 거짓일 수 있으므로 로드되는 파라미터는 `None`을 허용해야 한다(#14). 조건이 읽는 파라미터가 `None`을 허용해도 된다. 호출하는 쪽이 `None`을 바인딩하면 읽을 행이 없으므로 `Load.when`은 `None`을, `Load.recursive`는 빈 목록을 준다.
- **함수 형태**는 인자 이름이 유스케이스 파라미터에 바인딩되고(seal 검사), 타입을 단 함수여야 한다: seal은 엔티티 하나를 가리키는 반환 어노테이션을 읽는다(ADR-0011). 람다는 반환 어노테이션을 가질 수 없다. `now: Now` 파라미터도 다른 인자처럼 이름으로 바인딩되므로, 유스케이스도 `now: Now = INJECTED`를 선언하며(본문이 읽지 않더라도), 둘 다 그 시도의 시계 값 하나를 본다. 함수는 순수해야 하며 다음을 돌려준다:
  - **ref 하나나 `None`**;
  - **ref 목록**(어떤 `Sequence`든). 한 문장으로, 함수가 준 순서대로 로드된다;
  - **행 집합**, `Entity.where(...)`(§4.3) - 조건에 맞는 행들이며, 기본 키 순으로 정렬된다(모든 시도에서 같은 순서다. 단위 테스트는 자기 순서로 행을 넘긴다). 비어 있을 수 있고, 필수 `limit`은 없다. 비교는 SQL을 따른다. null을 허용하는 컬럼의 `!=`는 `NULL`인 행을 빼지만, 파이썬에서 같은 비교는 그 행을 남긴다. 그런 행이 필요하면 `.is_null()`로 두 번째 로드를 둔다.

  함수는 시도마다 그 시도의 스냅샷으로 다시 실행된다. 함수가 예외를 내면 시도는 본문이 예외를 냈을 때처럼 끝난다(재시도 없음). 로드 인자는 관계에서처럼 결과 위에 쓴다, `Load.after(fn).load(...)`. 로드 인자는 단계를 더하지 않는다(`Load.when`은 로드 인자를 받지 않는다). 함수는 엔티티 타입 하나를 돌려주고 모든 로드 인자는 그 타입에서 시작한다(seal: 결과에 선언한 타입이나 합집합 반환은 타입이 잡지 못하게 그것을 넓힐 수 있다, 스파이크 0007 라운드 6). 파라미터의 선언 타입은 함수의 결과와 맞아야 한다(목록이나 행 집합이면 함수가 어떤 하위 타입을 돌려주든 정확히 `Sequence[E]`. 타입으로는 둘을 연결할 수 없어 seal에서 검사한다). 행인 인자는 바인딩되는 파라미터와 엔티티가 같아야 하고, 그 파라미터가 `None`일 수 있으면 `None`도 받아야 한다. 목록은 함수의 순서대로 ref마다 행 하나를 가지며, 두 번 나온 ref도 그렇다(#14).
- **`None`과 `NotFound`를 구분한다.** 조건이 거짓이거나 함수가 `None`을 돌려주면 `None`, 조건은 참인데 행이 없으면 `NotFound`(목록의 ref에 해당하는 행이 없을 때도 마찬가지다). 없어도 되면 `missing="none"`을 쓴다 - `Load.when`과 `Load.after`의 ref 하나 형태에서만(다른 형태에서는 타입 에러), 그리고 `None`을 허용하는 파라미터에서만(seal).
- 다른 형태가 같은 행을 로드할 수 있다: 상수 부분 로드와 같은 술어의 행 집합, `Load.when`과 ref 하나의 `Load.after`, 외래 키의 ref를 돌려주는 `Load.after`와 그 다대일 관계를 거치는 중첩 경로, 로드되지 않는 파라미터만 쓰고 `missing="none"`이 없는 ref 하나의 `Load.after`와 호출자가 바인딩하는 ref 파라미터, 그리고 전체를 로드한 관계를 Python으로 거르는 것과 부분 로드. 이 중 무엇을 쓸지는 위의 규칙이 정한다. seal은 정할 수 없는데, 함수 본문이 seal에게 불투명하기 때문이다 - 여기서 "방법은 하나만"은 문서화된 규칙으로 지키고, 날짜 검사가 가장 일어나기 쉬운 실수를 감지한다(ADR-0011).
- **로드할 수 있는 타입**(#14): 파라미터는 행 하나(`Order`, `Order | None`)이거나, 의존 로드가 채우는 `Sequence[Order]`다. 행을 담는 다른 타입(`list[Order]`, `Order | User`), 호출자가 바인딩하는 `Sequence[Order]`, 두 번째 로드 선언, 타입 안쪽에 쓴 로드 선언(`tuple[Annotated[Order, Load(...)], int]`)은 `SealError`다. 호출자는 키를 넘기고 `Load.after`가 행을 로드한다. `Load.recursive`는 각 행을 한 번씩만 준다. `max_depth` 단계보다 먼 행이 있으면 에러이며, 조용히 빠지지 않는다. `start`의 행은 0단계이고, 여러 길로 닿는 행은 가장 적은 단계로 센다. 그래서 데이터에 순환이 있어도 끝난다.
- 행 집합의 술어는 단위 테스트에서 실행되지 않는다. 단위 테스트는 로드된 행을 손으로 넘기기 때문이다(§4.12). 틀린 술어는 통합 테스트가 잡는다.
- 이걸로도 표현할 수 없는 "데이터를 끝없이 따라가는" 로직은 한 유스케이스에 담을 수 없다(§7.1).

### 4.8 대량 쓰기

```python
@usecase
def import_products(rows: list[ProductRow]) -> Changes:
    return insert_all(Product(sku=r.sku, price=r.price) for r in rows)   # COPY, 청크 스트리밍

@usecase
def expire_orders(now: Now = INJECTED) -> Changes:
    return orders.expire_older_than(now - timedelta(days=30))   # Repository의 집합 변경 팩토리

@batch_usecase(chunk=5_000, cursor=Account.id, job="apply-interest-2026-11")
def apply_interest(accounts: Chunk[Annotated[Account, Load(Account.product)]]) -> Changes:
    return changes(a.set(Account.balance.add(calc_interest(a))) for a in accounts)   # balance: Col[Decimal]

await app.run_batch(apply_interest)   # 청크마다 커밋, 체크포인트는 같은 트랜잭션에 기록, 재시작 시 이어서
```

집합 변경의 `emit_each`는 `UPDATE … RETURNING id, version`의 결과로 이벤트 순서 번호를 채워 outbox INSERT에 넘긴다(한 문장의 CTE).

- **`insert_all`은 행이 더 많은 `insert`가 아니다**([ADR-0010](../adr/0010-writes-beyond-set.md)). `insert(entity)`는 파이프라인 커밋 배치 안에서 행 하나를 쓰고, 다른 행 변경처럼 계획된다(§4.4). `insert_all(...)`은 많은 행을 COPY나 청크로, 파이프라인 밖에서, 행 단위 계획 없이 스트리밍한다(#33, 2차). 동작이 다르므로 이름이 다르다. `insert_all`은 owned 자식을 받지 않는다. 이를 추가할 방법이 없고, owned 자식을 넘기면 `UsageError`다.

### 4.9 TypedSQL과 t-string

```sql
-- shop/billing/queries/order_stats.sql
-- name: order_stats
-- not null: day, orders
SELECT date_trunc('day', created_at) AS day, count(*) AS orders, sum(total_amount) AS revenue
FROM orders
WHERE created_at >= :since
GROUP BY 1
ORDER BY 1;
```

```python
from shop.billing.generated import sql          # platina gen 결과 (저장소에 커밋됨)

stats: list[sql.OrderStatsRow] = await app.query(sql.order_stats(since=datetime(2026, 11, 1, tzinfo=UTC)))

# 즉석 쿼리: t-string + DTO, 컬럼은 런타임에 검증
rows = await app.query(raw(OrderSummary, t"SELECT id, number, total_amount AS total, 0 AS item_count FROM orders WHERE user_id = {uid}"))
```

- **`platina gen`**(#24, [ADR-0019](../adr/0019-query-path-and-generated-queries.md))은 `<package>/queries/*.sql`에서 `<package>/generated/sql.py`를 만든다. 한 파일에 쿼리를 몇 개든 둘 수 있고 각 쿼리는 `-- name:` 아래에 온다. `:since`가 파라미터이며, 문자열·따옴표 붙은 이름·주석 안의 글자는 건드리지 않는다. 배열 슬라이스는 `a[low : high]`로 쓴다. `:high`처럼 붙이면 파라미터가 된다. 함수는 파라미터를 키워드로 받고, 클래스는 PostgreSQL이 알려준 타입에서 온다.
- **`NULL`**: 어떤 결과가 `NULL`일 수 있는지 PostgreSQL은 알려주지 않는다. 그래서 `-- not null:`에 적지 않은 필드는 `T | None`이고, 적은 것은 실행할 때마다 검사한다. 파라미터는 `-- optional:`에 적은 것만 `None`을 받는다.
- 엔티티 컬럼에서 온 결과는 엔티티가 정한 클래스를 갖는다(`Id[Order]`, enum). 타입 매핑에 클래스가 없는 타입(`jsonb`, `interval`, 결과로 나온 배열이나 데이터베이스의 enum)은 캐스트하라고 알려주는 오류다. 파라미터로는 데이터베이스의 enum이 `str`을 받는다.
- **실행할 때마다 컬럼을 DTO와 비교한다.** `raw(...)`와 생성 함수가 같으며 이름, 타입, `NULL`을 본다. 맞지 않으면 그 컬럼을 짚는 `UsageError`다.
- `raw(...)` 안의 값은 텍스트가 아니라 항상 파라미터이고, 그 클래스의 컬럼 타입으로 캐스트된다. 리스트, 튜플 등의 시퀀스는 배열이다(`= ANY({ids})`).

### 4.10 이벤트 소비: 프로젝션, then, process

#### 프로젝션: 대상과 키를 선언하고, 본문은 필드 연산만

```python
@projection(on=OrderPaid, into=UserSpending, key=OrderPaid.user_id)    # 기본 inline: 같은 트랜잭션
def user_spending(e: OrderPaid) -> Ops[UserSpending]:
    return (UserSpending.total.add(e.total.amount),)

@projection(on=OrderPaid, into=DailyRevenue, key=lambda e: e.paid_at.date(),
            allow_hot_key="트래픽이 낮고 일별 합계의 강한 일관성이 필요함")   # 명시적 opt-in
def daily_revenue_strict(e: OrderPaid) -> Ops[DailyRevenue]:
    return (DailyRevenue.total.add(e.total.amount),)
```

```python
@projection(on=OrderPaid, into=DailyRevenue, key=lambda e: e.paid_at.date(), mode="async")
def daily_revenue(e: OrderPaid) -> Ops[DailyRevenue]:                  # 날짜 키 집계는 async로
    return (DailyRevenue.total.add(e.total.amount),)
```

- **대상(`into`)과 키(`key`)는 선언에, 본문은 그 행에 대한 필드 연산만.** 본문이 다른 키로 upsert하는 식의 우회가 불가능해서 seal이 핫 로우 규칙을 정확히 검사할 수 있다. 행 여러 개를 갱신해야 하면 프로젝션을 나눈다.
- **inline 키 규칙**: 이벤트의 엔티티 ID 필드만 허용. 날짜·상수 같은 파생 키는 seal에서 거부(async 또는 `allow_hot_key`). 엔티티 ID도 뜨거울 수 있으므로, 실행의 각 시도는 쓰려던 프로젝션과 문장이 충돌한 프로젝션을 보고한다(`Observer`, §10.10).
- **대상은 읽기 모델이다**([ADR-0018](../adr/0018-event-log-and-inline-projections.md), #23). 키가 `pk(generated="projection")`인 엔티티이고, 키는 float와 `Decimal`을 뺀 모든 컬럼 타입이 될 수 있다. 행은 프로젝션만 추가하므로 생성자 호출은 `UsageError`이고, 읽기 모델을 가리키는 `fk`, `aggregate_root=True`, 프로젝션이 없는 읽기 모델은 `SealError`다. 프로젝션의 키는 읽기 모델의 키와 타입이 같다.

  ```python
  class UserSpending(Entity, table="user_spending"):
      user_id: Col[Id[User]] = pk(generated="projection")
      total: Col[Decimal]                 # 새 행은 0에서 시작
      last_paid_at: Col[datetime | None]
  ```
- **새 행**에서 숫자는 0, 그 밖은 선언한 기본값이나 `NULL`로 시작한다. 셋 다 없는 컬럼은 `SealError`다. 다른 기본값을 가진 숫자, 읽기 모델의 `Check`와 `@invariant`도 `SealError`다. PostgreSQL은 upsert가 제안한 행을 검사하는데, 그 행에는 증분만 들어 있기 때문이다.
- 본문은 유스케이스 다음에, 이벤트 순서대로 실행된다. 한 행에 대한 연산은 쓰기 하나로 합친다. `()`를 돌려주는 본문은 아무 행도 쓰지 않는다.
- **async 프로젝션 소비자**는 직렬 경로다. 로그를 별도 READ COMMITTED 트랜잭션에서 읽고, 효과와 체크포인트를 **REPEATABLE READ** 트랜잭션에 함께 커밋한다(필드 연산이 교환 가능하고 체크포인트마다 소비자가 하나라 SERIALIZABLE이 필요 없다). 독성 메시지가 오면 건너뛰지 않고 **멈추고 알린다.** 건너뛰면 읽기 모델이 틀어진다.
- **소비자 실행**([ADR-0020](../adr/0020-consumers-of-the-event-log.md), #31): `platina work`는 시그널을 받을 때까지 앱의 모든 async 프로젝션을 돌린다. `await app.work(poll="1s")`는 같은 일을 사용자의 프로세스에서 한다. `await app.catch_up()`(`catch_up_sync`)은 커밋된 것까지 적용하고 돌아오며, 테스트나 예약 작업에 쓴다. 워커가 둘이어도 해가 없다. 체크포인트는 그 워커가 읽은 위치에서만 움직인다.
- **하나가 멈춰도** 나머지는 계속한다. 에러는 어떤 이벤트가 왜 문제인지 로그(`platina`)와 플러그인(`consumed`, §10.10)에 알린다. 모두 멈추면 `app.work()`가 `ConsumerStopped`를 낸다. 다시 시작하면 같은 이벤트를 다시 시도한다. 데이터베이스가 응답하지 않는 것으로는 멈추지 않는다. `then`과 `@process`의 작업을 테이블에서 가져오지 못할 때도 마찬가지다.
- **async 프로젝션의 키**는 이벤트의 어떤 필드나 함수여도 된다. 그 행을 기다리는 실행이 없으므로 `allow_hot_key`를 함께 쓰면 `SealError`다.
- `platina consumers list`는 소비자마다 남은 이벤트 수를 보여 주고, `forget NAME`은 소비자를 지우며, `skip NAME`은 지금까지의 이벤트 뒤로 옮긴다. inline 프로젝션을 async로 바꿀 때는 `skip`이 필요하다. 읽기 모델에 옛 이벤트가 이미 들어 있기 때문이다.

#### then과 process: 2계층 작업 파이프라인

```python
@process(on=PaymentRequested)                       # 외부 IO가 허용되는 유일한 장소
async def approve_payment(e: PaymentRequested, ctx: ProcessContext, pg: PgClient) -> Bound | None:
    res = await pg.approve(e.payment_key, e.amount, idempotency_key=ctx.idempotency_key)
    if res.ok:
        return confirm_payment.bind(order=Order.ref(e.order_id), approval=res.id)
    return cancel_order.bind(order=Order.ref(e.order_id), reason=res.code)
    # app.run을 부르지 않는다. 돌려준 서술을 디스패처가 완료 기록과 한 트랜잭션에 커밋한다.

class InsufficientBalance(DomainError, retry_later=RetryLater(max_attempts=5, within="1h")): ...
```

```
outbox 로그 ─[핸들러마다 리더 하나: xid 워터마크, READ COMMITTED]→ 작업 테이블에 자기 작업 INSERT (+ 자기 체크포인트, 같은 문장)
`then(...)` ─[그 실행의 커밋 배치]→ 작업 테이블 INSERT
작업 테이블 ─[워커: 짧은 READ COMMITTED 트랜잭션으로 작업을 가져옴, SKIP LOCKED]→ 핸들러 실행 (외부 IO는 트랜잭션 밖)
           ─[디스패처: 작업 ID를 실행 ID로 해서 돌려받은 유스케이스 실행. run_claim이 곧 완료 기록]→ 완료
```

- **process는 서술을 돌려준다.** 디스패처가 그 유스케이스와 완료 기록을 한 트랜잭션에 커밋하므로, 커밋된 뒤에는 재전달 자체가 없다. 흔한 형태(IO 후 유스케이스 하나)에서는 키 설계가 필요 없다. 유스케이스가 여럿이면 `then`으로 잇는다. 디스패처는 실행기를 import하지 않는다. 묶인 유스케이스를 실행 ID로 실행하는 함수를 `app`이 넘겨준다(ADR-0001).
- **외부 멱등성은 따로 필요하다.** 외부 IO는 끝났는데 디스패처가 커밋하기 전에 죽으면 재전달되고, 외부 호출이 반복된다. 그래서 프레임워크가 이벤트 기반 `ctx.idempotency_key`를 주고, 외부 호출에 이 키를 쓰는 것을 규칙으로 한다. 멱등 키를 받지 않는 외부 API는 "상태를 먼저 조회한 뒤 판단"으로 짠다.
- **리스는 트랜잭션 밖에서.** 행 락을 쥔 채 외부 IO를 기다리면, 그 트랜잭션이 xid를 가진 채 열려 있어 로그 리더의 xid 워터마크 전체가 멈춘다. 리스 획득과 완료 기록은 각각 짧은 트랜잭션이다.
- **완료 기록과 펜싱은 `run_claim` 하나로.** 디스패처는 작업 ID를 실행 ID로 쓰므로, 유스케이스 트랜잭션의 첫 문장인 `run_claim` INSERT가 곧 완료 기록이다. 리스가 만료돼 두 워커가 같은 작업을 끝내면, 늦은 쪽은 23505를 받고 아무것도 하지 않는다(먼저 온 쪽이 아직 진행 중이면 유니크 키에서 기다렸다가 결정된다). 핸들러가 `None`을 돌려줘도 디스패처는 `run_claim`만 담은 트랜잭션을 커밋해 완료를 남긴다. 리스 토큰을 읽지 않으므로 내부 테이블 규칙을 지킨다.
- **같은 집계 안의 순서**: 핸들러와 집계 키마다 가장 앞선 작업 하나만 처리 중일 수 있다(예: 같은 주문의 `PaymentCancelled`가 `PaymentRequested`를 앞지르지 않음). 두 종류의 이벤트를 받는 핸들러 `on=(PaymentRequested, PaymentCancelled)`는 둘을 한 순서로 처리하고, 서로 다른 두 핸들러 사이에는 순서가 없다. `ordered=False` 이벤트와 `then`의 유스케이스는 서로 기다리지 않는다.
- **실패 종류 구분**:
  - 데이터베이스 문제(연결, `RunTimeout`, `OutcomeUnknown`, 40001 한도 초과): 1초에서 시작해 5분까지 두 배씩 늘려 가며 횟수 제한 없이 재시도한다. 아래의 시도 횟수에는 들어가지 않지만, 그 기간은 계속 흐른다. 핸들러도 같은 키로 다시 호출된다.
  - 핸들러가 던진 예외와 `timeout=`(30초) 초과: `retry=RetryLater(...)` 안에서 재시도한다. 기본은 첫 실패부터 24시간 동안 15번이다.
  - 유스케이스가 던진 예외: 기본은 즉시 dead-letter. 예외 타입이 `retry_later=RetryLater(max_attempts, within)`를 선언한 `DomainError`일 때만 나중에 재시도한다. 대기 시간은 두 배씩 늘어 그 기간을 채운다. 이 설정은 작업 러너에서만 의미가 있고, HTTP에서 부른 `app.run`에서는 즉시 전파된다. 상한을 넘으면 dead-letter. 핸들러가 `DomainError`를 던져도 똑같이 처리한다.
  - 맨 앞 작업이 dead-letter로 가면 **그 키의 뒤 작업도 막는다.** 피해가 집계 하나로 격리된다. `platina jobs list`(`platina.migrate.count_jobs`)는 기다리는 작업, 죽은 작업, 막힌 키의 수를 센다. `platina jobs dead`는 죽은 작업을 보여 준다. `platina jobs retry N --reason ...`과 `skip N --reason ...`으로 처리를 결정하고, 누가 언제 왜 그랬는지가 작업에 남는다. `job_ended`를 가진 플러그인은 시도마다 호출된다(§10.10).
- `then` 유스케이스는 유스케이스 의미론 그대로 SERIALIZABLE로 실행된다.
- `pg: PgClient`처럼 외부 의존성은 `app.provide(PgClient, factory)`로 등록해 주입한다. 객체는 워커마다 하나다. 팩토리가 async 컨텍스트 매니저를 돌려주면 끝날 때 닫는다. 두 번째 `provide`는 첫 번째를 대신하므로, 테스트에서 가짜 객체로 바꿀 수 있다. 유스케이스에는 이런 주입이 없다.
- **작업도 `platina work`가 처리한다.** 핸들러마다 동시에 `--jobs 10`개까지다. `app.work()`와 `app.catch_up()`도 마찬가지이고, `catch_up`은 기한이 된 작업과 거기서 이어지는 작업까지 모두 처리한다. 워커는 몇 개든 띄울 수 있다.
- **새 핸들러는 이벤트 로그의 처음부터 시작한다.** 처음 시작하기 전에 `platina consumers skip NAME`을 실행하면 옛 이벤트를 건너뛴다.
- **작업이 기다리는 동안** 그 이벤트와 유스케이스는 이름과 필드를 유지해야 한다. 새 릴리스가 추가하는 필드나 파라미터에는 기본값이 필요하다. 더는 맞지 않는 것은 dead-letter로 간다.
- `platina expire-jobs --days 7`은 끝난 작업을 실행 ID와 함께 지운다. 사용자가 주기적으로 실행하며, 최소 하루는 남긴다.

### 4.11 웹 프레임워크 통합 (FastAPI 예)

```python
from fastapi import FastAPI, Header
from platina.integrations.fastapi import lifespan, ConsistencyTokenMiddleware

api = FastAPI(lifespan=lifespan(app))           # 기동 시 app.seal(), 종료 시 풀 정리
api.add_middleware(ConsistencyTokenMiddleware)  # X-Consistency-Token 헤더 ↔ contextvar

@api.post("/orders/{order_id}/pay")
async def pay_order(order_id: UUID, idem: str = Header(alias="Idempotency-Key")):
    await app.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(current_user().id)),
                  idempotency_key=idem)
    return {"ok": True}                         # 미들웨어가 result.token을 응답 헤더에 실음

@api.get("/orders")
async def list_orders():
    return await app.query(orders.summaries(user_id=current_user().id))   # 요청 헤더의 토큰 자동 적용
```

### 4.12 테스트

```python
# 단위 테스트: DB 없음. 유스케이스와 step은 직접 호출하면 StepResult를 돌려준다
def test_pay_moves_balance():
    order = Order.stub(status=PENDING, total=Money(amount=Decimal("1000")))
    wallet = Wallet.stub(balance=Money(amount=Decimal("5000")))
    r = pay(order, wallet, now=datetime(2026, 11, 24, tzinfo=UTC))
    assert r.updated(order)[Order.status] == PAID
    assert r.updated(order)[Order.paid_at] == datetime(2026, 11, 24, tzinfo=UTC)
    assert r.updated(wallet)[Wallet.balance.path(Money.amount)] == Add(Decimal("-1000"))
    assert r.events == [OrderPaid(order_id=order.id, user_id=order.user_id,
                                  total=order.total, paid_at=datetime(2026, 11, 24, tzinfo=UTC))]

def test_checkout_charges_discounted_total():
    order, coupon = Order.stub(total=Money(amount=Decimal("1000"))), Coupon.stub(rate=Decimal("0.1"))
    wallet = Wallet.stub(balance=Money(amount=Decimal("5000")))
    r = checkout(order, coupon, wallet, now=NOW)
    assert r.updated(wallet)[Wallet.balance.path(Money.amount)] == Add(Decimal("-900"))   # chain 덕분에 할인 금액으로 차감

def test_alias_of_moved_snapshot_is_rejected():
    @usecase
    def bad(order: PayableOrder, wallet: ChargeableWallet) -> Changes:
        alias = order
        with chain(order, wallet) as (c, order, wallet):
            c.run(charge, wallet, alias.total)            # chain 전에 만든 별칭
        return c.changes
    with pytest.raises(MovedSnapshotAccess):
        bad(Order.stub(), Wallet.stub())
```

다음 예제는 §4.2의 상점이 아니라 [스파이크 0002](../spikes/0002-use-cases-on-paper.md)의 엔티티(`tests/market`)를 쓴다:

```python
def test_merge_deletes_the_source():                       # 스파이크 0002 유스케이스 6 (ADR-0010)
    won = Money(amount=Decimal("5"))
    tea = Item.stub(variant="tea", quantity=1, price=won, position=0)
    src = Order.stub(status=OrderStatus.PENDING, total=won, user_id=None, items=[tea])
    dst = Order.stub(status=OrderStatus.PENDING, total=won, user_id=None, items=[])
    r = merge(src, dst, None)
    assert r.removed(src)       # owned 항목과 티켓도 함께 삭제되며, 행이 아니라 "src의 모든
                                # owned 자식"으로 기록된다 (ADR-0010: src의 로드된 자식에
                                # 대해서는 r.removed(item)이 참이고, 로드되지 않은 자식은 나열되지 않는다)
    assert r.removed(src.items[0])

def test_transfer_inserts_the_root_and_its_legs():         # 스파이크 0002 유스케이스 8
    src, dst = (Account.stub(balance=Money(amount=Decimal(n)), allow_overdraft=False) for n in ("100", "0"))
    r = transfer(src, dst, Money(amount=Decimal("30")))
    assert len(r.inserted(Transfer)) == 1
    assert len(r.inserted(Leg)) == 2
```

```python
# Repository 테스트: 생성 SQL 스냅샷 (DB 없음)
def test_summaries_sql(snapshot):
    assert compiled(app, orders.summaries(user_id=uid)).sql == snapshot

# 통합 테스트: 실제 PostgreSQL + 왕복 예산
async def test_pay_roundtrips(app_with_db):
    with app_with_db.expect_roundtrips(max=2):          # 로드 1 + 커밋 배치 1
        await app_with_db.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user_id)))
```

- `r.updated(entity)`는 컬럼으로 - 임베디드 값의 일부라면 경로로 - 인덱싱하고, 컬럼을 키로 하는 dict와 비교하지 않는다: `Column`은 해시할 수 없다(§8.2). 증가분은 `Add(amount)`로 읽힌다. 통째로 쓴 값의 일부는 그 값에서 읽는다. 단계가 쓰지 않은 컬럼은 무엇을 썼는지 나열하는 `UsageError`다(`Order.status in r.updated(order)`는 오류 없이 묻는다). `r.updated(order).operations == [...]`는 한 행의 모든 쓰기를 비교하고, `r.written`은 단계가 쓰는 모든 행이므로 `r.written == [order]`는 다른 것이 바뀌지 않았다는 뜻이다(#27).
- `r.updated(row)`와 `r.removed(row)`는 로드한 행을 클래스와 키로 찾으므로, 넘겨준 stub으로 물으면 된다. `r.inserted(Item)`은 새 행들을 루트의 키와 함께 준다. 루트와 따로 로드한 owned 자식도 삭제된 루트의 키를 가지면 삭제된 것이고, 그 키를 모르면(`Item.stub(order_id=...)`를 주지 않았으면) `UsageError`다.
- `contents(order)`는 행을 로드된 관계까지 담은 `dict`로 준다. `==`가 하지 않는 깊은 비교다(ADR-0003). `compiled(app, query)`는 쿼리나 행 집합의 SQL을 DB 없이 준다. 둘 다 `Add`와 함께 `platina.testing`에 있다.

### 4.13 에러 메시지 예시

```
RelationNotLoaded: Order.items는 로드되지 않았습니다.
  위치: shop/billing/usecases.py:12  (pay)
  실제 로드 선언: order: Order
  해결: 파라미터의 로드 선언(`Load(Order.items)` 또는 Profile)에 Order.items를 추가. 테스트에서는 Order.stub(items=...)로 전달

MovedSnapshotAccess: alias는 chain으로 이동된 order의 별칭입니다. Order.total을 읽었습니다.
  위치: shop/billing/usecases.py:31  (checkout)
  해결: chain이 돌려준 order를 사용하거나, 변경 전 값이 필요하면 c.original(order)

UnloadedReference: Order.ref(...)에 .set을 호출했습니다. ref는 로드 요청일 뿐입니다.
  해결: 유스케이스 파라미터로 받아 로드하거나, Order.where(Order.id == x).set(...)로 명시

SealError: inline 프로젝션 daily_revenue의 키가 엔티티 ID가 아닙니다 (date).
  해결: mode="async" 또는 allow_hot_key="사유"

SealError: 집합 변경이 불변식으로 보호된 필드를 수정합니다.
  위치: shop/billing/repos.py:41  (OrderRepo.expire_older_than)
  필드: Order.status  ← @invariant paid_requires_total (entities.py:29)
  해결: 불변식을 Check(...)로 옮기거나 .set(..., unsafe_bypass="사유") 명시

SealError: refund의 파라미터 wallet은 의존 로드(Load.when)로 채워지지만 기본값이 없습니다.
  위치: shop/billing/usecases.py:58  (refund)
  해결: wallet: PointWallet = INJECTED 로 작성 (실행기가 채우며, bind와 app.run은 이 값을 받지 않음)

SealError: Profile(Order.items, Item.allocations)에 Order에서 시작하지 않는 경로가 있습니다: Item.allocations.
  위치: shop/billing/repos.py:22  (OrderRepo.releasable)
  사용처: expire_order (shop/billing/usecases.py:74)
  해결: 경로를 그것이 이어 가는 관계 위에 작성: Profile(Order.items.load(Item.allocations))

SealError: 부분 로드 Order.items.where(...)가 Item.created_at을 datetime 상수와 비교합니다.
  위치: shop/billing/repos.py:18  (OrderRepo.recent_items)
  사용처: refund (shop/billing/usecases.py:58)
  값: 2026-11-26 09:14:03+00:00, 선언이 평가될 때 고정됨
  해결: 실행마다 알 수 있는 시각이나 고정된 날짜는 의존 로드: Load.after(fn). 시계의 시각은 fn의 파라미터로 now: Now를 받음

SealError: Load.when 식이 모호합니다. refund_merge에는 Order 타입 파라미터가 둘(src, dst) 있습니다.
  해결: Load.after(함수)로 어느 파라미터인지 명시

ModuleBoundaryError: shop.catalog.usecases.restock 이 billing 모듈의 엔티티 Order 를 로드합니다.
  해결: billing 이 공개한 조회(orders.summaries)를 사용하거나 이벤트로 통신
```

모든 메시지는 같은 형식을 따른다([ADR-0006](../adr/0006-exception-fields-and-rendering.md)). 헤드라인 다음에 있는 항목마다 두 칸 들여쓴 줄이 하나씩 붙는다. 순서는 `Location: <file>:<line>  (<function>)`, `details`의 줄들(순서대로), 마지막으로 `Fix: <hint>`다. 위 예시의 줄 라벨은 번역했지만 실제 메시지의 라벨은 영어다. 위에 보이는 `ClassName:` 접두는 트레이스백이 붙이는 것이며(트레이스백에서는 `platina.core.errors.RelationNotLoaded:`처럼 모듈 경로가 붙는다) `str(exc)`에는 포함되지 않는다. `RelationNotLoaded`는 #11부터 헤드라인과, 추가할 선언을 알려 주는 `Fix:`를 갖는다. 위치는 #14부터 있다. #17부터 실행은 그 엔티티를 로드하는 파라미터마다 `Actual load declaration` 줄을 하나씩 더한다. `Load.after` 함수가 관계를 읽은 경우에도 그렇다.

---

## 5. 비동기

### 계층별 선택

| 계층 | 선택 |
|---|---|
| 코어 (로드 계획, ChangeSet, SQL 컴파일) | **sans-IO**, 비동기 라이브러리 의존 없음 |
| async 실행기 | **anyio** API로 작성 (취소 의미론·구조적 동시성) |
| 백엔드 | **asyncio 전용**, uvloop은 사용자 선택 |
| sync 실행기 | sync psycopg 드라이버(`SyncPsycopgDriver`, ADR-0013)를 직접 구동, 1급 경로 |
| 드라이버 | **psycopg 3.3+** 단일 |

### anyio를 쓰는 이유
- **취소 의미론**: 커밋·롤백 구간을 `CancelScope(shield=True)`로 보호
- **구조적 동시성**: 독립적인 로드를 task group으로 병렬 실행, 실패 시 깔끔한 취소

```python
async def run(bound: Bound, *, idempotency_key: str | None = None) -> RunResult:
    engine = run_usecase(record, arguments, run_id, settings, real_sources(), entities, dialect)
    return await drive_async(engine, driver, usecase=record.name, budget=settings.budget)
    # 엔진(§10.5)이 명령을 내고, drive_async는 풀에서 autocommit 연결을 빌려(ADR-0013)
    # 커밋 배치·롤백 구간에 shield를 건다
```

### 함수 색깔 문제 해소
도메인 함수는 IO도 없고 제너레이터도 아니다(의존 로드는 선언으로 한다). 그래서 sync/async는 물론 어떤 색에도 물들지 않고, 유스케이스와 step은 평범한 함수로 `chain`에서 자유롭게 합성된다.

### 파이프라인
로드 계획이 실행 전에 확정되므로 psycopg 파이프라인 모드로 계획의 각 단계를 한 번의 왕복에 보낸다. 식 형태 의존 로드(`Load.when`)는 같은 단계에 서브쿼리로 접히고, `Load.after`만 단계를 하나 더한다. 커밋 시 INSERT·UPDATE·outbox도 파이프라인으로 묶는다. 단, `COPY`는 파이프라인에서 지원되지 않으므로 대량 삽입은 별도 경로. 드라이버는 각 파이프라인을 autocommit 연결에서 실행하고 - 트랜잭션은 엔진 자신의 문장이 열고 커밋한다 - 모든 문장의 결과를 예외로 던지는 대신 데이터로 돌려준다([ADR-0013](../adr/0013-psycopg-driver-replies.md)).

---

## 6. 지원 대상

### 런타임
- **Python 3.14.1+**([ADR-0015](../adr/0015-python-3-14-1-floor.md)): t-string(PEP 750), 지연 평가 어노테이션(PEP 649/749), free-threaded 공식 지원
- **PostgreSQL 14+**: 클라이언트 libpq 14 이상이 파이프라인 모드 요건. 서버도 14+

### 기존 ORM과의 공존 (독립 ORM 기준)
- 어댑터를 만들지 않는다. 대신 **같은 DB를 함께 쓰는 공존**만 지원한다
  - `platina pull`: DB 카탈로그를 읽어 엔티티 정의를 생성 (Django·SQLAlchemy가 관리하던 DB 모두 동일하게 동작)
  - `version_column(trigger=True)`는 `version`을 올리지 않은 `UPDATE`에 대해 올려 주는 **DB 트리거**를 만든다: 다른 ORM의 쓰기도 낙관적 락에 걸린다. 자기 테이블만 보므로 자식 행에 쓴 것은 루트를 올리지 않는다(#25)
  - 주의: SERIALIZABLE의 보장은 SERIALIZABLE 트랜잭션끼리만 성립하므로, 다른 ORM이 쓰는 테이블에선 `version` 트리거가 실질적 안전장치
- CRUD·어드민은 기존 ORM에 두고, 핵심 유스케이스만 Platina로

### 단계별 도입 (계단)

| 단계 | 도입하는 것 | 얻는 것 |
|---|---|---|
| 0 | `platina pull` + 조회 경로(TypedSQL)만 사용 | 타입 붙은 SQL, 쿼리 계측 |
| 1 | 로드 선언 + 유스케이스 1개 | N+1의 구조적 제거, 파이프라인 |
| 2 | 유스케이스 확대 + `chain` | DB 없는 테스트, 자동 재시도 |
| 3 | inline 프로젝션·outbox | 감사, 읽기 모델 |
| 4 | async 프로젝션·process·모듈 경계 | 서비스 분리 준비 |

> 독립 ORM을 택했으므로 "기존 ORM에 플러그인을 얹는 0단계"는 사라졌다. 대신 조회 경로부터 들어오는 것이 가장 낮은 진입점이다.

### 타깃 사용자
- **주 타깃**: "지금은 모놀리스로 빠르게, 나중에 떼어낼 때 고통 없이"를 원하는 팀
- **잘 맞는 도메인**: 주문, 원장, 예약, 정산, 결제
- **목표**: "돈과 정합성이 걸린 20%를 이걸로"
- **경쟁하지 않는 영역**: 단순 CRUD·어드민

---

## 7. 한계

### 7.1 데이터를 따라가며 판단하는 도메인
의존 로드를 선언(식·함수·재귀)으로만 허용했기 때문에, 모든 유스케이스의 왕복 단계 수가 seal 시점에 확정된다. 대가로, 깊이를 미리 알 수 없게 데이터를 따라가는 로직(재귀 CTE로도 표현되지 않는 탐색)은 한 유스케이스에 담을 수 없다.

이때 유스케이스를 둘로 나누는 건 불편함에서 끝나지 않고 **원자성을 잃는다.** 첫 트랜잭션에서 읽은 값이 두 번째 트랜잭션의 쓰기를 보호하지 못한다. 그래서 이런 로직은 재귀 CTE·TypedSQL로 DB 안에서 계산하거나, 두 번째 유스케이스가 전제를 다시 로드해 검증하도록 설계해야 한다.

### 7.2 외부 세계와의 상호작용
외부 결과가 쓰기를 결정하는 흐름은 process 핸들러와 여러 유스케이스로 쪼개진다. JPA의 메서드 하나가 이벤트 흐름이 되는 비용은 그대로 남는다.

### 7.3 SERIALIZABLE 기본값의 비용
경합이 심한 테이블에서는 직렬화 실패와 재시도가 늘어난다. 여기서 두 종류의 40001은 성격이 다르다. SSI의 읽기/쓰기 의존성 실패(write skew 상황)는 `isolation=REPEATABLE_READ` + `version`으로 벗어날 수 있지만, 그러면 write skew를 막지 못한다. 핫 로우에서 생기는 같은 행의 쓰기 충돌("could not serialize access due to concurrent update")은 벗어날 수 없다. REPEATABLE READ와 SERIALIZABLE에서는 동시에 실행되는 Command가 트랜잭션의 스냅샷 이후 그 행을 갱신하고 커밋했다면 `lock="for_update"`도, 읽지 않는 증감(blind increment, `.add(n)`)도 이를 피하지 못한다. 그런 쓰기 쪽은 각각 대기하다 한 번 실패하고 재시도된다(스파이크 0002, 재현됨; [ADR-0005](../adr/0005-hot-rows-under-serializable.md)). 스파이크 0003(§9.2)이 핫 로우 한 행에서 이를 측정했다. `lock="for_update"`는 읽지 않는 증감만큼 자주 실패하고(워커 8 / 32 / 64에서 시도의 약 31-41 / 75-78 / 90 %) 실패 지점만 로드 문장으로 옮기므로, 탈출구가 아니라 "fail early"로 본다. `lock=`을 남길지, 그리고 실제로 뜨거운 행에 설계가 어떤 방식을 택할지(후보는 ADR-0005에 있다)는 #64에서 정한다. inline 프로젝션이 만드는 핫 로우는 키 규칙(§4.10)으로 대부분 막지만, 엔티티 ID 키도 뜨거울 수 있다. [스파이크 0003](../spikes/0003-ssi-internal-tables.md)에서 측정한 결과(§9.2): 균등 접근에서 SERIALIZABLE은 REPEATABLE READ 처리량의 약 10 % 이내이고 커밋당 시도는 1.007회 이하다. 편중 접근의 재시도는 대부분 두 수준이 함께 겪는 같은 행 충돌이고, SERIALIZABLE은 약 7 % 빠른 경우부터 17 % 느린 경우까지 있었다. 찾아낸 거짓 충돌의 주된 원인은 둘이다. 플래너가 순차 스캔으로 처리하는 읽기는 릴레이션 단위 잠금을 걸고(작은 테이블), 계속 커지는 키는 최근 행의 읽기(부모의 기본 키 인덱스를 읽는 새 자식의 외래 키 검사 포함)와 새 INSERT를 같은 인덱스 페이지에 모은다([ADR-0007](../adr/0007-ever-increasing-entity-keys.md), Proposed).

오래 열려 있는 트랜잭션 하나가 다른 트랜잭션을 늦추거나 멈추게 한다. 그 트랜잭션이 열려 있는 동안 PostgreSQL은 뒤에 온 SERIALIZABLE 트랜잭션이 읽은 것을 크기가 고정된 테이블에 계속 보관한다. 이 테이블이 가득 차면 실행이 53200으로 실패한다. 한꺼번에 너무 많이 실행한 것이 원인이면 재시도가 도움이 되지만, 오래된 트랜잭션이 열려 있는 동안에는 소용이 없다([스파이크 0015](../spikes/0015-ssi-out-of-memory.md)). 같은 서버의 다른 데이터베이스에 있는 트랜잭션도, 다른 격리 수준이지만 이미 쓰기를 한 트랜잭션도 원인이 된다. 이런 트랜잭션은 이벤트 로그(§8.4)를 붙잡아 두고 작업 테이블도 느리게 만든다. 대책은 다음과 같다.
- 감당할 수 있는 모든 역할에 `idle_in_transaction_session_timeout`을 약 `1s`로 설정하고, 오래 걸리는 마이그레이션이나 배치 작업을 애플리케이션과 동시에 돌리지 않는다.
- `max_pred_locks_per_transaction`을 64 대신 256에서 1024로 올린다. 1024는 기본 연결 수에서 메모리를 약 33 MB 더 쓴다.
- 열려 있는 트랜잭션이 없는데도 53200이 계속되면 서버를 재시작한다. PostgreSQL(14, 17, 18에서 확인)은 `SERIALIZABLE READ ONLY` 트랜잭션(`app.read(consistency="serializable")`가 실행하는 것)이 53200으로 실패하면 그 자리를 영영 돌려받지 못할 수 있다(스파이크 0015). 조회는 재시도하지 않으므로 Platina가 이를 더 악화시키지는 않는다.
- 동시에 열리는 SERIALIZABLE 트랜잭션을 약 √(50 × 슬롯 수)보다 적게 유지한다. 슬롯은 `max_connections`에 PostgreSQL 자체 프로세스를 더한 수이고, 기본 설정에서는 82다. 모든 풀의 합이 이 값을 넘지 않아야 한다.

### 7.4 대량 쓰기의 남은 문제
- 집합 기반 갱신은 `@invariant`가 없는 필드에만 허용
- 청크 커밋은 체크포인트·멱등성으로 처리하지만, 작은 Spring Batch를 직접 운영하는 셈

### 7.5 결정적 한계: ORM이 아니라 아키텍처
"암묵적 IO 없음"과 "불변 엔티티"는 점진적일 수 없고, 가변 모델을 전제하는 생태계(Django admin, DRF, factory_boy)와 맞지 않는다. 독립 ORM을 택했으므로 기존 코드베이스에 스며드는 경로는 "같은 DB 공존"뿐이다.

### 7.6 범위 제한에서 오는 한계
- 초기에는 PostgreSQL 전용(MySQL은 시점 미정), psycopg 전용, asyncio 전용
- 빌드에 코드젠 단계 추가, 코드젠에는 임시 DB 필요(생성물은 커밋)

### 7.7 인프라 테이블의 비용
- 모든 커맨드가 실행 ID 행을 INSERT한다(호출자 키면 결과 행까지 2줄). 보존 기간이 지난 행은 정리 작업이 필요하다.
- `then`·`@process` 이벤트는 작업 테이블로 한 번 더 복사되고, 작업은 두 번 갱신된다. 이벤트와 핸들러 하나마다 WAL이 약 1.6 KB로, 이벤트 자체의 세 배가 넘는다([스파이크 0017](../spikes/0017-job-table.md)).
- 오래 열린 쓰기 트랜잭션 하나가 xid 워터마크를 붙잡으면 모든 소비자가 그만큼 지연된다.
- 이 비용들은 "감지보다 제거"의 대가다. 실행 ID 하나로 멱등성과 커밋 판정을 처리하고, 작업 테이블로 독성 메시지를 격리하는 대신 쓰기가 늘어난다. 실제 크기는 §9의 실험으로 잰다.

---

## 8. 결정 기록

### 8.1 정체성

**형태: 독립 ORM (런타임), 스키마 도구는 SQLAlchemy Core + Alembic (선택 extra)**
- 결정: 쿼리 컴파일러와 실행 엔진은 SQLAlchemy에 의존하지 않고 직접 만든다. 컴파일러에는 방언 계층을 두되 첫 구현은 PostgreSQL 방언 하나로 시작한다. DDL·리플렉션·마이그레이션은 `platina[migrate]` extra에서 SQLAlchemy Core와 Alembic을 쓴다(§8.5).
- 근거: 실행 엔진은 파이프라인 단위로 명령을 내는 sans-IO 상태 기계라 SQLAlchemy의 실행 계층(DBAPI 커서, greenlet 기반 async)과 맞지 않는다. 쿼리 AST는 PostgreSQL 전용의 제한된 집합이고 불변 객체 그대로 로드 계획이자 캐시 키가 되므로 직접 만드는 비용이 작다. 반면 DDL·카탈로그 리플렉션·마이그레이션은 직접 만들 때 비용이 가장 큰 부분이라 Core와 Alembic을 쓴다.
- 바로잡은 점: 이전 근거("SQLAlchemy의 Session·identity map과 충돌")는 틀렸다. Session은 ORM 계층의 것이고 Core에는 없다. 리뷰에서 이 점이 지적돼 근거를 다시 세웠고, 그 과정에서 스키마 도구를 Core에 맡기는 혼합안으로 결정이 바뀌었다.

**이름: Platina**
- 결정: 패키지·import 이름 `platina`, CLI도 `platina`. 선택 extra는 `platina[migrate]`와 `platina[testing]`(#27), 공식 플러그인은 `platina-pydantic`, `platina-saga`.
- 근거: platina는 백금이 처음 유럽에 알려질 때의 스페인어 이름("작은 은")이다. 백금의 성질 세 가지가 설계와 겹친다.
  - **반응하지 않는 귀금속**: 산에도 잘 녹지 않고 녹슬지 않는다. 도메인 코드는 DB와 반응하지 않는다(순수 함수).
  - **촉매**: 반응을 일으키지만 자신은 소모되거나 변하지 않는다. ORM이 트랜잭션을 돌려도 도메인은 그대로 남는다.
  - **표준의 원기**: 예전 국제 킬로그램 원기가 백금-이리듐 합금이었다. "Python ORM에는 JPA 같은 표준이 없다"에서 출발한 프로젝트와 이야기가 이어진다.
- 확인: 2026-11-25 기준 PyPI에 `platina`가 없다. GitHub에는 같은 이름의 라이브러리가 없고, 샤오미 기기 코드명으로 쓰인 커널 저장소 정도만 있다.
- 검토한 후보:
  - `purelational`(Pure + Relational, 첫 이름), `teduri`(테두리 = 경계): 다른 이름을 찾기로 하고 교체.
  - `munjigi`(문지기), `maedeup`(매듭), `purrm`(pure + ORM): 사용 가능했지만, platina가 "도메인은 순수하다"는 첫 번째 원칙을 성질로 설명해 더 핵심을 짚는다.
  - `platinorm`, `baekgeum`(백금): 사용 가능하지만 각각 접미사가 직설적이고, 로마자 표기가 해외 사용자에게 어렵다.
  - `platinum`, `iridium`, `rhodium`, `osmium`, `palladium`, `dojang`, `airlock`, `sluice`: PyPI에 이미 있음. `platine`: 독일어로 "회로 기판"이라 혼동. `edgewise`: EdgeDB용 ORM이 이미 사용. `docket`: 같은 이름의 Python 작업 라이브러리가 있음.
- 후속 조치: 실제 동작하는 최소 버전(0.0.1)으로 PyPI에 등록해 이름을 확보한다. 빈 패키지로 이름만 선점하는 것은 PEP 541상 회수 대상이 될 수 있다.

**라이선스: Apache-2.0**
- 근거: 특허 조항이 있어 기업 채택에 유리하다. Hibernate도 ORM 7.0부터 LGPL에서 Apache 2.0으로 옮겼고, 이유로 Apache/Jakarta 생태계 등에서의 수용 확대를 들었다.
- 의존성 확인: psycopg(LGPL-3.0-only)는 동적 import 의존이라 Apache-2.0 배포에 문제 없음. anyio(MIT), import-linter(BSD-2), 선택 extra의 SQLAlchemy·Alembic(MIT) 호환.

### 8.2 코어 설계

**로드 선언 문법: `Annotated[Entity, Load(...)]`**
- 결정: 어노테이션에 호출식을 쓰지 않고 `Annotated` 메타데이터로 선언한다. 재사용은 PEP 695 `type` 별칭으로.
- 근거: mypy·pyright 모두 어노테이션 위치의 호출식을 잘못된 타입으로 거부한다. `Annotated`는 FastAPI `Depends`로 이미 익숙한 패턴이다.
- 구현: 데코레이터는 `annotationlib`의 `FORWARDREF` 형식으로 어노테이션을 읽고, 실제 해석은 seal 시점에 한다. Python 3.14부터 어노테이션은 지연 평가가 기본이라, 엔티티 간 순환 참조를 문자열 없이 쓸 수 있다.

**검증 시점: import 시점 → seal 시점**
- 결정: "import 타임이 Python의 컴파일 타임"이라는 초기 구상을 폐기하고, `app.seal()`(앱 기동)과 `platina check`(CI)에서 검증한다.
- 근거: Python 3.15에 명시적 lazy import(PEP 810)가 들어왔고 전역 lazy 모드 플래그도 있다. 이 플래그가 켜지면 모듈 실행 시점이 늦어져 import 부수효과에 기댄 검증을 믿을 수 없다. PEP 649의 지연 어노테이션도 같은 방향이다.

**필드 타입 표면: `Col[T]` 래퍼와 소유자 타입 컬럼**
- 결정:
  - 필드: 엔티티·이벤트·값 객체의 모든 컬럼 필드는 `Col[T]`로 선언한다(`status: Col[OrderStatus] = column(...)`, `Money`의 `amount: Col[Decimal]`).
  - 관계: 관계는 `Rel[T] = many_to_one(...)`(클래스에서는 `RelColumn[Owner, T]`, 인스턴스에서는 `T`)과 `Rel[list[E]] = one_to_many(...)`이고, owned 컬렉션은 `Owned[list[E]] = owns_many(...)`다. 컬렉션은 클래스에서 `Relation[Owner, E]`(읽기와 로드만)와 `OwnedRelation[Owner, E]`(`add` / `remove` / `update`를 더함), 인스턴스에서 `Sequence[E]`다. 관계 연산은 `RelOp[Owner]`(`add`는 `AddOp[Owner]`)이고, 소유자에 대해 불변이며 `Op`가 아니므로, 집합 변경은 이를 타입으로 거부하고 `insert`는 `add`만 받는다(스파이크 0007; [ADR-0010](../adr/0010-writes-beyond-set.md)).
  - 클래스 접근: 클래스 접근은 `Column[Owner, T]`이고, 소유자는 필드를 선언한 클래스다(`Order.status`: `Column[Order, OrderStatus]`). 인스턴스 접근은 `T`. 임베디드 값 안으로의 경로는 `Order.total.path(Money.amount)`(`Column[Order, Decimal]`)다. `Column`의 소유자 파라미터는 공변, 값 파라미터는 불변이며 타입 테스트로 고정한다(ADR-0004).
- 근거: 평범한 어노테이션이면 타입 체커가 클래스 접근(`Order.status`)도 `T`로 본다. 클래스에선 컬럼, 인스턴스에선 `T`로 보이려면 어노테이션 자체가 오버로드된 `__get__`을 가진 디스크립터 타입이어야 한다. SQLAlchemy 2.0의 `Mapped[T]`가 같은 이유로 존재한다. `.to()`, Finder, 프로젝션 키가 모두 이 위에 서 있다. 소유자는 `__get__`의 `owner` 인자에서 오므로, 연산(`Op[Owner]`), 술어, 관계가 자신이 속한 엔티티를 지닌다. 스파이크 0001이 이 모두를 pyright와 mypy에서 확인했다.
- **소유자를 검사하는 곳**:
  - 규칙: 타입으로는 수신자가 소유자를 고정하는 곳만 검사한다 - `order.set(...)`, `Entity.where(...)`, `RowSet.set(...)`, `SetChange.set(...)`, `SetChange.emit_each(...)`, 관계 연산, `Repository[E]`의 Finder, `path`, 로드 경로 `relation.load(...)`(#59)와 `Load.after(...).load(...)`([ADR-0011](../adr/0011-row-set-loads.md)) - 그리고 `insert(entity, *children)`에서도 검사한다. 여기서는 소유자를 여러 인자에서 풀지만 `RelOp`의 불변성 때문에 엔티티가 유일한 해로 남는다(mypy에서는 관계의 클래스 접근에 적어 둔 선언 타입이 여전히 이를 넓힐 수 있다, ADR-0004). 한 호출의 여러 인자에서 소유자를 추론해야 하는 곳은 타입으로 검사하지 않는다: 쿼리(`select`/`join`/`where`)는 서술을 만들 때 검증하고(seal에서도 잡을 수 있는지는 #52), `Profile`, `Load`, `Index`, `Check`, `@invariant(fields=...)`는 seal이 검증한다.
  - 이유: 이유(스파이크 0001, P-A): 한 호출에 두 엔티티의 컬럼을 주면 pyright는 소유자를 합집합 `Order | Item`으로, mypy는 공통 기반 `Entity`로 추론해, 같은 오용이 한 체커에서만 에러가 된다.
- **변성은 추론하지 않고 선언한다**(#9, [스파이크 0009](../spikes/0009-inline-library-parity.md)): `Column`의 소유자 파라미터는 공변, 값 파라미터는 불변이며, 옛 방식의 타입 변수(`# noqa: UP046`)로 쓴다. PEP 695 추론은 존재하는 멤버를 따르는데, `Column`에 값을 받거나 돌려주는 멤버가 없는 동안 두 체커 모두에서 값 파라미터를 공변으로 만들었기 때문이다. `Col[T]`는 불변이고(`__get__` / `__set__`에서 추론), `Id[E]`는 불변으로 선언한다. 타입 테스트가 각 방향을 고정한다(`tests/typing/fail_fields.py`). 선언한 변경 타입과 술어 타입도 같은 규칙을 따른다([ADR-0004](../adr/0004-owner-typed-columns-and-embedded-paths.md) Decision 3): `Op`와 `Pred`는 공변, `RelOp`와 `RowSet`은 불변이다(`tests/typing/fail_entities.py`). 스파이크 0009는 스파이크 0001, 0006, 0007의 스텁을 인라인 타입 모듈로 바꿔 다시 돌렸고, 모든 판정이 같다(type-reviewer가 재현했다).
- **피연산자 마커는 `Expr[O]`다**(#9, 메인테이너 2026-11-30, [스파이크 0011](../spikes/0011-operand-marker-and-add.md)):
  - 규칙: `core/expr`의 클래스 하나로, 소유자에 대해 공변으로 선언하며 `platina`에서 export하지 않는다. `Column`과 `Pred`가 이를 상속한다. 스텁의 `OwnedExpr[O]`는 `Expr[O]`이고, 소유자 없는 `Expr`는 `Expr[object]`다(프로브는 클래스 하나일 때와 둘일 때 같은 판정을 냈다). 소유자 없는 피연산자는 `Expr[object]`다. `Expr[Never]`를 만드는 곳은 없다. 그런 값은 소유자를 고정하는 모든 자리를 통과하기 때문이다. `Expr[O]` 타입의 자리는 `O`의 술어도 받으므로, 그런 자리(`Load(...)`, `Profile(...)`, `Ordering`도 받는 `Index`, `@invariant(fields=...)`, `emit_each(**fields)`, `StepResult.updated()`)는 각각 만들 때 더 좁은 타입을 고른다. AST 노드는 `Node`(예전 이름이 `Expr`였던 기반 클래스)를 상속하고 노드나 `ColumnRef`만 가리키며, 마커는 결코 가리키지 않는다. `column(server_default=...)`는 `Node`를 받는다.
  - 나중에: `Relation` / `RelColumn`이 피연산자인지는 #52에서 정한다. #14는 이 둘을 로드 경로로만 만든다. `Ordering[O]`(`.desc()`, 아래)는 피연산자가 아니다.
- **`.add()`는 타입상 `int`, `float`, `Decimal` 컬럼만 받는다**(#9, 메인테이너 2026-11-30, 스파이크 0011):
  - 타입: self 타입을 붙인 세 오버로드(`self: Column[O, int]` / `float` / `Decimal`) 때문에 `str`, `bool`, enum, `IntEnum`, null 허용, 키, 임베디드 값 전체 컬럼에서 `.add()`는 두 체커 모두에서 타입 에러다. 제약된 타입 변수 하나로 쓰면 두 체커의 판단이 갈렸다. `int`의 `NewType`(`NewType("UserNo", int)`)도 타입과 호출 양쪽에서 거부된다: 숫자의 `NewType`은 받으면서 `bool`과 `IntEnum`은 막는 타입 형태가 없다.
  - 런타임: `Col[int]` 타입의 키와 `version`은 타입을 통과하므로, 호출이 기본 키, 외래 키, 부모 키, `version`, 임베디드 값 전체, null을 허용하는 숫자(NULL + n은 NULL), 그리고 타입이 막지 못한 호출자라면 그 밖의 모든 값 타입도 `UsageError`로 거부한다. 호출은 체커와 같은 방식으로 타입을 읽는다(`Annotated`는 벗기고 `type` 별칭은 풀어낸다). 런타임에는 `.to()`와 `.add()`도 값이 `T`인지 검사하며, 비교가 쓰는 바로 그 검사 하나를 쓴다(아래. #9, 메인테이너 2026-12-01).
- **관계 지정자의 타입은 키 컬럼이 정한다**(#9, 메인테이너 2026-11-30): `owns_many[E](target: Callable[[], Column[E, Any]], /, *, order_by=...)`는 `Owned[list[E]]`를 돌려주고 `one_to_many`는 같은 방식으로 `Rel[list[E]]`를 돌려주므로, 다른 엔티티의 대상이나 `order_by`, 다른 어노테이션 아래의 지정자, 한 행으로 선언한 컬렉션은 두 체커 모두에서 타입 에러다(pyright는 대입을, mypy는 인자를 보고한다). `many_to_one`은 `via`에 대한 오버로드 넷을 갖는다: `Column[Any, Id[T]]`는 `Rel[T]`를, `Column[Any, Id[T] | None]`은 `Rel[T | None]`을 주고, `int` 키(`identity` 키를 쓰는 대상)에서는 `Column[Any, int]` / `Column[Any, int | None]`이 `T`를 어노테이션에서 얻는다(스파이크 0001 L1). `order_by`는 컬럼만 받는다(메인테이너, 2026-12-01). `via`의 소유자는 타입으로 정하지 않는다: 그것이 선언하는 클래스의 `fk`나 `parent_fk` 컬럼인지는 seal이 검사한다(#9 부분 E2, "seal 단계 ①"). 두 체커에서 C2 프로브로 확인했고 메인테이너가 재현했다.
- **관계의 변성은 선언한다**(#9, [ADR-0011](../adr/0011-row-set-loads.md)): `Relation[O, E]`와 `RelColumn[O, T]`는 소유자에 대해 공변, 두 번째 파라미터에 대해 불변이다. `OwnedRelation[O, E]`는 `AddOp` / `RelOp`를 통해 둘 다에 대해 불변이다. `RelOp` / `AddOp`는 불변이다. `Rel[T]`와 `Owned[T]`는 `T`에 대해 불변이다(`Owned`의 `__get__`은 결코 `T`를 돌려주지 않으므로 pyright라면 반공변으로 추론할 것이다). 타입 테스트가 두 체커에서 각각을 고정한다.
- **관계 연산은 객체 동일성으로 동등성과 해시를 정한다**(메인테이너, 2026-11-30): 새 행은 객체 동일성으로 식별되고, 서로 다른 두 새 자식이 값으로는 같을 수 있으며, `identity` 키를 쓰는 새 자식에는 해시가 없다. 코어는 연산끼리 비교하지 않는다. 쓰기는 컬럼으로, 그리고 대상 자식으로 만나므로(#13) `Op`는 구조적 동등성을, `RelOp`는 객체 동일성을 유지하고, 어느 쪽도 결과를 정하지 않는다. 얕은 복사(`copy.copy`)는 같은 자식을 담았지만 원래 것과 같지 않은 두 번째 연산이다. `deepcopy`와 `pickle`은 자식 엔티티를 복사하므로 `UsageError`다(메인테이너, 2026-11-30). 연산의 복사본은 같은 자식에 대한 또 하나의 쓰기이므로 `ConflictingWrites`다(#13).
- **클래스 접근 객체는 pickle하지 않는다**(메인테이너, 2026-12-01): `Column`(경로 컬럼 포함), `Relation`, `OwnedRelation`, `RelColumn`의 `pickle.dumps`는 `dumps` 시점의 `UsageError`이고, 힌트는 클래스에서 다시 읽으라고(`Order.number`, `Order.total.path(Money.amount)`, `Order.items`) 말한다. 소유하지 않는 관계는 연산을 만들지 않고, 소유 관계의 연산은 자식 엔티티를 담아 역시 pickle되지 않는다. 컬럼이라면 직렬화할 것은 그것이 만드는 연산이고, `Op`(경로의 `Op` 포함)은 pickle 왕복 뒤에도 같다. `copy`와 `deepcopy`는 여전히 같은 객체를 돌려준다. 나중에 허용으로 바꾸는 것은 호환되지만 그 반대는 아니다.
- **비교 피연산자**(#51, [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md)):
  - 규칙: 컬럼과 비교하는 값은 정확히 `T`이고 숫자 확장(widening)은 없다 - `Order.total.path(Money.amount) >= 0`은 타입 에러이고 §4.2는 `>= Decimal(0)`으로 쓴다(`float` 컬럼에는 타이핑 명세의 `int`에서 `float`로의 승격이 그대로 적용된다). 두 컬럼은 값 타입이 같을 때 `Column` 비교 연산자의 오버로드를 통해 직접 비교되며, null 허용 여부만 다른 경우(`T` 대 `T | None`)는 허용한다. 결과는 두 소유자에 대한 술어다: `Column[O, T] == Column[O2, T]`는 `Pred[O | O2]`이므로, 수신자가 소유자를 고정하는 곳(`Order.where(...)`)은 다른 엔티티의 컬럼을 언급하는 술어를 여전히 거부한다. 두 엔티티가 범위에 있는 곳에서는 쿼리 서술이나 seal이 소유자를 검사한다(ADR-0004 Decision 4). 그곳에서 두 소유자에 대한 술어를 받는 파라미터 타입은 미결이다(쿼리는 #52. 스파이크의 스텁에서 `Load.when`의 `match`는 `Pred[object]`를 받는다).
  - 타입: 이 거부는 `Pred`가 소유자에 대해 공변이라는 데 기댄다: `Column`처럼, 그 변성은 `Pred`를 작성할 때 선언하고 타입 테스트로 고정한다(스파이크 0006 O1). 값 형태와 컬럼 형태는 별개의 오버로드다. 체커들의 판단이 갈리는 형태인 `T | Column[O, T]`를 받는 파라미터는 없다(스파이크 0001).
- **#9에서 정한 비교**(메인테이너, 2026-11-26. 스파이크 0006이 찾은 빈틈에서 출발한 [스파이크 0008](../spikes/0008-null-comparison-shapes.md)). 타입이 비교를 거부할 수 없는 곳에서는 연산자가 런타임에 거부한다:
  - **null 검사는 명시적이다.** `col == None`과 `col != None`은 거부하고, null 검사는 `Order.paid_at.is_null()`과 `.is_not_null()`이다.
    - 이유: 값이 `None`일 때만 `IS NULL`로 바뀌는 `==`는 값에 따라 의미가 바뀐다.
    - 타입: `is_null()`은 null을 허용하는 컬럼에만 있다: self 타입 `Column[O, U | None]` 때문에 null을 허용하지 않는 컬럼에서는 두 체커 모두에서 타입 에러다(pyright `reportAttributeAccessIssue`, mypy `misc`). 타입이 `None`인 피연산자와의 `==` / `!=`는 술어가 아닌 타입(`UseIsNull`. 체커 메시지에 나타나므로 고치는 방법을 따라 이름을 붙였고, `platina`에서 export하지 않는다)을 내므로, 술어가 필요한 모든 곳이 두 체커 모두에서 이를 거부한다. 비교 자체를 두 체커 모두에서 에러로 만드는 형태는 없다 - 맞는 오버로드가 없으면 둘 다 `bool`로 떨어지고, `@deprecated` 오버로드는 mypy에서 따로 켜야 하는 `deprecated` 코드가 필요하다.
    - 런타임: 런타임에는 연산자가 `UsageError`를 낸다: null을 허용하는 컬럼에서는 `is_null()` / `is_not_null()`을 알려 주고, `is_null()`이 없는 null을 허용하지 않는 컬럼에서는 그 컬럼이 결코 NULL이 아니라고 말한다(메인테이너, 2026-12-01). `None == col`(Python이 컬럼의 반사된 `__eq__`를 호출한다), 옵셔널 변수를 거쳐 들어온 `None`, `None`을 받은 `in_`도 마찬가지다.
    - 나중에: null 검사를 `IS NULL` / `IS NOT NULL`로 컴파일하는 일은 #16에서 한다.
  - **`None`과의 순서 비교**(`Order.guest_id >= None`, SQL에서 결코 참이 될 수 없다)는 연산자에서 `UsageError`다. null을 허용하지 않는 컬럼에서는 이미 두 체커 모두에서 연산자 에러이고, null을 허용하는 컬럼에서는 둘 다 `Pred`로 타입을 붙인다. 이를 타입으로 거부하려면 null을 허용하는 컬럼에 두 번째 클래스 접근 타입이 필요하고, 시험해 본 다른 형태들은 옵셔널 타입의 피연산자에서 체커들의 판단을 갈라 놓았다(스파이크 0008).
  - **enum 컬럼에는 순서 비교가 없다**(Phase 1a. `IntEnum`과 `StrEnum` 포함, `Order.paid_with >= PaymentMethod.POINT`는 `UsageError`): SQL의 순서는 `enum_as`에 따라 달라지고 - `StrEnum`은 값 순서로, PostgreSQL 네이티브 enum은 선언 순서로 정렬한다 - Python의 평범한 `Enum`에는 순서가 없다. `==`, `!=`, `in_`은 남는다. 나중에 허용해도 하위 호환이 깨지지 않는다.
  - **임베디드 값 컬럼에는 비교가 없다**: `Order.total >= Money(...)`, `Order.total == Money(...)`, `Wallet.balance < Order.total`은 `UsageError`이고, 값의 일부는 그 경로로 비교한다(`Order.total.path(Money.amount) >= Decimal(0)`). 그 컬럼은 SQL 컬럼 여러 개에 걸치고, 행 비교는 값 클래스의 필드 순서로 정렬하게 된다. 로드한 두 값을 Python에서 비교하는 것(`wallet.balance < order.total`, §4.5)은 평범한 `bool`로 남는다.
  - **enum 순서 비교와 임베디드 비교는 런타임에만 거부한다**(메인테이너, 2026-11-30). 컬럼 타입으로는 구별할 수단이 없다: enum이나 `@value`로 한정한 self 타입은 체커들의 판단을 갈라 놓았다. mypy가 그 자리에서는 한정을 강제하지 않기 때문이다(스파이크 0008 V-E). 피연산자를 기준으로 삼은 첫 번째 오버로드(순서 연산자에는 `other: Enum`, 여섯 연산자 모두에는 `other: DataclassInstance`)는 enum 멤버나 값 객체와의 비교를 두 체커 모두에서 술어가 아닌 타입으로 만들겠지만(스파이크 0008 V-F), 채택하지 않는다: 라이브러리 안에 `overload-overlap` 억제가 열 개 필요하고, `IntEnum` / `StrEnum` 멤버와 순서 비교한 `int` / `str` 컬럼까지 거부하며, 컬럼과 컬럼의 비교(`Wallet.balance < Order.total`, enum 컬럼 대 enum 컬럼)는 여전히 런타임에 맡긴다.
  - **거부가 일어나는 시점.** 연산자는 술어를 만들 때 `UsageError`를 내므로, 트레이스백은 비교 자체를 가리킨다. `Check`, `Index`, `@invariant(fields=...)` 람다는 seal이 어노테이션을 해석한 뒤에 평가한다: seal은 람다가 내는 모든 `Exception`을 잡아(`KeyboardInterrupt` 같은 `BaseException`은 그대로 전파된다) 엔티티, 선언, 원래 예외의 타입, 람다의 파일과 줄을 알려 주는 `SealError`를 내고, 원래 예외를 `__cause__`로 둔다(메인테이너, 2026-12-01).
  - **필드의 타입이 필요한 검사**(enum 컬럼을 다른 enum 컬럼과 순서 비교, 타입이 틀린 값)는 연산자에서 그 필드의 어노테이션을 필요할 때 `annotationlib`의 `FORWARDREF` 형식으로 해석한다(메인테이너, 2026-11-30).
    - 방법: Python은 클래스의 어노테이션을 함께 평가하므로, 소유자의 어노테이션을 읽고 그중에서 그 필드의 것을 꺼낸다. 다른 필드의 어노테이션에 없는 이름이 있는 것은 상관없지만, 그 밖의 오류는 거기서 드러난다.
    - 런타임: 값 타입 자체가 아직 정의되지 않았으면(`Later`가 생기기 전의 `Col[Later | None]`은 전방 참조 하나로 읽힌다. `User`가 생기기 전의 `Col[Id[User]]`는 `Id`를 유지하므로 정의된 것이다, [스파이크 0009](../spikes/0009-inline-library-parity.md)) 연산자는 곧바로 `UsageError`를 내고, 타입을 먼저 정의하거나 비교를 seal이 평가하는 람다로 옮기라는 힌트를 준다. 검사를 seal이나 컴파일로 미루는 일은 없다. 아무것도 캐시하지 않으므로, 나중의 호출은 그사이에 정의된 이름을 본다.
    - 고정한 테스트: 실제 디스크립터에 대한 단위 테스트가 이를 고정한다(`tests/unit/core/model/test_declared_type.py`).
  - **술어에는 진릿값이 없다.** `bool(pred)`는 `UsageError`를 내므로, `if Order.status == s:`, `pred1 and pred2`, 연쇄 비교(`Decimal(0) < Order.amount < Decimal(10)`. 두 체커 모두 `Pred`로 타입을 붙인다)는 다른 뜻이 되는 대신 곧바로 실패한다. `Pred.__bool__`의 타입은 `-> bool`이다. `-> Never`는 채택하지 않았다(메인테이너, 2026-12-01): 그러면 pyright는 `if p:`, `not p`, `assert p`를 거부하지만(`reportGeneralTypeIssues`), mypy는 `warn_unreachable`(`--strict`에 들어 있지 않다) 없이는 아무것도 보고하지 않고 그 뒤의 코드를 검사하지 않는다.
  - **컬럼에도 진릿값이 없다**(메인테이너, 2026-12-01): `Column.__bool__`은 `UsageError`를 내므로, `if Order.active:`와 `not Order.active`(전에는 항상 참 / 항상 거짓이었다)는 곧바로 실패한다. 힌트는 원인에 따라 다르다: `not Order.active`는 `Order.active == False`이고, 분기에 쓸 값은 인스턴스에서 읽는다(`order.active`).
  - **런타임 값 검사는 하나다**(메인테이너, 2026-12-01)
    - 규칙: 타입 매핑(아래)에 행이 없는 타입의 컬럼에는 어떤 연산도 할 수 없다. 비교, `in_`, `is_null()` / `is_not_null()`, `.to()`(`.to(None)`도), `.add()`가 모두 `UsageError`다. 다른 컬럼에서는 각 값을 매핑이 주는 값 클래스에 대해 검사한다. `.to(None)`은 nullable 컬럼에서만 유효하고, 비교는 `None`을 null 검사로 보낸다. `Node`, `Op`, `ColumnRef`, 관계, 엔티티는 `T`가 아니다.
    - 이유: 표가 둘이 아니라 하나이므로(#9 부분 E1), seal이 받아들이는 타입은 연산자가 검사할 수 있는 타입이다. 각 행은 [스파이크 0012](../spikes/0012-column-type-mapping.md)에 근거한다: 숫자 컬럼에 대한 `bool`은 데이터베이스에서야 실패하고, `date` 컬럼에 대한 `datetime`은 잘못 일치하거나 잘못 저장된다. `float` 컬럼에 대한 2^53보다 큰 `int`는 조용히 반올림된다(받아들임).
    - 고정한 테스트: `tests/unit/core/model/test_column_values.py`, `tests/unit/core/schema/test_mapping.py`, `test_mapping_laws.py`.
  - **`datetime`은 `timestamptz`이고, 그 값은 aware다**(메인테이너, 2026-12-01)
    - 규칙: `datetime` 필드는 `timestamptz`로 매핑된다. 값 검사는 aware `datetime`, 곧 `utcoffset()`이 `None`이 아닌 것만 받는다. Phase 1a에는 naive 값을 위한 컬럼 타입이 없다(#88).
    - 이유: `timestamptz`에 넣은 naive 값은 세션의 `TimeZone`으로 읽히므로, 같은 코드가 세션마다 다른 시각을 저장한다. `timestamp`에 넣은 aware 값은 세션의 시간대로 변환된다. 둘에 걸친 비교는 세션마다 다르게 일치하고, 에러도 나지 않는다(스파이크 0012).
    - 런타임: naive 값을 쓴 `==`, `.to()`, `in_`은 aware 값을 알려 주는 힌트를 단 `UsageError`다.
    - 로드(#103): 로드한 `datetime`은 UTC다. 그래서 스냅샷의 `.date()`와 `.isoformat()`이 서버 설정에 따라 달라지지 않는다.
  - **값의 표기를 바꾸는 세션 설정은 드라이버가 고정한다**(#103): `TimeZone`(`UTC`), `DateStyle`, `IntervalStyle`, `bytea_output`, `extra_float_digits`, `client_encoding`, `array_nulls`를 새 연결마다 한 번 설정한다. 서버, 데이터베이스, 롤이 이것들을 다르게 정해 둘 수 있고 psycopg는 값을 텍스트로 읽기 때문이다. `extra_float_digits=0`이면 `float`가 에러 없이 자릿수를 잃고, 다른 시간대에서는 달력 끝에 가까운 시각이 로드되지 않으며, 다른 `DateStyle`은 아예 로드되지 않고, `array_nulls`가 꺼져 있으면 `None`이 `NULL`이라는 텍스트로 저장된다. 따라서 직접 쓴 SQL(`raw`, 트리거)에서도 세션 시간대는 `UTC`이고, 그 안에서 이 설정들을 `SET`하면 안 된다. 연결이 그 값을 다음 실행까지 가지고 가기 때문이다.
  - **드라이버가 담지 못하는 값**(#103): `date`나 `timestamptz` 컬럼에 저장된 `infinity`, 9999년을 넘는 값, 기원전 값은 다른 프로그램만 쓸 수 있으며, 실행이 그것을 로드하면 `DatabaseError`다. 저장하거나 다시 로드할 수 없는 값은 값 검사가 거부한다. UTC로 1년에서 9999년 사이에 들지 않는 `datetime`, NUL이나 짝 없는 서로게이트가 든 텍스트, `float`의 범위를 넘는 `int`다. PostgreSQL이 에러 없이 바꾸는 값은 셋이다. `Decimal("sNaN")`은 `NaN`으로, `Decimal("-0")`은 `0`으로 저장되고(`numeric`에는 각각 하나뿐이다), `varchar(n)`은 길이를 넘는 공백을 버린다. 표의 어느 행에도 psycopg의 사용자 정의 어댑터는 필요 없다. `tests/integration/engine/test_type_mapping.py`가 행마다 쓰고 로드한다.
  - **enum 컬럼은 멤버의 값을 저장한다**(메인테이너, 2026-12-01)
    - 규칙: `enum_as`의 기본값은 `"text"`이고 각 멤버의 값을 저장하므로, 모든 멤버 값이 `str`이어야 한다. `IntEnum`과 `int` 값을 가진 평범한 `Enum`에는 행이 없으므로, 연산자가 그런 컬럼을 거부하고 seal도 거부한다(#9 부분 E2). `enum_as="native"`에는 마이그레이션이 만들고 늘려 갈 타입이 필요한데, Alembic은 추가된 컬럼이나 멤버에 대해 그 일을 하지 않으므로(#70) 그때까지 seal이 거부한다. `int` 컬럼에 주는 `IntEnum` 멤버는 그대로 값이다(D 부분).
    - 이유: psycopg의 기본 덤퍼는 평범한 `Enum` 멤버의 값이 아니라 이름을 보낸다(스파이크 0012). 그래서 컴파일러가 값을 바인딩하고, 스냅샷을 만드는 쪽이 멤버를 찾는다. `text` 컬럼의 결과에는 enum 정보가 없으므로 드라이버는 할 수 없는 일이다(#103). 저장된 text가 어느 멤버의 값도 아니면 필드 이름을 담은 `DatabaseError`다.
    - 런타임: 힌트가 원인을 말한다. enum 컬럼은 멤버의 값을 저장하므로 `StrEnum`을 쓰거나, 컬럼을 값의 타입(`Col[int]`)으로 선언하라는 것이다.
  - **Phase 1a에는 `Literal[...]`과 제네릭 타입의 컬럼 타입이 없다**(메인테이너, 2026-12-01)
    - 규칙: `Literal[...]`, 제네릭 별칭(`list[str]`), `object`, `Any`, `X | None`이 아닌 union에는 행이 없다. 닫힌 값 집합은 `Enum`이다(한 가지 방법). 나중에 그중 하나를 허용하는 것은 호환된다.
    - 이유: `CHECK`를 단 text로서의 `Literal`과 `text[]`나 `jsonb`로서의 `list[str]`은 데이터베이스에서 동작하지만(스파이크 0012), 각각 고유한 규칙이 필요하다(멤버십에서의 `True == 1`, `Jsonb` 래핑). Phase 1a에는 어느 것도 필요하지 않다.

  - **검사 순서**(메인테이너, 2026-12-01): 컬럼의 종류(`@value`나 `@event`의 필드, 임베디드 값 전체, enum 순서 비교. 컬럼과 컬럼의 비교라면 양쪽 모두), 그다음 `None`, 그다음 컬럼이 아닌 피연산자, 그다음 값 타입. `Order.total == None`은 null 검사가 아니라 임베디드 값을 알려 준다.
  - **`in_(value, *values)`**(메인테이너, 2026-12-01): 타입상 값을 하나 이상 받으므로(`in_()`은 두 체커 모두에서 타입 에러다, pyright `reportCallIssue`, mypy `call-arg`) 리스트는 별표로 풀어 넘기고 - `in_(*skus)`는 두 체커 모두에서 타입 검사를 통과한다 - 문자열은 값 하나다. `Iterable[T]`는 채택하지 않았다: 두 체커 모두 `in_("abc")`를 받아들이는데, 그러면 문자열이 글자들로 쪼개진다. 런타임에 비어 있는 언팩은 항상 거짓인 술어다(빈 배열을 바인딩한다, §10.6. 컴파일은 #16에서 한다). 값마다 값 검사를 거치고, 그 가운데 `None`이나 피연산자가 있으면 `UsageError`다.
  - **런타임의 컬럼 대 컬럼**: 두 선언 타입의 런타임 클래스가 `None`을 뺀 뒤 같은 클래스여야 한다 - 컬럼 사이에는 승격이 없다. 서로 다른 엔티티의 두 `Id[...]` 컬럼은 거기서 둘 다 `UUID`다: 타입은 그 비교를 거부하고 런타임은 받아들인다(받아들인 남은 빈틈, 메인테이너, 2026-12-01. 저장된 키에는 엔티티 검사가 없다, D3).
  - 타입이 틀린 값과의 `==`, `!=`는 두 체커 모두에게 `bool`이다. 체커는 값의 반사된(reflected) `__eq__`(typeshed: `(object) -> bool`)로 떨어진다. 이 실수는 술어가 필요한 곳(`Order.where`, `Check`, `Load.when`, `select(...).where`)에서만 보고된다. 런타임에는 `Column.__eq__`가 먼저 호출되며, `T`가 아닌 값에는 `UsageError`를 내고 `NotImplemented`를 돌려주는 일은 없다.
  - **Phase 1a에는 null을 허용하는 임베디드 값이 없다**: `total: Col[Money | None] = embedded(...)`는 `SealError`다(메인테이너, 2026-11-30). 그래서 임베디드 값의 `is_null()`과 null을 허용하는 임베디드 값을 거치는 경로(null을 허용하지 않는 타입이 붙는다, 스파이크 0008)는 생기지 않는다.
  - **`bool` 컬럼에 대한 술어는 `==`로 쓴다**(메인테이너, 2026-12-01): `Order.active == True`, `Order.active == flag`, `Order.active == False`. `.is_true()`는 없고, 맨 컬럼을 술어로 쓰지도 않는다. ruff의 E712(기본 규칙 집합에 들어 있다)는 `== True` / `== False`를 지적하고, `Order.where(Order.active == True)`를 `Order.where(Order.active)`로(두 체커 모두에서 타입 에러), `Order.active == False`를 `not Order.active`로(평범한 `bool`이며, 컬럼에 진릿값이 없으므로 이제 `UsageError`다) 고쳐 쓰는 unsafe fix를 제안한다. 예전 메시지가 제안하던 `is True`는 `bool`이어서, 술어가 필요한 모든 곳이 이를 거부한다. 그래서 사용자 코드에는 `# noqa: E712`나 ruff의 `per-file-ignores`에 E712 항목이 필요하다(ruff 0.17, 측정했다).
  - **숫자 타입이 다른 컬럼끼리의 비교**(`Decimal` 대 `int`)에는 명시적 캐스트가 필요하다. #89로 미룬다(#9, 결정 5): 캐스트를 설계하기 전까지는 타입 에러다.
- 대가: 어노테이션이 길어지고, `Column`을 쓰는 곳마다 타입 파라미터가 둘이며, 값 객체가 `Col[...]` 필드를 선언하고, 값 객체 일부의 증감은 경로를 거친다(`Wallet.balance.path(Money.amount).add(n)`). `Order.total.amount`는 제네릭 컬럼으로 타입을 붙일 수 없다.

**타입 매핑**(메인테이너, 2026-12-01. `platina.core.schema.mapping`). 컬럼 종류는 방언에 중립적이고, 방언이 그것을 표기한다(#16, #25). null 허용 여부는 어노테이션의 `| None`이며, 종류가 아니다.

| 선언한 `T` | 받는 값 | 컬럼 |
|---|---|---|
| `int` | `int`와 `bool`을 뺀 그 서브클래스(`IntEnum` 멤버는 받는다) | `bigint` |
| `float` | `float`, 그리고 `bool`이 아닌 `int`(타이핑 명세의 승격) | `double precision` |
| `Decimal` | `Decimal` | `numeric`, 정밀도와 스케일 없음 |
| `bool` | `bool` | `boolean` |
| `str` | `str`과 그 서브클래스(`StrEnum` 멤버는 받는다) | `text`; `column(length=n)`이면 `varchar(n)` |
| `date` | 정확히 `date`. `datetime`은 받지 않는다 | `date` |
| `datetime` | aware `datetime` | `timestamptz` |
| `uuid.UUID`, `Id[E]` | `uuid.UUID`: 키는 평범한 `UUID`로 저장한다(D3) | `uuid` |
| 멤버 값이 모두 `str`인 `Enum` | 그 멤버 | 값을 저장하는 text; `enum_as="native"`이면 네이티브 |
| `@value` 클래스 | 그 인스턴스(`.to(Money(...))`. 임베디드 값은 결코 비교하지 않는다) | 필드마다 컬럼 하나, 접두사를 붙인다 |
| 그 밖의 타입(`Literal[...]`, `list[str]`, `object`, `Any`, `time`, `bytes`, 평범한 클래스, 멤버가 없거나 `str`이 아닌 멤버 값을 가진 `Enum`(`IntEnum`, 값이 `int`인 일반 `Enum`), `X \| None`이 아닌 union) | 없음: Phase 1a에는 그 컬럼 타입이 없다고 말하는 `UsageError` | 없음 |

**타입 체커가 막지 못하는 것**

| 형태 | 원문의 분류 | pyright | mypy | 막는 곳 | 고정한 테스트 | 이슈 |
|---|---|---|---|---|---|---|
| `.add()`; `Col[int]` 타입의 키와 `version` | 규칙 | 통과 | 통과 | 호출 | - | - |
| `int` 키에서 `many_to_one`은 다른 엔티티로 가는 키, 키가 아닌 `int` 컬럼, `Rel[Counter \| None]`로 선언한 null을 허용하지 않는 키 | 빈틈 | 통과 | 통과 | seal | `tests/typing/pass_relations.py`, `tests/unit/core/model/test_seal_relations.py` | - |
| `many_to_one`; `Rel[list[Counter]]` 아래 | 빈틈 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_relations.py` | - |
| `Owned[list[object]]`, `Owned[list[Item \| Payment]]`, `Rel[list[Entity]] = one_to_many(...)` | 빈틈 | 통과 | 통과 | 클래스 생성; seal | `pass_relations.py`, `test_seal_relations.py` | - |
| `Order.wide.add(payment)`; 대상의 소유자보다 넓은 자식 어노테이션 | 빈틈 | 통과 | 통과 | 클래스 생성 | `pass_relations.py` | - |
| `list` 없는 `Owned[Item]` | 빈틈 | 멤버를 쓰기 전까지 아무것도 보고하지 않고 | 모든 접근을 보고한다 | 클래스 생성 | - | - |
| `Order.guest_id >= None`; null을 허용하는 컬럼에서는 | 규칙 | 통과 | 통과 | 호출 | - | - |
| `Order.paid_with >= PaymentMethod.POINT` | 규칙 | 통과 | 통과 | 호출 | - | - |
| `Order.total >= Money(...)`, `Order.total == Money(...)`, `Wallet.balance < Order.total` | 규칙 | 통과 | 통과 | 호출 | - | - |
| `if Order.status == s:`, `pred1 and pred2`, 연쇄 비교(`Decimal(0) < Order.amount < Decimal(10)`. 두 체커 모두 `Pred`로 타입을 붙인다) | 규칙 | 통과 | 통과 | 호출 | - | - |
| 서로 다른 엔티티의 두 `Id[...]` 컬럼 | 빈틈 | 거부 | 거부 | 막지 않음 | - | - |
| 타입이 틀린 값과의 `==`, `!=` | 규칙 | 술어가 필요한 곳(`Order.where`, `Check`, `Load.when`, `select(...).where`)에서만 보고된다 | 술어가 필요한 곳(`Order.where`, `Check`, `Load.when`, `select(...).where`)에서만 보고된다 | 호출 | - | - |
| set 안의 컬럼(`{Order.amount}`) | 빈틈 | 거부; `reportUnhashable` | 통과 | `Column`은 런타임에 해시할 수 없고 | - | - |
| `@value`나 `@event`의 필드에 대한 비교(`Money.amount >= x`) | 빈틈 | 술어가 필요한 모든 곳에서 거부 | 술어가 필요한 모든 곳에서 거부 | 호출 | `tests/typing/pass_comparisons.py` | - |
| null을 허용하지 않는 컬럼과 비교한 옵셔널 타입의 값(`Order.number == s`, `s: str \| None`) | 빈틈 | 통과 | 거부; 술어가 필요한 곳에서 | 호출 | - | - |
| 잘못된 타입의 멤버를 포함한 union 타입의 값(`Order.amount == v`, `v: Decimal \| int`) | 빈틈 | `Pred[Order] \| bool`; 술어가 필요한 곳에서는 둘 다 거부한다 | `bool`; 술어가 필요한 곳에서는 둘 다 거부한다 | 호출 | - | - |
| `Col[object]` 컬럼의 `is_null()` | 빈틈 | 거부 | 통과 | 호출; seal | `tests/unit/core/model/test_column_null.py` | #9의 타입 매핑; #88 |
| `identity` 키를 쓰는 엔티티의 `Counter.ref(7)`: 매개변수가 `UUID`라 올바른 코드에 `cast`가 필요하다 | 빈틈 | 거부 | 거부 | 막지 않는다: 올바른 코드다 | `tests/typing/fail_repositories.py`, `tests/unit/core/model/test_entity_ref.py` | #11 |
| null을 허용하는 컬럼의 Finder를 `None`으로 호출(`orders.by_note(None)`) | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| `Finder(Money.amount)`(`@value`나 `@event`의 필드)와 `Finder(Order.total)`(임베디드 값 전체) | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| 다른 리포지토리의 서브클래스이거나, 제네릭 베이스이거나, `type` 별칭으로 엔티티를 지정한 리포지토리 | 빈틈 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_repositories.py`, `tests/unit/core/model/test_repository.py` | - |
| 리포지토리 인스턴스에 Finder 대입(`orders.by_number = Finder(...)`) | 빈틈 | 통과 | 거부 | 막지 않는다 | - | - |
| `Order.ref(user.id)` | 빈틈 | 통과 | 통과 | - | `tests/typing/pass_entities.py` | - |
| 엔티티의 서브클래스(`class SubOrder(Order, table="sub_orders")`) | 빈틈 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_entities.py` | - |
| 이벤트 필드의 필드 지정자(`note: Col[str] = column()`) | 빈틈 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_events.py` | - |
| 괄호 없는 `@event` | 빈틈 | 통과 | 거부 | 클래스 생성 | - | - |
| `Order.total.path(Money.amount).to(x)` | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_operations.py` | #33 |
| `@value`나 `@event`의 필드에 대한 `Money.amount.to(x)`와 `.add(n)` | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_operations.py` | - |
| 임베디드가 아닌 값 타입 필드(이벤트의 `Col[Money]`)의 `path()`, null을 허용하는 임베디드 값(그 선언은 어차피 `SealError`다)의 `path()`, 값 안의 값으로 가는 경로에 다시 부른 `path()`(`Nest.outer.path(Outer.inner).path(Money.amount)`) | 빈틈 | 통과 | 통과 | 호출; seal | `tests/typing/pass_operations.py`, `tests/unit/core/model/test_seal_values_events.py` | - |
| 클래스보다 나중에 정의되는 제네릭의 인자(`Col[Box["Later"]]`)나 `type` 별칭(`type A = Annotated["Later", 7]`) 안의 따옴표 | 빈틈 | - | - | seal | `tests/unit/core/model/test_seal_annotations.py` | - |
| `dataclasses.replace(op, ...)` | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_operations.py` | - |
| `copy.replace(op, ...)` | 빈틈 | 거부 | 통과 | 호출 | - | - |
| `int`, `float`, `Decimal` 컬럼에 대한 `bool`(`Product.stock.add(True)`, `.to(True)`, `== True`) | 규칙 | 통과 | 통과 | 호출 | - | - |
| `datetime` 컬럼에 대한 naive `datetime`(`== datetime(2026, 1, 1)`, `.to(...)`, `in_(...)`) | 규칙 | 통과 | 통과 | 호출 | `tests/unit/core/model/test_column_values.py` | - |
| 컬럼 타입이 없는 타입의 컬럼(`Col[time]`, `Col[bytes]`, 평범한 클래스)을 연산자에 쓴 것 | 규칙 | 통과 | 통과 | 호출; seal | `tests/unit/core/model/test_column_values.py`, `test_seal_fields.py` | #88 |
| `column(length=0)`, `length=True`, 그리고 1에서 10485760 밖의 모든 `length=` | 규칙 | 통과 | 통과 | seal | `tests/unit/core/model/test_seal_fields.py` | - |
| 한 엔티티의 `version_column()` 필드 두 개 | 빈틈 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_entities.py`, `tests/unit/core/model/test_entity_declaration.py` | - |
| `Col[Id[Money]]`(`@value`)와 `Col[Id[int]]`: `Id`에 bound가 없다 | 빈틈 | 통과 | 통과 | seal | `tests/typing/pass_entities.py`, `tests/unit/core/model/test_seal_fields.py` | - |
| 다른 엔티티의 컬럼을 이름으로 드는 `Index`, `Check`, `@invariant(fields=...)` | 빈틈 | 통과 | 통과 | seal | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_seal_constraints.py` | - |
| 모듈 수준 함수에 붙인 `@invariant` | 빈틈 | 통과 | 통과 | - (효과 없음) | `tests/unit/core/model/test_constraints.py` | - |
| `@value` / `@event`의 필드와 임베디드 값 전체에 대한 `.desc()` | 규칙 | 통과 | 통과 | 호출 | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_column_desc.py` | - |
| 엔티티의 `@invariant` 메서드 위에 붙인 `@staticmethod` / `@classmethod` | 규칙 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| `@value` / `@event`의 `Meta`나 `@invariant` 메서드 | 규칙 | 통과 | 통과 | 데코레이트할 때 | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| 잘못된 모양의 `Meta`(리스트인 `indexes`, 뒤의 쉼표가 빠진 `Index(...)`, 베이스 클래스) | 규칙 | 통과 | 통과 | 클래스 생성 | `tests/typing/pass_constraints.py`, `tests/unit/core/model/test_entity_meta.py` | - |
| `dataclasses.replace(ordering, ...)` | 빈틈 | 통과 | 통과 | 호출(`TypeError`) | `tests/typing/pass_constraints.py`, `tests/unit/core/expr/test_ordering.py` | - |
| `copy.replace(ordering, ...)` | 빈틈 | 거부 | 통과 | 호출(`TypeError`) | `tests/unit/core/expr/test_ordering.py` | - |
| `del m.amount` | 빈틈 | 거부 | 통과 | 호출 | - | - |
| 클래스 접근에 대입하는 것(`Money.amount = ...`) | 빈틈 | 거부 | 거부 | 막지 않음 | - | - |
| `parent_fk` 컬럼에 대한 `.to()` | 규칙 | 통과 | 통과 | 호출 | - | - |
| 이벤트가 아닌 것의 `emit(...)`, 이벤트 클래스 자체도 포함 | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_changes.py`, `tests/unit/core/changes/test_writes.py` | - |
| 값, 이벤트, owned 자식의 `insert(...)` | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_changes.py`, `test_writes.py` | - |
| 엔티티가 아닌 값의 `chain(...)`, 이 chain의 뷰가 아닌 것의 `c.original(...)` | 빈틈 | 통과 | 통과 | 호출 | `tests/typing/pass_changes.py`, `tests/unit/core/changes/test_chain.py` | - |
| 블록 안에서 뷰의 `.set`, `.delete()`, `insert`, 그리고 블록이 끝난 뒤의 `c.run(...)` | 규칙 | 통과 | 통과 | 호출 | `tests/typing/pass_changes.py`, `test_chain.py` | - |

**남은 빈틈**
- 관계 지정자의 남은 빈틈, 받아들임(메인테이너, 2026-11-30):
  - `int` 키에서 `many_to_one`은 다른 엔티티로 가는 키, 키가 아닌 `int` 컬럼, `Rel[Counter | None]`로 선언한 null을 허용하지 않는 키로도 타입 검사를 통과하고 - 이것들은 seal이 검사한다(#9 부분 E2) - `Rel[list[Counter]]` 아래에서도 통과하는데, 이것은 클래스를 만들 때 `UsageError`다(§4.2). `tests/typing/pass_relations.py`가 이것들을 통과하는 경우로 고정한다.
  - 대상의 소유자보다 넓은 자식 어노테이션도 타입 검사를 통과한다. `Column`이 소유자에 대해 공변이라 `owns_many` / `one_to_many`의 `E`는 하한일 뿐이기 때문이다: `Owned[list[object]]`, `Owned[list[Item | Payment]]`, `Rel[list[Entity]] = one_to_many(...)`는 두 체커를 통과하고, 그런 관계의 `Order.wide.add(payment)`도 통과한다(메인테이너, 2026-11-30). 클래스를 만들 때 이 형태들(union, 엔티티가 아닌 클래스, `Entity` 자신, §4.2)을 거부하고, 자식 클래스가 `target` / `order_by`의 소유자와 정확히 같은지는 seal이 검사한다. 이 검사는 클래스보다 나중에 정의되는 이름도 덮는다(#9 부분 E2). `pass_relations.py`가 이것들을 통과하는 경우로 고정한다.
  - `list` 없는 `Owned[Item]`은 타입으로 고정하지 않는다: pyright는 멤버를 쓰기 전까지 아무것도 보고하지 않고 mypy는 모든 접근을 보고한다. 클래스 생성이 이를 거부한다.
- **#9에서 정한 비교**에서:
  - 남은 빈틈, 받아들임(메인테이너, 2026-11-30):
    - set 안의 컬럼(`{Order.amount}`)은 pyright가 거부하고(`reportUnhashable`) mypy가 받아들이며, `Hashable`을 기대하는 곳에 준 컬럼은 둘 다 거부한다: `Column`은 런타임에 해시할 수 없고, 이를 `__hash__: None = None`으로 쓴다(메인테이너, 2026-12-01) - 스파이크 0008의 `__hash__ = None  # type: ignore[assignment]`로는 pyright에 `object`의 해시가 남아 두 체커 모두 set을 받아들인다(측정했다).
    - `@value`나 `@event`의 필드에 대한 비교(`Money.amount >= x`)는 두 체커 모두에게 `Pred[Money]`이고, 술어가 필요한 모든 곳에서 거부되며, 그런 필드의 `.to()` / `.add()`처럼 연산자에서 `UsageError`다(`tests/typing/pass_comparisons.py`가 이를 통과하는 경우로 고정한다).
    - null을 허용하지 않는 컬럼과 비교한 옵셔널 타입의 값(`Order.number == s`, `s: str | None`)은 술어가 필요한 곳에서 pyright가 받아들이고 mypy가 거부하며(스파이크 0008 N10e/f), `None` 값은 런타임에 잡힌다.
    - 마찬가지로 잘못된 타입의 멤버를 포함한 union 타입의 값(`Order.amount == v`, `v: Decimal | int`)은 pyright에는 `Pred[Order] | bool`, mypy에는 `bool`이며, 술어가 필요한 곳에서는 둘 다 거부한다(메인테이너, 2026-12-01. 어느 오버로드 형태로도 두 경우 모두 닫히지 않는다).
    - `Col[object]` 컬럼의 `is_null()`은 pyright만 거부한다. 타입 매핑에 `object`의 컬럼 타입이 없으므로 런타임에는 그 호출이 `UsageError`이고, seal도 그 선언을 거부한다(#9의 타입 매핑. 다른 컬럼 타입을 선언하는 API는 #88).
- #9 엔티티와 이벤트의 남은 빈틈, 받아들임(메인테이너, 2026-11-30). 각각이 빠져나가는 규칙은 런타임에 강제된다:
  - `Order.ref(user.id)`는 타입 검사를 통과한다. `ref`는 `UUID`를 받고 `Id[User]`도 `UUID`이기 때문이다(`tests/typing/pass_entities.py`가 이를 통과하는 경우로 고정한다).
  - 엔티티의 서브클래스(`class SubOrder(Order, table="sub_orders")`)는 타입 검사를 통과하고, 정의할 때 `UsageError`다. 타입으로 거부하려면 모든 엔티티에 `@final`이 필요하다(`tests/typing/pass_entities.py`가 이를 통과하는 경우로 고정한다).
  - 이벤트 필드의 필드 지정자(`note: Col[str] = column()`)는 타입 검사를 통과하고, 클래스를 데코레이트할 때 `UsageError`다. 두 체커가 같은 생성자를 보도록 `@event`는 타입 수준에서 `column`을 필드 지정자로 나열한다: `column()`은 필수, `default=`는 선택이며, 서버 기본값은 파라미터가 아니다(`tests/typing/pass_events.py`가 이를 통과하는 경우로 고정한다).
  - 괄호 없는 `@event`는 mypy만 거부한다. 런타임에는 Python의 `TypeError`이며, 클래스 키워드가 빠진 경우와 같은 취급이다.
- #9 컬럼 연산의 남은 빈틈들, 받아들임(메인테이너, 2026-11-30): `Order.total.path(Money.amount).to(x)`는 타입 검사를 통과하고, 그 호출에서 `UsageError`다(§4.4). 임베디드 값의 일부에 대입할 수 있는지는 #33에서 정한다. `@value`나 `@event`의 필드에 대한 `Money.amount.to(x)`와 `.add(n)`은 `Op[Money]`로 타입 검사를 통과하고, 행을 쓰는 것은 엔티티뿐이므로 그 호출에서 `UsageError`다. 경로 세 가지도 타입 검사를 통과하고 그 호출에서 `UsageError`다: 임베디드가 아닌 값 타입 필드(이벤트의 `Col[Money]`)의 `path()`, null을 허용하는 임베디드 값(그 선언은 어차피 `SealError`다)의 `path()`, 값 안의 값으로 가는 경로에 다시 부른 `path()`(`Nest.outer.path(Outer.inner).path(Money.amount)`). 값 안의 값은 `SealError`다(#9 부분 E2). `tests/typing/pass_operations.py`가 이것들을 모두 통과하는 경우로 고정한다.
- 클래스 생성 시점 검사의 남은 빈틈, 받아들임(메인테이너, 2026-11-30): 이 검사는 클래스를 만들 때 Python이 평가한 것만 본다. 그래서 클래스보다 나중에 정의되는 제네릭의 인자(`Col[Box["Later"]]`)나 `type` 별칭(`type A = Annotated["Later", 7]`) 안의 따옴표는 보지 못하고, 그 선언은 받아들여진다. 따옴표로 감싼 타입을 `Literal` 값이나 `Annotated` 메타데이터와 구분하려면 소스 텍스트가 아니라 평가된 어노테이션이 필요하다. 빠짐없는 검사는 seal이 한다(#9 부분 E2).
- `Op`의 남은 빈틈, 받아들임(메인테이너, 2026-11-30): `Op`은 데이터클래스로 남으므로 `dataclasses.replace(op, ...)`는 두 체커 모두에서 타입 검사를 통과하고 `TypeError`다(`tests/typing/pass_operations.py`가 통과하는 경우로 고정한다). `copy.replace(op, ...)`는 pyright가 거부하고 mypy가 통과시키며 `TypeError`다.
- `int`에서 `bool`을 제외하는 타입 형태는 없으므로(`bool`은 `int`의 서브클래스다), `int`, `float`, `Decimal` 컬럼에 대한 `bool`(`Product.stock.add(True)`, `.to(True)`, `== True`)은 두 체커 모두에서 타입 검사를 통과한다. 런타임 값 검사가 그 호출에서 이를 거부한다(메인테이너, 2026-12-01). 이를 타입으로 거부하려면 `overload-overlap` 억제가 여덟 개 필요하고, 그래도 `>= True`, 값이 섞인 `in_`, `float` 컬럼은 놓친다(측정했다). `.to()`의 값으로 주어진 `Node`, `Op`, `ColumnRef`는 타입 에러이며, 런타임에 따로 규칙을 두지 않는다: 그 검사가 이를 다룬다.
- #9 필드 디스크립터의 남은 빈틈, 받아들임(메인테이너, 2026-11-30, 리뷰에서): `del m.amount`는 pyright가 거부하고 mypy가 받아들이며, 런타임에 `UsageError`를 낸다. 클래스 접근에 대입하는 것(`Money.amount = ...`)은 두 체커 모두 거부하지만, 클래스를 지키는 메타클래스가 없으므로 런타임에는 필드를 대체한다.

**생성 문법과 생성자 타입**
- 결정: 엔티티는 `Entity` 기반 클래스를 상속하고, 생성은 그 키워드 생성자(`Order(number=..., total=...)`)로 이벤트·값과 같다. `new`는 없다. 로드한 행의 수정은 `.set`, 새 행의 삽입은 `insert(...)`, 로드한 행의 삭제는 `.delete()`다([ADR-0010](../adr/0010-writes-beyond-set.md)). "방법은 하나"는 연산마다 적용한다. 생성과 수정은 다른 연산이다(ADR-0003).
- 근거: 필수 필드 누락은 엔티티를 만들 때 가장 흔한 실수라, "정확성 우선"에 따라 정적으로 잡혀야 한다. 생성까지 `Order(Order.sku.to(...), …)` 연산 문법으로 통일하자는 대안은 이 검사를 런타임으로 내리므로 기각했다. 별도 클래스 메서드 `new`는 생성자 시그니처를 복사해야만 타입을 붙일 수 있어, 그 옆에서 평범한 생성자도 타입 검사를 통과한다. `new`를 없애면 두 번째 방법을 감지하는 대신 제거한다.
- 타입 확보 순서: 1단계가 성립하므로(스파이크 0001) 2, 3단계는 필요 없다.
  1. **채택.** 디스크립터의 `__set__(self, instance: Never, value: T)`: `Entity`에 붙인 `dataclass_transform(kw_only_default=True, frozen_default=True, ...)`으로 합성된 생성자가 각 파라미터 타입을 `__set__`의 value에서 가져가고, 대입은 막힌다(pyright `reportAttributeAccessIssue`, mypy `misc`와 `arg-type`). 필드 지정자는 생성되는 키, `version_column()`, 서버 기본값, 관계, owned 자식의 부모 키(`parent_fk`)에 `init: Literal[False]`를 선언하므로 이들은 파라미터가 아니다.
  2. 생성된 **진짜 Python 모듈**의 타입 붙은 생성 함수.
  3. 런타임 검사만 (마지막 수단).
- `.pyi` 스텁 생성은 기각했다. 스텁은 생성자만 덧씌우지 못하고 모듈의 타입을 통째로 대신해서, 필드를 추가하고 다시 생성하기 전까지 에디터가 예전 모습을 보여 준다.
- 엔티티는 타입 수준에서 해시 가능하다(`frozen_default=True`. 이것이 없으면 `{order}`에 대해 pyright와 mypy의 판단이 갈린다).
  - 규칙: 런타임 규칙(스파이크 9.4의 데이터를 바탕으로 #54에서 결정, ADR-0003 Decision 4): 동등성은 엔티티 타입과 컬럼 값만 비교한다(임베디드 값 포함. 관계와 로드 상태는 비교하지 않으므로, 같은 값을 가진 stub과 로드된 스냅샷은 같고, 한 행을 두 경로로 로드한 두 스냅샷도 같다). 아직 값이 없는 컬럼(새 엔티티의 서버 기본값, `version`, `identity` 키, 생성한 owned 자식의 부모 키)은 양쪽 모두 값이 없을 때만 같다. 해시는 엔티티 타입과 기본 키다(owned 자식의 부모 키는 결코 그 일부가 아니다: #76). ref는 `UnloadedReference`를 내고, `identity` 키를 가진 새 엔티티는 커밋 전에 해시가 없으며(`UsageError`), chain 뷰는 최신 상태를 비교하고, 이동된 별칭은 `MovedSnapshotAccess`를 낸다. `version`은 컬럼이고 owned 자식이 바뀌면 루트의 버전이 올라가므로, 한 행의 커밋 전과 후의 두 스냅샷은 다르다.
  - 이유: 정체성 동등성(타입과 키, Django와 Rails)은 기각했다. 변경 뒤에도 `assert before == after`가 통과해 버린다.
  - 규칙: `==`는 자식을 비교하지 않는다. 집계 전체의 비교는 테스트 키트 헬퍼다(`platina.testing.contents`, #27).
  - 대가: 남는 대가: `identity` 키 새 엔티티는 커밋 전에 set 원소나 dict 키가 될 수 없고, 값이 같은 두 새 엔티티는 같다고 비교되므로, 엔진과 플래너는 새 행을 `==`가 아니라 객체 정체성으로 구별한다.
- **owned 자식의 키는 부모가 채운다**(#49): 자식은 이 키를 자신의 필드 지정자 `parent_fk(lambda: Order)`(최종 이름, #9)로 선언하고, 이 키는 생성자 파라미터가 아니며, 부모가 `Order.items.add(Item(...))`로 공급한다. owned가 아닌 관계의 자식은 평범한 필수 파라미터인 `fk(lambda: Order)`를 그대로 쓴다. `fk`에 플래그를 다는 방식(`fk(..., parent=True)`)은 기각했다: 지정자 하나가 두 가지를 뜻하게 되므로 이름을 달리한다("설정으로 의미를 바꾸지 않는다"). 근거: 스파이크 0002에서 모든 owned 자식이 부모 키를 손으로 넘겼고, 한 부모에 다른 부모의 키를 가진 자식을 추가해도 두 체커가 모두 받아들였다. 파라미터가 없으면 새 자식을 다른 부모의 키로 만들 수 없다("감지보다 제거"). [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md)이 두 체커에서 확인했다.
- 새 루트의 owned 자식은 `insert(t, Transfer.legs.add(...), ...)`로 쓰고, owned가 아닌 관계에는 `add`가 없다(#60에서 결정, [ADR-0010](../adr/0010-writes-beyond-set.md)). seal은 `owns_many`, `parent_fk`, `aggregate_root=True`를 서로 대조해 검사한다([ADR-0010](../adr/0010-writes-beyond-set.md)).
- 자식은 다른 부모로 옮겨지지 않는다(#9): `parent_fk` 컬럼에 대한 `.to()`는 호출 시점에 `UsageError`다. 자식을 다른 부모로 가리키게 하는 모든 방법 - 자식 갱신, 집합 변경, `item.set(...)` - 은 `Item.order_id.to(...)`를 거치므로 검사 하나로 모두 덮이고, 로드한 자식의 `add`는 [ADR-0010](../adr/0010-writes-beyond-set.md)의 표에 따라 `UsageError`이며, 이는 #13이 구현한다. 타입은 여전히 이 호출을 받아들인다(스파이크 0006 O9). `.to()`를 타입으로 없애려면 키에 다른 어노테이션이 필요하다.
- **값이 없는 컬럼은 읽으면 에러를 낸다**(#76에서 결정):
  - 규칙: 새 엔티티에서 아직 값이 없는 컬럼 - 커밋 전의 `identity` 키(이미 [ADR-0010](../adr/0010-writes-beyond-set.md)), 서버 기본값, `version`, 호출자가 생성한 owned 자식의 부모 키 - 을 읽으면 `entity`, `field`, `hint`를 가진 평범한 `UsageError`다(부모 키라면 힌트는 부모의 id `order.id`다). 새 에러 클래스는 없다. 생성한 자식은 `add` 뒤에도 부모 키를 보여 주지 않는다: 변경을 만들 때 `order.set(...)`이나 `insert(t, ...)`의 수신자가 키를 공급하고, 변경으로부터 만들어지는 스냅샷(`r.inserted(Item)`, 뒤 `chain` 단계의 뷰, 이후의 로드. #13)이 키를 가진다.
  - 동등성, 해시, 그 밖의 읽기: `==`는 예외 없이 #54의 규칙을 따르고 에러를 내지 않는다. 해시는 영향을 받지 않는다(부모 키는 결코 기본 키의 일부가 아니다). `item.order_id`로 만든 이벤트나 `returning(...)`은 명시적인 읽기이므로 그 줄에서 에러를 낸다. `repr()`은 에러를 내지 않고 그 컬럼을 값 없음(unset)으로 보여 준다(#9).
  - 나중에: 새 자식의 `item.order`(부모 키 위의 `many_to_one`)에는 따로 규칙이 없다: 새 엔티티에서 관계를 읽을 때의 동작을 따른다. 즉 평범한 `UsageError`다(#11).
  - 근거: 한 종류의 상태에 한 가지 에러 - `identity` 키 규칙과 같은 모양이다. 생성한 객체에 키를 채우면 생성 뒤에 스냅샷이 바뀌고, 같은 `item.order_id`가 한 줄에서는 에러를 내고 다음 줄에서는 동작하게 된다. `add`는 새 엔티티만 받고 `order.set(...)`이나 `insert(t, ...)` 안에만 나타나므로 부모는 언제나 스코프 안에 있다. 스파이크 0002와 0007의 어떤 유스케이스도 새 자식의 부모 키를 읽지 않는다(로드한 행, 이벤트, 자식 자신의 id를 읽는다). `version`이 값 없이 시작하는 것은 호환되는 방향이다: 에러는 나중에 값이 될 수 있지만 그 반대는 안 된다.
  - 기각: `UnloadedReference`(새 자식은 ref가 아니고, 그 클래스의 힌트는 행을 로드하라는 것이다). 변경을 만들 때 생성한 객체에 키를 채우기(불변성을 깨고, 두 부모에 추가한 자식은 어느 키가 이기는지 규칙이 필요해진다). 부모 키를 `==`에서 빼기(어떤 유스케이스도 필요로 하지 않은, #54 규칙의 예외). 대가: 생성한 자식과 나중에 그 행에 대해 만들어지는 스냅샷은 같지 않다. 서버 기본값을 가진 새 엔티티와 마찬가지다.
  - stub(방향. #27과 #50을 위해): `Order.stub(items=[...])` 안의 자식은 루트의 키를 가진다. `order_id=` 없이 단독으로 만든 `Item.stub()`은 그 키에 값이 없다(생성한 자식의 상태이고, 읽으면 같은 `UsageError`다). 지어낸 id를 갖지 않는다. 명시한 `order_id=`가 루트의 키와 다르면 `UsageError`다. stub은 로드한 스냅샷이므로, 로드한 스냅샷이 값이 없는 컬럼을 갖는 곳은 이곳뿐이다. 읽기 규칙은 여기에도 그대로 적용된다.
  - `parent_fk` 컬럼, 기본 키, `version_column()`을 이름으로 드는 `@invariant(fields=...)`는 `SealError`다(#9 부분 E3, 메인테이너 2026-12-01): `.to()`가 이들을 모두 거부하므로 보호할 것이 없다. 부모 키는 `add` 전에는 값도 없다. `self.order_id`를 읽는 메서드 본문은 위의 읽기 규칙에 해당한다.
- 미결: `Order.stub(...)`의 키워드는 타입 검사되지 않는다(#50).

**의존 로드: 선언형만, 제너레이터 없음**
- 결정: 추가로 필요한 데이터는 `Load.when`(컬럼 식)이나 `Load.after`(타입 단 순수 함수)로 선언한다. 유스케이스 안에서 `yield`로 데이터를 요청하는 방식은 두지 않는다.
- 함수가 돌려주는 것([ADR-0011](../adr/0011-row-set-loads.md), #59와 [스파이크 0007](../spikes/0007-phase-1a-type-shapes.md)에서):
  - 규칙: ref 하나(`E | None`), 한 문장으로 로드되는 ref의 `Sequence[E]`, 또는 행 집합 `RowSet[E]` - `Entity.where(pred, /, *preds)`로, 집합 변경과 집합 수준 삭제가 시작하는 것과 같은 객체다. 행 집합은 기본 키 순으로 정렬되며 필수 `limit`이 없다.
  - 로드 인자: 로드 인자는 결과 위에 `Load.after(fn).load(...)`로 쓰며, `relation.load(...)`처럼 타입이 붙는다: 수신자가 엔티티를 고정하므로 두 체커 모두 다른 엔티티의 경로를 거부한다(인자를 `Load.after(fn, ...)` 자체에 두면 엔티티가 두 인자에서 풀려 불변 경로 타입이 필요했다, 스파이크 0007 라운드 6). 선언한 타입이나 합집합 반환으로 넓어진 결과는 seal이 잡는다(함수당 엔티티 하나, 모든 경로는 그 엔티티의 것).
  - 단계와 시도: 중첩 경로와 로드 인자는 단계를 더하지 않는다. 함수는 시도마다 다시 실행되며, `now: Now` 파라미터는 이름으로 유스케이스의 `Now` 파라미터에 바인딩된다.
- 부분 로드와의 경계:
  - 규칙: 선언된 행의 컬럼과 선언을 작성할 때 알 수 있는 상수에 대한 SQL로 표현할 수 있는 것은 자기 단계 없이 접힌다(중첩 경로, 상수 술어를 쓴 부분 로드, `Load.when`). 실행마다의 값(로드되지 않는 파라미터, `Now`), 로드한 값에 대한 Python 로직, `Load.when`이 허용하지 않는 경우가 필요한 것은 `Load.after`이며, 언제나 입력 다음에 단계를 하나 더한다(서로 독립인 함수들은 그 단계를 공유한다. 로드되지 않는 파라미터만 쓰는 함수를 1단계에 접는 것은 스파이크 0002의 유스케이스 중 쓸 곳이 없는 최적화다, 스파이크 0016). 호출자가 가진 키로 고르며 없으면 에러인 행 하나는 `Load.after`가 아니라 `bind`에 넘기는 ref 파라미터이며, 1단계에서 로드된다. 로드 선언의 술어 안의 날짜나 날짜-시각 상수는 `SealError`다(import 때 한 번 평가되기 때문이다).
  - 한계: 그래도 다른 형태가 같은 행을 로드할 수 있고 seal은 그것들을 구별하지 못한다(함수 본문이 불투명하다). 그래서 여기서 "방법은 하나만"은 이 문서화된 규칙에 기대고, 날짜 검사는 제거가 아니라 감지다 - ADR-0011이 밝히는 두 가지 예외다.
- 근거: 제너레이터 유스케이스는 새로운 함수 색깔이었다. `chain`에 그냥 넣을 수 없고, 호출하는 쪽도 제너레이터가 돼야 하며, send 타입이 하나라 `wallet = yield ...`의 타입도 추론되지 않았다. 선언으로 바꾸면 색깔이 사라지고, 파라미터 타입(`Wallet | None`)이 정확해지며, 왕복 단계 수가 모든 유스케이스에서 seal 시점에 확정된다.
- 식 형태는 같은 엔티티 타입의 파라미터가 하나일 때만 허용한다(둘이면 seal 에러 → `Load.after` 안내). 조건과 매칭이 컬럼 식이라 서브쿼리로 접혀 추가 왕복이 없다.
- 함수 형태는 인자 이름이 유스케이스 파라미터에 바인딩되고(seal 검사), 타입 단 함수여야 한다: seal은 레지스트리의 엔티티 하나를 가리키는 반환 어노테이션을 읽고, 모든 로드 인자를 그것에 비추어 검사한다([ADR-0011](../adr/0011-row-set-loads.md)). 람다는 반환 어노테이션을 가질 수 없다.
- `None`과 `NotFound`를 구분한다. 조건이 거짓이면 `None`, 조건은 참인데 행이 없으면 `NotFound`. 없어도 되는 경우는 `missing="none"`으로 명시한다 - `Load.when`과 ref 하나의 `Load.after`에서(목록이나 행 집합에서는 타입 에러, `None`을 허용하지 않는 파라미터에서는 `SealError`).
- 대가: 깊이를 알 수 없는 탐색은 표현할 수 없다(§7.1).

**재귀 로드**
- 결정: `Load.recursive(...)` → `WITH RECURSIVE`. `max_depth` 필수. `UNION`과 단계 제한으로 데이터의 순환에서도 끝난다(#16. `CYCLE` 절은 필요 없다: 순환은 에러가 아니고, 각 행은 한 번만 나오며, 그 절은 행마다 경로를 저장하게 된다).
- `start` 관계를 가진 행의 단계에 접힌다. 각 행은 한 번씩만 나오고, `max_depth` 단계보다 먼 행이 있으면 에러다. 중간에 잘린 트리는 온전해 보이기 때문이다(#14).

**외부 이펙트 범위**
- 결정: 유스케이스 안에서는 어떤 이펙트도 허용하지 않는다. 외부 IO는 `@process` 핸들러에서만 가능하고, 핸들러도 유스케이스를 직접 실행하지 않고 **서술을 돌려준다**(§8.4 작업 처리).
- 근거: 이펙트 요청(`Call(...)`)을 허용하는 순간 실행기가 이펙트 인터프리터가 되고, 트랜잭션 안에서 외부 IO를 기다리는 안티패턴이 열린다. "순수(usecase) / 비순수(process)" 두 종류로 고정하는 것이 철학과 맞는다.

**호출 문법: `bind` + 자리표시자 ref**
- 결정: 유스케이스 호출은 `uc.bind(...)`로 서술을 만들고 `app.run(서술, 옵션)`으로 실행한다. ref(`Order.ref(id)`, `orders.by_number(n)`)는 타입상 엔티티인 자리표시자이고, 실행기가 주입하는 파라미터는 기본값 `INJECTED`를 가진다.
- 표시 하나(#48): 실행기가 채우는 모든 파라미터(주입 타입이나 의존 로드)는 기본값이 `INJECTED`이고, 다른 파라미터는 그렇지 않다(어느 쪽이든 `SealError`). 그런 파라미터를 받은 `bind`는 `UsageError`를 낸다(시도마다 새로 채워지기 때문이다). 직접 호출은 모든 파라미터를 넘겨야 한다(빠뜨린 파라미터 이름을 담은 `UsageError`). 이 파라미터들은 기본값이 있으므로 맨 뒤에 오거나 키워드 전용이다. 의존 로드용 두 번째 표시(`LOADED`)는 기각했다. 호출자에게는 둘 다 "넘기지 말 것"이라는 뜻이고, seal은 어노테이션으로 둘을 구별한다. 표시를 어노테이션에만 둘 수도 없다(FastAPI의 `Annotated[..., Depends(...)]` 형태). 기본값이 없으면 `bind`에서 그 파라미터가 필수로 남는데, `ParamSpec`은 파라미터를 뺄 수 없기 때문이다(PEP 612. 스파이크 0002 X5).
- 근거: 이전 안(`app.run(pay, order=Order.ref(id))`)은 파라미터 타입을 `Order`에서 `Ref[Order]`로 바꾸고 `Now`를 빼야 했는데, ParamSpec은 이런 변환을 못 하고 `**kwargs: P.kwargs` 옆에 실행 옵션 키워드를 둘 수도 없다(PEP 612). ref를 타입상 엔티티로 두면 `bind`의 시그니처가 유스케이스와 같아져 ParamSpec만으로 검사된다. JPA `EntityManager.getReference()`와 같은 발상이다.
- Finder는 호출형(`orders.by_number("A-1")`)이라 인자가 컬럼 타입으로 검사된다.
- ref에 대한 `.set`과 `.delete()`도 `UnloadedReference`로 막는다. 필드를 읽지 않는 쓰기라 그냥 두면 로드와 `@invariant` 검사를 건너뛰는 쓰기가 된다. 로드 없는 쓰기는 `Order.where(Order.id == x).set(...)` 집합 변경으로 명시한다.
- 대가: ref의 필드를 호출 측에서 읽으면 런타임에서만(즉시, 결정적으로) 에러가 난다.

**쓰기 문법: 로드한 행에는 `.set`, 새 행에는 `insert`, 그리고 `.delete()`** ([ADR-0010](../adr/0010-writes-beyond-set.md))
- 결정: 쓰기 연산마다 방법은 하나다. 로드한 행은 `order.set(Order.status.to(PAID), Order.paid_at.to(now))`처럼 필드 연산을 넘겨 수정하고, 루트의 owned 자식은 같은 `.set` 안에서 그 관계 연산 `Order.items.add/remove/update`로 수정한다. 새 행은 `insert(entity)`로, owned 자식을 가진 새 루트는 `insert(t, Transfer.legs.add(...), ...)`로 쓴다. 로드한 행은 `.delete()`로 삭제하며, 루트는 그 owned 관계와 함께 삭제된다. owned 관계의 행은 루트를 통해서만 쓰고, 그 밖의 행은 모두 직접 쓰며, owned가 아닌 관계에는 쓰기 연산이 없다. 집합 변경도 같은 필드 연산을 받는다(`Order.where(...).set(...)`).
- 근거: `Col[T]` 디스크립터 덕분에 `Column[Owner, T].to(v: T)`로 이름과 타입이 코드젠 없이 검사되고, 스냅샷은 타입 수준에서도 불변으로 남는다. 삽입과 삭제는 생성과 수정처럼 별개의 연산이다(ADR-0003). 새 엔티티에는 `.set`할 행이 없고, 삭제에는 넘길 필드가 없다. owned 행을 루트를 통해서만 쓰면 집계의 모든 변경에서 루트의 `version` 증가가 유지되고, 그 밖의 행을 직접 쓰면 그것을 삽입하는 두 번째 방법(로드한 부모의 아무 관계에나 하는 `add`, 스파이크 0002 X3)과 자식을 쓰는 두 번째 방법(X11)이 사라진다.
- 타입이 닿지 않는 곳의 런타임 규칙(새 엔티티, 로드한 스냅샷, ref가 한 타입이다): 새 엔티티에 대한 `.set`과 만들고 끝내 삽입하지 않은 엔티티는 `UsageError`다. 새 엔티티의 `.delete()`, 로드한 스냅샷의 `insert`, owned 자식을 직접 쓰는 것도 각각 그 호출에서 `UsageError`다(ADR-0010의 표). `owns_many`를 선언한 `identity` 키 루트는 Phase 1a에서 `SealError`다.
- 검토 후 기각한 대안:
  - `.set(status=PAID)` 키워드 방식: 필드 이름 오타를 타입 체커가 못 잡는다.
  - `with order.edit() as o:`(Self 반환)로 대입: 대입을 허용하려면 컬렉션 필드 타입이 `list`여야 해서, 스냅샷의 `order.items.append()`까지 타입상 통과한다.
  - Immer식 `draft()`: 쓰기 방법이 둘이 되고, 위와 같은 이유로 타입 수준 불변성이 깨진다.
  - owned 자식을 위해 새 엔티티에 `.set`(`insert(t) + t.set(Transfer.legs.add(...))`, #60의 후보 A): 두 번째 런타임 규칙(새 엔티티의 `.set`은 관계 연산만 받는다)이 필요하다. 후보 B는 `insert`가 컬럼 연산과 `add`가 아닌 연산을 타입으로 거부하게 한다(스파이크 0007).
  - 루트 하나에 대한 대량 `insert_all`(스파이크 0002 유스케이스 8): COPY는 파이프라인 밖에서 실행되므로 커밋 배치를 함께 쓸 수 없다(§4.8).
- 변천: ADR-0010 전까지 쓰기 문법은 "`.set(Column 연산)` 하나"였고, `add`는 어느 관계에서나 허용했으며, 대량 경로 밖에서는 루트의 삽입도 루트의 삭제도 없었다.
- 대가: 대입 문법보다 길고, 동사가 하나가 아니라 셋이며, 한 `.set`을 위해 컬럼 연산과 관계 연산을 모으는 리스트는 `list[Op[O] | RelOp[O]]`다(별칭 `SetOp[O]`). 익숙함보다 연산마다 "방법은 하나"와 타입 안전을 택했다.

**집계 경계: `aggregate_root`와 `owns_many`**
- 결정: `class Order(Entity, table="orders", aggregate_root=True)`와 `items: Owned[list[Item]] = owns_many(...)`로 집계 경계를 선언한다(`owned=` 플래그 없음. #60에서 결정). 하나의 선언이 다섯 곳에 쓰인다: ① owned 자식의 변경이 루트 `version`을 올림, ② `@event(aggregate=...)`의 순서 번호, ③ 모듈 경계 검사, ④ 어떤 쓰기 연산이 있는지(owned 행은 루트를 통해서만), ⑤ 루트의 `.delete()`가 무엇을 삭제하는지. owned 관계의 자식 쪽은 키를 `parent_fk`로 선언한다(§4.2).
- [ADR-0010](../adr/0010-writes-beyond-set.md)에서 정했다: 소유는 한 단계 깊이다(owned 자식은 `owns_many`를 선언하지 않으므로, 자식 갱신은 컬럼 연산만 받고 삭제는 한 단계만 연쇄된다). seal은 선언들을 서로 대조해 검사한다 - 평범한 `fk` 위의 `owns_many`, 어느 `owns_many`도 가리키지 않거나 둘이 가리키거나 다른 클래스를 대상으로 하는 `parent_fk`, `aggregate_root=True`가 없는 클래스의 `owns_many`, 그리고 `parent_fk`를 가진 클래스가 집계 루트이거나 자식을 소유하거나 두 번째 `parent_fk`를 가지면 `SealError`다. `parent_fk` 위의 `many_to_one`(자식이 자기 루트를 읽는 것)은 허용한다. `parent_fk`, `owns_many`, `Owned`가 최종 이름이다(#9).
- 근거: 편집 화면이 주문과 항목을 같이 다룰 때 항목만 바뀐 경우도 요청 사이 낙관적 락에 걸려야 한다(JPA `OPTIMISTIC_FORCE_INCREMENT`). 하지만 모든 FK 자식에 적용하면 게시글에 댓글만 달아도 게시글 행을 갱신하게 되고, SERIALIZABLE 기본값에서 곧 핫 로우가 된다. 그래서 집계에 속한 자식으로만 한정한다.

**큰 집계의 부분 로드**
- 결정: `Load(Order.items.count())`, `.exists()`, `.where(...)` 같은 부분 로드를 제공. 쓰기에는 컬렉션 전체의 로드가 필요 없다: `add`에는 로드한 자식이 필요 없고, `update` / `remove`에는 그것이 가리키는 자식이 필요하며, 루트의 `.delete()`는 로드하지 않은 owned 관계도 삭제한다([ADR-0010](../adr/0010-writes-beyond-set.md)). 순회·조회는 로드가 필요.
- 읽는 방법(#14): 관계는 그대로 `Sequence`이므로 수는 `len(order.items)`이고 존재 여부는 그 진릿값이다. `count` 속성은 `Sequence.count`를 가리게 된다. 로드하지 않은 행을 읽으면 `RelationNotLoaded`다.
- 부분 `.where(...)`는 상수 술어를 받고 자신이 이어 가는 행의 단계에 접힌다(파라미터 자체의 선언 아래에서는 1단계). 로드한 값, 파라미터, `Now`에 달린 필터는 행 집합 로드다(`Load.after`, 단계 하나 더). 부분 `.where` 로드를 행 집합으로 대체하는 안은 기각했다. 그러면 모든 상수 필터가 왕복을 하나씩 치르게 되기 때문이다(§8.3). 그 술어 안의 날짜와 날짜-시각 상수는 seal에서 거부한다([ADR-0011](../adr/0011-row-set-loads.md)).

**Python 전용 불변식 표시**
- 결정: `@invariant(fields=lambda: (Order.status, ...))`로 보호 필드를 명시(문자열 대신 참조). 집합 기반 갱신이 해당 필드를 건드리면 seal 시점 에러. SQL로 표현 가능한 규칙은 `Check(...)`로 선언해 DB `CHECK` 제약으로 내리고, 이런 필드는 집합 갱신을 허용. `fields=`에 `parent_fk` 컬럼, 기본 키, `version_column()`을 넣으면 `SealError`: `.to()`가 이들을 모두 거부하므로 보호할 것이 없다(#76, "생성 문법". 메인테이너 2026-12-01). `server_default` 컬럼도 `SealError`다. 불변식이 실행되는 시점의 새 행에는 아직 그 값이 없어 삽입이 하나도 통과할 수 없기 때문이며, 그런 규칙은 `Check(...)`로 쓴다(ADR-0016). `fields=`는 임베디드 값 전체와 경로를 받고, `Index`는 경로만 받는다.
- 실행 시점([ADR-0016](../adr/0016-when-an-invariant-runs.md), Proposed. #91): 단계가 반환할 때, 그 변경이 삽입한 행(모든 불변식)과 갱신한 행(쓰기가 `fields=`에 닿은 불변식)에 대해, 단계가 끝난 뒤의 상태로 실행한다. 직접 호출, `c.run`, `app.run`에서 모두 같다. 생성할 때, `.set`할 때, stub에는 실행하지 않는다. 메서드는 `fields=`가 이름을 댄 컬럼과 그 행의 키만 읽을 수 있고, 다른 컬럼, `version`, 관계, 또는 새 행에는 없는 `identity` 키를 읽으면 `UsageError`다. `False`면 `InvariantViolation`이고, 메서드가 직접 낸 예외는 그대로 전파된다. 둘 다 재시도하지 않는다. `@value`와 `@event`에는 불변식이 없다.
- 탈출구: `.set(..., unsafe_bypass="사유")`. 사유는 ChangeSet과 감사 로그에 남는다.

**모듈 경계 선언**
- 결정: 패키지의 `__init__.py`에 `Module("billing", exposes=[...])`. 엔티티는 정의된 패키지의 모듈에 속한다. 로드 선언의 모듈 경계는 seal에서 검증하고, import 수준은 `platina contracts`가 생성한 import-linter 독립성 계약으로 검증.
- 근거: import 그래프 분석은 import-linter가 이미 잘 한다. 직접 만들 이유가 없다.

**seal 단계 ①**(#9 부분 E2, 메인테이너 2026-12-01. `platina.core.model.seal`). `seal_entities(registry)`는 `Registry`([ADR-0014](../adr/0014-explicit-registry.md))의 어노테이션과 지정자 람다를 평가하고, 선언들을 서로 대조해 검사한 뒤, seal된 엔티티 맵(`platina.core.schema.entities`)을 돌려준다. 첫 위반에서 `SealError`를 내며, 그 순서는 정해져 있다: 각 엔티티(어노테이션, 컬럼, 관계, 그다음 그 인덱스, 체크, 불변식을 선언 순서대로), 각 값, 각 이벤트, 그다음 클래스에 걸친 이름과 소유(`tests/unit/core/model/test_seal_order.py`). seal 자체는 I/O를 하지 않는다. seal이 실행하는 어노테이션과 람다는 사용자 코드이므로, 그 안의 import(그것들이 읽는 지연 import된 이름)는 거기서 일어난다.

- **레지스트리 밖의 클래스**(ADR-0014)
  - 규칙: 선언이 닿는 클래스 - `fk` / `parent_fk`의 대상, `Id[E]`의 `E`, 관계의 엔티티, 임베디드 값이나 이벤트 필드의 값, 이벤트의 집계 루트 - 는 레지스트리의 클래스다. 그렇지 않으면 그 클래스와 모듈을 알려 주는 `SealError`다. 힌트는 원인에 따라 다르다: 그 모듈을 `App(modules=[...])`에 넣거나, 중첩된 클래스나 함수 안에서 정의한 클래스(`__qualname__`에 `.`이 있는 것)라면 모듈 수준에 선언하라는 것이다.
  - 이유: 선언은 아무것도 등록하지 않는다. seal이 앱의 모듈에서 레지스트리를 만든다.
  - 남은 빈틈: 아무것도 가리키지 않는 엔티티는 조용히 빠진다(받아들임, ADR-0014).
  - 고정한 테스트: `tests/unit/core/model/test_seal_outside.py`.
- **필드 선언**(메인테이너, 2026-12-01)
  - 규칙: 엔티티나 `@value`의 모든 컬럼에는 컬럼 타입이 있다(위의 타입 매핑). `length=`는 `str`에 쓰고, 1에서 10485760 사이의 `int`(`bool`이 아닌)다. `enum_as=`는 enum에 쓰고, `"native"`는 #70을 기다린다. `server_default=server_now()`는 `datetime` 컬럼에 쓴다. `version_column()`은 null을 허용하지 않는 `int`다. 엔티티의 `@value` 필드는 `embedded(prefix=...)`이고 `column()`이나 지정자 없는 필드가 아니며, `embedded()`는 null을 허용하지 않는 `@value` 타입을 받는다. `@value`는 `@value`를 담지 않는다(경로는 한 단계다, ADR-0004).
  - 이유: seal이 받아들이는 것이 연산자가 검사하는 것이고, #25가 만들 수 있는 것이다. PostgreSQL 18.6은 `varchar(0)`("must be at least 1")과 `varchar(10485761)`("cannot exceed 10485760")을 거부한다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_fields.py`, `test_seal_values_events.py`.
- **키**(메인테이너, 2026-12-01)
  - 규칙: 기본 키는 결코 NULL이 아니다 - `generated="uuid7"`에는 `Col[Id[Self]]`, `"identity"`에는 `Col[int]`다. `fk` / `parent_fk`의 람다는 레지스트리의 엔티티를 돌려주고, 그 컬럼은 그 엔티티의 키 타입을 담는다: `Id[T]`, 또는 `T`의 키가 `identity`이면 `int`다. `parent_fk`는 결코 NULL이 아니다. 어떤 `Id[E]` 필드든 그 `E`는 엔티티 클래스다. `Id[E]`는 엔티티의 키이기 때문이다(§4.2).
  - 이유: `Id[T]`는 키를 그 엔티티에 타입으로만 묶는다. seal에서 정하는 것은 람다다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_fields.py`.
- **관계**(#9, 관계 부분에 단 코멘트. [ADR-0010](../adr/0010-writes-beyond-set.md))
  - 규칙: 평가된 어노테이션은 클래스 생성이 요구하는 정확한 모양이다(클래스 뒤에 정의된 이름이 그때 모양을 가렸던 경우). 어노테이션의 자식은 `target`과 `order_by`의 소유자와 정확히 같다. `via`는 선언하는 클래스의 `fk`나 `parent_fk`이고 어노테이션의 엔티티를 참조한다. 키가 null을 허용할 때, 그리고 그때만 `Rel[E | None]`이다. 컬렉션의 키는 선언하는 클래스를 참조한다 - `one_to_many` 아래에서는 `fk`, `owns_many` 아래에서는 `parent_fk`다(`parent_fk` 위의 `one_to_many`에는 `owns_many`를 알려 준다). `order_by`는 컬럼이나 경로를 가리키고, 임베디드 값 전체는 가리키지 않는다.
  - 이유: 타입도 클래스 생성도 다른 클래스를 보지 못한다(§ "관계 지정자의 타입은 키 컬럼이 정한다").
  - 고정한 테스트: `tests/unit/core/model/test_seal_relations.py`.
- **이벤트**(메인테이너, 2026-12-01)
  - 규칙: `@event(aggregate=...)`는 이벤트 자신의 null을 허용하지 않는 `Id[R]` 컬럼을 돌려주고, `R`은 `aggregate_root=True`로 선언한 레지스트리의 엔티티다. `int` 집계 컬럼(`identity` 루트)은 Phase 1a에서 `SealError`다. 이벤트 필드의 타입은 `| None`을 허용하며, 타입 매핑에 행이 있거나 `@value` 클래스다. 그 밖(엔티티, `bytes`, `list[str]`, 평범한 클래스, 값이 모두 `str`이지는 않은 enum)은 `SealError`다. 각 타입의 저장 형태는 [ADR-0018](../adr/0018-event-log-and-inline-projections.md)에 있고, 넓힌 타입은 없다. `ordered=False`가 아닌 이벤트의 루트에는 `version_column()`이 있어야 한다.
  - 규칙(#23, ADR-0018): inline 프로젝션의 키는 이벤트의 null을 허용하지 않는 `Id[E]` 필드이거나, 선언에 `allow_hot_key="사유"`가 있어야 한다. 키는 대상의 키 `pk(generated="projection")`와 타입이 같다. 본문은 이벤트만 받는다. 대상의 새 행은 모든 컬럼에 값이 있어야 한다.
  - 이유: 나중에 넓히는 것은 아무것도 깨지 않고, 이벤트는 필드로 해시된다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_values_events.py`.
- **이름**(메인테이너, 2026-12-01)
  - 규칙: 엔티티마다 자기 `table=`을 갖는다. 테이블 이름과, 임베디드 접두사를 붙인 뒤의 한 테이블의 컬럼 이름에는 NUL(U+0000)이 없다. 컬럼 이름은 서로 다르고, 63바이트 이하이며, PostgreSQL 시스템 컬럼(`tableoid`, `xmin`, `cmin`, `xmax`, `cmax`, `ctid`)이 아니다.
  - 이유: PostgreSQL은 더 긴 식별자를 조용히 잘라 내고, 어떤 식별자도 NUL을 담지 못한다. SQL 문 안의 NUL은 문장을 끝내고(42601), psycopg의 `sql.Identifier`는 이름을 그 자리에서 조용히 자른다(PostgreSQL 18.6, psycopg 3.3.9, 2026-12-01).
  - 고정한 테스트: `tests/unit/core/model/test_seal_across.py`.
- **소유**([ADR-0010](../adr/0010-writes-beyond-set.md) 제안 2와 5)
  - 규칙: 다음은 모두 두 선언을 알려 주는 `SealError`다 - 평범한 `fk` 위의 `owns_many`; 어느 `owns_many`도 가리키지 않거나 둘이 가리키는 `parent_fk`; `aggregate_root=True`가 없거나 `identity` 키를 쓰는 클래스의 `owns_many`; `parent_fk`를 가진 클래스가 집계 루트이거나, `owns_many`를 선언하거나, 두 번째 `parent_fk`를 가지는 것. 소유자가 아닌 다른 클래스를 대상으로 하는 `parent_fk`는 위의 관계 규칙이 다룬다. `parent_fk` 위의 `many_to_one(via=...)`은 허용한다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_across.py`.
- **`.desc()`와 `Ordering[O]`**(#9 부분 E3, 메인테이너 2026-12-01)
  - 규칙: `Column.desc()`는 `Index`를 위해 내림차순의 컬럼인 `Ordering[O]`를 돌려준다. `Pred`와 같은 모양이다 - frozen이고, 필드로 동등성과 해시를 정하며, 공개 생성자가 없고, 소유자에 대해 공변이다(선언) - 하지만 피연산자가 아니고 `.desc()` / `.asc()`가 없다. 오름차순은 컬럼 그대로다. export하지 않는다. 호출에서 `.desc()`는 비교를 그 순서대로 따른다: `@value` / `@event`의 필드와 임베디드 값 전체, 그다음 컬럼 타입이 없는 컬럼은 `UsageError`다.
  - 나중에: 쿼리의 `order_by`(§4.3)가 같은 타입을 받을 수 있다. 그때 소유자를 검사할지는 #52에서 정한다.
  - 고정한 테스트: `tests/unit/core/expr/test_ordering.py`, `tests/unit/core/model/test_column_desc.py`, `tests/typing/pass_constraints.py`, `fail_constraints.py`.
- **인덱스와 체크**(#9 부분 E3, 메인테이너 2026-12-01)
  - 규칙: `Index(lambda: (...))`는 엔티티 자신의 컬럼과 정렬로 된 비어 있지 않은 튜플을 돌려준다(빈 튜플은 타입 에러이기도 하다): 임베디드 값 전체는 안 되고(그 부분을 `.path(...)`로 인덱싱한다), 방향과 상관없이 같은 컬럼을 두 번 쓸 수 없으며, 컬럼은 32개 이하다. `Check(lambda: ...)`는 엔티티의 컬럼으로 된 술어를 돌려준다. 한 `Meta`는 같은 인덱스나 체크를 되풀이하지 않는다. seal은 모양과 소유를 검사하지 쓸모를 검사하지는 않는다: 언제나 거짓인 체크, 키 하나만의 인덱스, 자기 자신과 비교한 컬럼은 통과한다. enum은 정렬할 수 있다. 텍스트로 저장한 enum은 그 문자열로 정렬된다.
  - 이유: 타입은 소유자를 검사하지 않는다(§ "소유자를 검사하는 곳"). PostgreSQL 18.6은 33번째 컬럼을 거부하지만(54011) 같은 컬럼 두 번, 같은 인덱스 둘, 같은 체크 둘은 받아들인다. 이것들은 아무 의미가 없다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_constraints.py`, `test_entity_meta.py`.
- **불변식**(#9 부분 E3, 메인테이너 2026-12-01)
  - 규칙: `fields=lambda: (...)`는 엔티티의 컬럼으로 된 비어 있지 않은 튜플을 돌려준다. 임베디드 값 전체와 경로는 필드가 된다(`Index`와 다르다). 부모 키, 기본 키, `version_column()`은 필드가 되지 않는다(`.to()`가 이들을 거부한다: 보호할 것이 없다). `server_default` 컬럼도 되지 않는다(새 행에는 아직 그 값이 없다, ADR-0016). 같은 필드를 두 번 쓸 수 없다(임베디드 값 전체와 그 부분도 포함한다). seal은 메서드 이름과 필드 경로를 저장한다. 메서드는 단계가 반환할 때 실행되고(#91), 집합 변경은 단계 ④(#83 / #33)의 몫이다.
  - 데코레이트할 때(`UsageError`): 호출할 수 없는 `fields=`. 평범한 함수가 아닌 모든 것(`staticmethod`, `classmethod`, `property`, `cached_property`, `partial`, 내장 함수). 코루틴 함수나 제너레이터 함수(언제나 참이다). 두 번 표시한 함수. 타입: `(self) -> bool`, 필드 하나 이상.
  - 남은 빈틈: 모듈 수준 함수에 붙인 `@invariant`는 효과가 없다. 표시한 함수를 다른 래퍼(사용자 데코레이터)로 감싸면 표시가 가려진다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_constraints.py`, `test_constraints.py`.
- **어노테이션과 람다**(메인테이너, 2026-12-01)
  - 규칙: seal은 모든 어노테이션을 평가한다. 정의되지 않은 이름, 또는 제네릭과 `type` 별칭을 거쳐 타입을 평가한 뒤에도 남은 따옴표는 `SealError`다(#9, C1 부분에 단 코멘트). 지정자 람다는 seal에서 실행된다. 람다가 내는 모든 `Exception`은 선언과 원래 예외의 타입을 알려 주는 `SealError`가 되고, 원래 예외를 `__cause__`로 두며 람다의 파일과 줄을 담는다.
  - 고정한 테스트: `tests/unit/core/model/test_seal_annotations.py`, `test_seal_lambdas.py`.

### 8.3 정합성·트랜잭션

**기본 격리 수준: Command는 SERIALIZABLE**
- 결정: 유스케이스는 기본 SERIALIZABLE로 실행하고, 직렬화 실패 시 자동 재시도한다. Query 경로는 READ COMMITTED.
- 근거: PostgreSQL은 SERIALIZABLE을 쓰는 애플리케이션이 직렬화 실패(SQLSTATE 40001)를 재시도할 준비가 돼 있어야 한다고 명시하고, 정확성을 보장할 수 없어 DB가 자동 재시도를 제공하지 않는다고도 밝힌다. 대부분의 ORM에서는 이 재시도가 위험하지만(트랜잭션 안의 부수효과가 반복됨), Platina의 유스케이스는 순수 함수라 전체 재실행이 안전하다.
- 효과: "읽기 범위 버전 검증" 같은 별도 기능이 필요 없다. write skew는 SSI가 막는다.
- 탈출구: `@usecase(isolation=REPEATABLE_READ)` + `version`은 SSI의 읽기/쓰기 의존성 실패(write skew)에서 벗어나게 한다. 동시에 실행되는 Command들이 갱신하는 행에서 생기는 같은 행의 40001("concurrent update")에는 탈출구가 없다. REPEATABLE READ도 `lock="for_update"` 프로필도 이를 피하지 못하며, 프로필은 충돌을 로드 단계에서 드러낼 뿐이다([ADR-0005](../adr/0005-hot-rows-under-serializable.md), 스파이크 0002에서 나옴. 스파이크 0003은 이 프로필이 실패를 줄이지 않음을 측정했다. `lock=`을 남길지는 #64에서 정한다). **READ COMMITTED는 Command에 허용하지 않는다.** 로드 계획의 문장마다 스냅샷이 달라 "로드한 스냅샷은 한 시점의 모습"이라는 전제가 깨진다. REPEATABLE READ는 write skew를 막지 못하므로, 읽기 집합에 기반한 규칙이 있으면 SERIALIZABLE에 남아야 한다.

**재시도 정책**
- 결정: 40001과 40P01은 무조건 재시도. SSI가 낸 53200도 재시도하며, 다른 53200과는 서버 소스 파일 이름 `predicate.c`로 구별한다([ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md), #74). 23505는 `on_unique=True`를 명시한 유스케이스만(실행 ID 테이블의 23505는 멱등 경로로 따로 처리). 최대 4회 시도, 지수 백오프 + full jitter(기준 10ms, 상한 200ms), 재시도마다 로드부터 다시.
- 근거: PostgreSQL 문서는 직렬화 실패는 무조건 재시도해도 좋지만, unique 위반 같은 다른 코드는 영구적 오류일 수 있어 더 주의해야 한다고 권한다.
- 57014(`statement_timeout`)는 재시도하지 않는다. `timeout=`은 실행 전체에 대한 호출자의 한도이므로, 그것이 다 된 뒤에 재시도하면 호출자가 허용한 것보다 더 쓰게 된다. 마감과 `COMMIT` 전의 57014는 모두 `RunTimeout`을 낸다([ADR-0008](../adr/0008-run-timeout-budget.md); #61). 당분간 `lock_timeout` 옵션도, 55P03의 재시도도 없다(#64에서 다시 본다). `lock_timeout`을 직접 설정한 사용자는 `DatabaseError(55P03)`를 받는다.
- 이 재시도 루프와 작업 러너의 도메인 예외 재시도(`retry_later`, §8.4)는 별개다.

**같은 유스케이스 안의 커밋 순서**
- 결정: ① 집합 기반 변경(선언 순) → ② 행 단위 변경을 **FK와 유니크 키 의존성 그래프로 위상 정렬**한 순서 → ③ inline 프로젝션 → ④ outbox → ⑤ 실행 결과 기록. 같은 테이블·연산·컬럼 집합끼리는 배치로 묶는다(§10.7).
- 근거: Hibernate의 ActionQueue는 정해진 순서로 SQL을 실행해 배칭을 자동 적용하지만, 고정 순서에는 컬렉션을 비우고 새 행을 넣을 때 INSERT가 DELETE보다 먼저 실행돼 유니크 위반이 나는 함정이 있다. 그래서 유니크 키 값을 비우는 변경을 그 값을 차지하는 변경보다 먼저 실행한다.
- 순환(두 행이 유니크 값을 맞바꾸는 경우 등)은 에러로 보고하고 `DEFERRABLE INITIALLY DEFERRED` 제약을 안내한다.
- 루트의 `.delete()`(루트 키로 owned 관계와 루트를 삭제하는 문장 하나)는 집합 단위 SQL이지만, 행 단위 그래프의 노드로서 ②에서 계획된다. 집계의 테이블을 가리키는 참조를 없애는 모든 변경 뒤에 와야 하는데, ①에서는 너무 일찍 실행되기 때문이다([ADR-0010](../adr/0010-writes-beyond-set.md). 간선은 §10.7).
- 겹침 처리: 집합 갱신이 `version`을 올리므로, 같은 행의 엔티티 갱신과 겹치면 재시도하지 않는 `IntraUsecaseConflict`(프로그래밍 오류)로 보고한다. 집계의 삭제는 이런 뜻의 집합 변경이 아니다. 같은 유스케이스가 삭제하는 루트의 owned 자식에 대한 연산은, chain의 앞 단계에서 왔으면 계획에서 버려지고, 한 단계 안이면 `ConflictingWrites`나 `UsageError`다([ADR-0010](../adr/0010-writes-beyond-set.md)).

**합성: 단계는 `chain`으로만**
- 결정: 단계를 잇는 방법은 `with chain(order, wallet) as (c, order, wallet):` 하나다. 돌려받는 값은 chain의 최신 상태를 가리키는 뷰이고, 같은 이름으로 다시 묶어 원본을 가린다. `+`는 한 단계 안에서만 쓰고, 단계 호출 결과(`StepResult`)에는 `+`가 없어 단계끼리 `+`는 타입 에러다. chain 전에 만든 별칭은 이동 표시로 막는다(`MovedSnapshotAccess`). 블록을 벗어난 뷰는 읽기만 허용하고 `.set`과 `.delete()`는 `ChainClosed`다.
- 변천:
  1. `+`로 합치고 `order.apply(changes)`로 수동 연결: 깜빡하면 조용히 이전 값을 읽는다. 기각.
  2. 자동 연결을 옵션으로: 같은 코드가 설정에 따라 다른 의미가 된다. 기각.
  3. `+`(읽기 추적으로 충돌 감지) + `chain`: `charge(wallet, order.total)`처럼 값을 인자로 넘기면 읽기가 바깥 스코프에서 일어나 추적되지 않는다. 감지로는 완전히 막을 수 없어 기각.
  4. `chain(order=order)` 키워드 + `c.order`: 키워드 이름을 속성으로 만드는 건 타입으로 표현할 수 없어 `c.order`가 `Any`가 된다. 기각.
  5. **현재안**: 위치 인자 + TypeVarTuple로 타입을 붙이고, 같은 이름 재바인딩으로 원본 참조를 구조적으로 가린다. 남는 별칭 실수는 이동 표시가 정확히 잡는다.
- 블록 밖에서 쓰기를 막는 이유: 그 변경은 `c.changes`에 들어가지 않고 조용히 사라진다. 읽기는 해가 없어 허용한다.

**왕복 2회**
- 결정: 로드 배치 1회(BEGIN, 실행 ID 선점, 로드 1단계) + 커밋 배치 1회(쓰기, 프로젝션, outbox, 결과 기록, xid 조회, COMMIT, LSN 조회). `Load.after`가 있을 때만 로드 단계가 늘어난다. `insert(...)`와 `.delete()`는 커밋 배치의 행 변경이고, 대량 `insert_all`(COPY)만 그 밖에서 실행된다(§4.8).
- 근거: libpq 파이프라인은 앞 문장이 실패하면 뒤 문장을 실행하지 않으므로 COMMIT을 같은 배치에 넣어도 안전하다. 넓어지는 결과 불명 구간은 실행 ID가 덮는다. shield는 커밋 배치 전체에 걸린다.

**실행 ID: 멱등성과 커밋 결과 판정을 하나로**
- 결정: 모든 `app.run`에 실행 ID를 붙인다(호출자의 멱등 키, 없으면 자동 uuid7). 첫 문장에서 `run_claim`에 **조회 없이 INSERT**하고, 호출자 키인 경우 커밋 배치에서 결과를 `run_result`에 INSERT한다. 결과를 모르면 같은 실행 ID로 다시 실행한다: 커밋됐으면 23505 → 저장된 결과(호출자 키) 또는 실행기 메모리의 결과(자동 ID), 진행 중이면 유니크 키에서 대기, 롤백·유실됐으면 그대로 실행.
- 변천:
  1. 커밋 전에 xid를 받아 두고, 끊기면 `pg_xact_status(xid)`로 판정: 페일오버 시 복제되지 않은 xid가 새 프라이머리에서 다른 트랜잭션에 재사용될 수 있어, 남의 커밋을 내 성공으로 읽을 위험이 있었다. 타임라인 ID를 같이 확인하는 보완도 관리형 서비스(Aurora 등)에서 같은 의미인지 불분명했다.
  2. **현재안**: 실행 ID 하나로 멱등성과 커밋 판정을 처리한다. 이미 설계한 "같은 키 동시 요청" 경로를 그대로 쓰므로 새 장치가 없고, xid 판정과 페일오버 걱정이 사라진다.
- 조회 없이 INSERT하는 이유: ① 더블 클릭의 두 번째 요청이 업무 로직을 먼저 실행하면 이미 PAID인 주문을 보고 `AlreadyPaid`를 내버린다. 중복 확인은 업무 로직보다 앞에 있어야 한다. ② "조회해서 없으면 INSERT"는 아래 내부 테이블 규칙에 걸린다.
- 결과를 `run_claim`에 UPDATE하지 않고 별도 테이블에 INSERT하는 이유: UPDATE는 행을 찾으려고 인덱스를 읽어 같은 거짓 충돌을 다시 만든다([스파이크 0003](../spikes/0003-ssi-internal-tables.md)에서 관찰됨. 다만 조회 후 INSERT보다 훨씬 드물다).
- 핑거프린트(#58): 호출자 키인 경우 `run_result`는 호출의 핑거프린트(유스케이스의 레지스트리 이름과 바인딩된 인자의 정규 직렬화. 코드 버전은 포함하지 않음)도 저장하고, 23505 재생 경로가 이를 비교한다. 같은 키에 다른 인자면 다른 요청의 결과를 돌려주는 대신 `IdempotencyKeyReuse`를 낸다. claim하는 트랜잭션 안에서는 절대 읽지 않는다. 스파이크 0003은 그 안에서 `run_claim`을 읽으면 시도의 72-78 %가 실패하고, 기다리던 중복 요청의 23505가 40001로 바뀐다는 것을 쟀다. 첫 실행이 진행 중일 때 도착한 중복 요청은 전처럼 claim에서 기다렸다가 그 뒤에 비교된다.
- 비용: 커맨드마다 INSERT 한 줄(호출자 키면 두 줄)과 기간별 정리. 호출자 키 실행의 `returning` 값과 바인딩된 인자는 직렬화 가능해야 한다(그렇지 않은 인자는 `app.run`의 `UsageError`). 재생으로 얻은 토큰의 LSN은 새로 조회한다.

**내부 추가 전용 테이블 규칙**
- 결정: `run_claim`, `run_result`, outbox 로그, 작업 테이블, 소비자 체크포인트 같은 내부 테이블은 **SERIALIZABLE 트랜잭션 안에서 읽지 않는다.** SERIALIZABLE 트랜잭션이 이 테이블에 하는 일은 INSERT뿐이고, 읽기는 별도 READ COMMITTED 트랜잭션에서 한다. 갱신은 SERIALIZABLE 밖에서만 한다: 소비자 체크포인트(REPEATABLE READ)와 작업 리스(짧은 READ COMMITTED 트랜잭션). `run_claim`, `run_result`, outbox 로그는 어디서도 갱신하지 않는다. 내부 스키마의 버전 테이블은 스키마를 적용하는 명령만 갱신하고, 실행은 갱신하지 않는다([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md)).
- 근거: PostgreSQL의 SERIALIZABLE은 B-tree 리프 페이지 단위로 읽기 잠금을 건다. uuid7·시퀀스처럼 커지는 키는 모든 INSERT가 맨 오른쪽 리프 페이지에 몰린다. 그 페이지를 읽는 트랜잭션들은 서로의 읽기를 무효로 만드는 순환을 이루고, SSI가 이를 직렬화 실패로 끊는다. 결과적으로 서로 무관한 커맨드가 실패하고 재시도된다(claim 테이블을 읽으면 시도의 72-78 %, 스파이크 0003). 플래너가 순차 스캔으로 처리하는 읽기(작거나 빈, ANALYZE된 테이블)는 대신 릴레이션 단위 잠금을 걸고, 이 잠금은 그 테이블의 모든 쓰기와 충돌한다([스파이크 0003](../spikes/0003-ssi-internal-tables.md)).
- 적용: 실행 결과 기록(UPDATE 대신 INSERT), 작업 완료 기록·펜싱(작업 ID를 실행 ID로 쓴 `run_claim` INSERT), 소비자 로그 읽기(별도 트랜잭션)가 모두 이 규칙에서 나왔다.
- 확인됨([스파이크 0003](../spikes/0003-ssi-internal-tables.md), 독립 재현): INSERT의 유니크 검사는 이런 읽기 잠금을 만들지 않는다. 앞서 넣었다가 롤백한 키나 동시에 다른 claim이 쥐고 있는 키에서도 마찬가지이고, INSERT만 하는 claim은 부하에서 직렬화 실패를 내지 않았다. 반면 트랜잭션 안에서 테이블을 읽으면 시도의 72-78 %가 실패했다. 펜싱 결과(대기 후 23505 또는 진행)도 테이블을 읽지 않는 데 달려 있다. 두 claim이 모두 ID를 먼저 읽으면 기다린 쪽이 23505 대신 40001을 받는다.

**version의 역할**
- 결정: `version` 컬럼은 다음 네 가지에 쓴다.
  1. 요청 사이 낙관적 락: `Order.ref(id, expected_version=v)` → `VersionMismatch`. 두 요청을 잇는 트랜잭션이 없으니 DB가 감지할 수 없는 lost update를 막는다.
  2. 이벤트 순서: 같은 집계 안의 이벤트 순서 번호.
  3. 유스케이스 안의 겹침 감지: 집합 변경과 행 변경이 같은 행을 건드리는 경우.
  4. 다른 ORM과의 공존: DB 트리거로 올려 상대 ORM의 쓰기도 낙관적 락에 걸리게 한다.
- 바로잡은 점: 이전의 `StaleSnapshot`("REPEATABLE READ 모드의 버전 불일치")은 죽은 코드였다. REPEATABLE READ에서 동시에 갱신된 행을 고치면 PostgreSQL이 먼저 40001을 낸다. 그 자리를 요청 사이 락의 `VersionMismatch`가 대신한다.

**실행의 정체성: 질문마다 답이 따로 있다**

| 질문 | 기준 | 쓰는 곳 |
|---|---|---|
| 커밋됐는가 | 실행 ID | 멱등성, COMMIT 중 연결 끊김·페일오버 후 재실행 |
| 소비자가 어디까지 왔는가 | xid | outbox 워터마크, async 프로젝션 조회의 read-your-writes |
| 복제됐는가 | WAL LSN | 레플리카 라우팅 (replay LSN은 단조 증가라 앱에서 캐시해 비교) |
| 무엇이 먼저인가 | version | 같은 집계 안의 이벤트 순서 |

- 일관성 토큰은 (xid, LSN) 쌍이다. xid는 커밋 배치 안에서 조회한다. 재생으로 결과를 얻은 경우 LSN은 새로 조회하고, 자동 ID 재생으로 xid를 잃었으면 그 시점의 `pg_current_xact_id()`를 보수적인 상한으로 쓴다.

### 8.4 CQRS·이벤트

**프로젝션: inline 기본값, 대상·키 선언, 본문은 필드 연산만**
- 결정: `@projection(on=E, into=Target, key=E.field)`. 본문은 그 대상 행에 대한 필드 연산만 돌려준다. inline이면 키는 이벤트의 엔티티 ID 필드만 허용하고, 날짜·상수 같은 파생 키는 seal에서 거부한다(async로 돌리거나 `allow_hot_key="사유"`).
- 근거: 주 타깃은 브로커 없이 시작하는 작은 팀이라 강한 일관성이 기본이다. 그런데 SERIALIZABLE 기본값과 만나면 일별 매출 같은 전역 집계 행에 모든 결제가 몰린다. 키만 선언하고 본문에서 아무 키로나 upsert할 수 있으면 이 규칙을 우회할 수 있으므로, 대상과 키를 선언으로 올렸다.
- 이 규칙은 명백한 경우만 거른다. `store_id`·인기 상품 ID처럼 엔티티 ID도 뜨거울 수 있으므로 각 시도가 자기 프로젝션과 거부된 프로젝션을 보고한다(§10.10).

**이벤트의 집계와 순서**
- 결정: `@event(aggregate=lambda: E.order_id)`로 어느 집계의 이벤트인지만 선언하고, 순서 번호(집계 버전, 트랜잭션 안 순번)는 엔진이 커밋 때 채운다. 집합 변경의 `emit_each`는 `UPDATE … RETURNING id, version` 결과로 채운다.
- 근거: 이벤트에 `order_version=order.version + 1`을 손으로 쓰게 한 이전 안은 실수할 장소였다. chain에서 두 단계가 각각 이벤트를 내면 번호가 어긋나고(UPDATE는 한 번이라 DB는 +1), 집계 행을 안 고치고 이벤트만 내면 틀린 번호가 나간다.
- 집계 행을 고치지 않고 이벤트만 낼 때는 **버전을 올리는 것이 기본값**이다. 순서를 보장하려면 그 집계 행이 직렬화 지점이 돼야 하기 때문이다. 이 경우 집계는 자기 모듈의 엔티티여야 한다(다른 모듈의 행은 쓸 수 없으므로). 순서가 필요 없는 알림성 이벤트나 다른 모듈의 ID를 집계로 삼는 이벤트는 `ordered=False`로 선언한다. 이런 이벤트의 버전은 0이고, 행은 쓰지 않는다.
- 구현된 형태(#23, [ADR-0018](../adr/0018-event-log-and-inline-projections.md)): 집계 버전은 커밋 뒤 루트의 `version`이다. 버전 증가는 이벤트를 추가하는 문장 안에서 한다. 행이 없는 루트는 `NotFound`이고, 삭제된 루트의 마지막 이벤트는 마지막 버전 다음 번호를 갖는다.

**일관성 토큰 API**
- 결정: `result.token`은 불투명 문자열인 (xid, LSN) 쌍이다. LSN은 커밋 직후 `pg_current_wal_insert_lsn()`으로 얻는다. `query(..., after=token)`은 레플리카의 replay LSN이 토큰 LSN 이상이면 레플리카, 아니면 프라이머리를 쓴다. async 프로젝션 조회는 소비자 워터마크가 토큰 xid를 지났는지로 판단한다. 기본은 기다리지 않고 프라이머리로 폴백, `wait_ms` 옵션으로 대기 가능.
- WAL 위치는 쓰기 위치(`pg_current_wal_lsn()`)가 아니라 **삽입 위치**를 쓴다. `synchronous_commit=off`에서는 쓰기 위치가 커밋 레코드보다 뒤처질 수 있다.

**outbox 로그와 소비자 체크포인트**
- 결정: outbox는 **추가 전용 이벤트 로그**이고, 처리 상태는 소비자 쪽에 둔다. 각 행에 xid와 시퀀스를 기록하고, 소비자는 `xid < pg_snapshot_xmin(pg_current_snapshot())`인 행, 즉 확실히 끝난 트랜잭션의 이벤트만 읽는다. 로그 읽기는 별도 READ COMMITTED 트랜잭션에서 한다(내부 테이블 규칙).
- 테이블은 `platina_internal.event_log`이고 키 `(xid, seq)`가 유일한 인덱스이며, 파티션하지 않는다([spike 0014](../spikes/0014-outbox-log-cleanup.md)). `platina expire-events --days 30` 또는 `platina.migrate.expire_events(dsn, older_than=...)`이 오래된 이벤트를 오래된 트랜잭션부터 나눠서 지우고, 연속한 10,000개에 오래된 것이 하나도 없으면 끝낸다(덤프를 다른 클러스터에 복원하면 새 이벤트가 앞에 오므로, 복원한 이벤트는 그 앞에 오래되지 않은 이벤트가 10,000개 있는 동안 남는다. 바쁜 앱이라면 새 클러스터의 트랜잭션 수가 이전 클러스터를 따라잡을 때까지다. 손으로 한 번 지운다). 소비자가 아직 적용하지 않은 이벤트는 남긴다. 멈춘 소비자나 더는 워커가 돌리지 않는 소비자도 마찬가지다(`platina consumers forget`).
- `(xid, seq)`는 처리 순서일 뿐 의미상 순서가 아니다. 같은 집계 안의 순서가 중요하면 이벤트의 순서 번호를 쓴다.
- 바로잡은 점: 이전 안은 "INSERT 전용"이라면서 리스 컬럼을 UPDATE했고, 시퀀스 워터마크는 늦게 커밋된 낮은 번호를 건너뛰었다. xid 워터마크는 진행 중인 트랜잭션이 끝나기 전에는 넘어가지 않는다.
- 트레이드오프: 오래 열린 쓰기 트랜잭션 하나가 xmin을 붙잡으면 모든 소비자가 그만큼 지연된다. 이 지연을 메트릭으로 노출한다.
- 로그가 진짜 추가 전용이라 Debezium Outbox Event Router의 컬럼 관례를 따를 수 있고, 처리량이 커지면 CDC로 전환한다. CDC는 폴링 지연이나 DB 부하가 측정된 문제가 됐을 때 도입하는 게 일반적 권고다.

**async 프로젝션 소비자**
- 결정: 프로젝션마다 직렬 소비자 하나. 효과와 체크포인트를 **REPEATABLE READ** 트랜잭션에 함께 커밋해 정확히 한 번 반영한다. 독성 메시지는 건너뛰지 않고 멈추고 알린다.
- 체크포인트는 `platina_internal.consumer`의 행이다(`name`, `xid`, `seq`, `moved_at`; [ADR-0020](../adr/0020-consumers-of-the-event-log.md), #31). 소비자가 워커가 읽은 위치에 있지 않거나 그 사이 제거됐으면 그 문장이 실패하므로, 워커 둘 중 하나만 쓰고 다른 하나는 다시 읽는다. 리스는 없다. 연결이 끊긴 뒤에는 체크포인트가 무엇이 커밋됐는지 말해 준다.
- **데이터베이스의 사본**이 `pg_dump`나 논리 복제로 만들어졌다면, 체크포인트와 이벤트의 트랜잭션 ID가 그 서버가 아직 도달하지 않은 값이다. 소비자는 거기서 멈추고 그 사실을 알린다. 사본으로 옮기려면 실행을 끝내고, 원본의 소비자가 모두 따라잡게 한 다음(`platina consumers list`가 0), 사본에서 첫 실행 전에 `TRUNCATE platina_internal.event_log, platina_internal.consumer`를 실행한다. `pg_upgrade`와 물리 사본은 ID를 이어서 세므로 할 일이 없다.
- 근거: 프로젝션 효과는 `.add` 같은 교환 가능한 필드 연산이고 체크포인트마다 소비자가 하나라 SERIALIZABLE이 필요 없다. SERIALIZABLE로 돌리면 체크포인트 테이블에서 소비자끼리 거짓 충돌이 난다. 건너뛰면 읽기 모델이 틀어진다.

**작업 처리: then과 @process의 2계층 파이프라인**
- 결정:
  - **로그 리더**: 핸들러마다 하나다. xid 워터마크로 빠짐없이 읽어 작업 테이블 `platina_internal.job`에 INSERT하고, 자기 체크포인트를 같은 문장으로 기록한다. `then`은 그것을 부른 실행 안에서 작업을 INSERT한다. 읽는 쪽이 하나뿐이라 로그를 거치면 두 번 쓰기만 하기 때문이다([ADR-0021](../adr/0021-jobs-of-then-and-process.md), #32).
  - **워커**: 짧은 READ COMMITTED 트랜잭션에서 `SKIP LOCKED`로 리스를 잡고, 외부 IO는 트랜잭션 밖에서 한다.
  - **디스패처**: 작업 ID를 실행 ID로 해서 핸들러가 돌려준 유스케이스를 실행한다. 첫 문장인 `run_claim` INSERT가 완료 기록이자 펜싱이다. 리스가 만료돼 두 워커가 같은 작업을 끝내면 늦은 쪽은 23505를 받고 아무것도 하지 않는다. 핸들러가 `None`을 돌려주면 `run_claim`만 커밋한다.
  - **순서**: 핸들러와 집계 키마다 가장 앞선 작업 하나만 처리 중일 수 있다. 워커는 기한이 된 작업 중 앞의 200개만 본다. 그중 다수가 같은 키의 앞선 작업을 기다리면 뒤로 빼 두고, 작업이 끝날 때 그다음 작업을 다시 불러온다.
  - **실패**: 데이터베이스 문제는 횟수 제한 없이 백오프로 재시도하고, 핸들러가 던진 것은 `retry=` 안에서 재시도한다. 유스케이스의 예외는 즉시 dead-letter가 기본이고, 예외 타입이 `retry_later=RetryLater(max_attempts, within)`를 선언했을 때만 나중에 재시도한다(상한을 넘으면 dead-letter). 맨 앞 작업이 dead-letter로 가면 그 키의 뒤 작업도 막는다. "막힌 키 수" 메트릭과 감사 기록을 남기는 재전송·건너뛰기 도구를 둔다.
  - **@process는 서술을 돌려준다.** `app.run`을 부르지 않는다. 외부 호출에는 프레임워크가 주는 `ctx.idempotency_key`를 쓴다. 멱등 키를 받지 않는 외부 API는 상태를 먼저 조회한 뒤 판단하도록 짠다.
- 변천:
  1. 소비자당 워커 하나 + 순서 체크포인트를 모든 소비자에 적용: 느린 외부 IO가 파티션 수만큼으로 처리량을 묶고, 독성 메시지 하나가 뒤를 전부 막았다.
  2. 핸들러가 `app.run`을 부르고 (이벤트, 핸들러, 유스케이스)로 멱등 키 구성: 첫 전달에서 승인 유스케이스가 커밋된 뒤 재전달 때 외부 API가 "이미 승인됨" 오류를 주면, 키가 다른 취소 유스케이스가 실행되는 구멍이 있었다. 호출 순번을 키에 넣는 보완은 배포나 분기 변화에 깨졌다.
  3. **현재안**: 핸들러는 서술을 돌려주고 디스패처가 완료 기록과 한 트랜잭션에 커밋한다. 커밋 뒤에는 재전달이 없으므로 DB 쪽 키 설계가 필요 없다. 남는 구간(외부 IO 후, 커밋 전 장애)은 외부 멱등 키가 막는다.
- 근거: 리스를 쥔 채 외부 IO를 기다리면 그 트랜잭션이 xid를 가진 채 열려 있어 로그 리더 전체가 멈춘다. 완료 기록을 `WHERE lease_token = $n` UPDATE로 하면 SERIALIZABLE 유스케이스 트랜잭션 안에서 작업 테이블을 읽게 되어 내부 테이블 규칙을 어긴다. 그래서 펜싱을 유니크 INSERT로 했다. 처음에는 별도 `job_done` 테이블을 두었지만, 디스패처가 작업 ID를 실행 ID로 쓰면 `run_claim`과 같은 일을 하는 유니크 INSERT가 두 번이 되므로 하나로 합쳤다.
- `then` 유스케이스는 유스케이스 의미론 그대로 SERIALIZABLE로 실행된다.

**배치 체크포인트 저장소**
- 결정: 같은 DB의, 내부 스키마([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md))에 있는 배치 체크포인트 테이블. 각 청크 커밋과 같은 트랜잭션에서 커서를 갱신해, 재시작 시 정확히 다음 청크부터 이어간다.

### 8.5 도구·생태계

**코드젠의 스키마 출처**
- 결정: 엔티티 테이블은 Python 엔티티 정의가 정본. TypedSQL 타입 추론은 마이그레이션을 적용한 임시 데이터베이스에서 prepared statement describe로 수행. `platina gen`이 `--dsn`의 서버에 만들고 다시 지운다. `migrations`가 없는 프로젝트이거나 `--existing`을 주면 데이터베이스를 있는 그대로 쓴다([ADR-0019](../adr/0019-query-path-and-generated-queries.md)). **생성 코드는 저장소에 커밋**하고 CI에서는 `platina gen --check`로 최신성만 검사. 생성 모듈에 SQL과 그 SQL이 언급하는 선언된 테이블의 다이제스트, 그리고 모듈 본문의 다이제스트가 있어 데이터베이스가 필요 없다. 마이그레이션이 엔티티보다 뒤처져 있으면 `platina gen`은 오류를 낸다.
- 근거: Prisma TypedSQL은 타입 생성 시 실행 중인 DB 연결이 필요하고, 무상태 CI에서 이 제약이 불편하다는 요구가 반복된다. sqlc도 정적 분석만으로는 복잡한 쿼리의 타입 추론에 한계가 있어 DB 기반 분석을 추가했다.

**스키마 도구: SQLAlchemy Core + Alembic 혼합 (선택 extra)**
- 결정: 쿼리 컴파일러와 실행 엔진은 독립으로 유지하고, **DDL 생성·카탈로그 리플렉션·마이그레이션은 SQLAlchemy Core와 Alembic에 맡긴다.** 엔티티 레지스트리를 SQLAlchemy `MetaData`로 변환해 Alembic autogenerate를 쓴다. 이 기능은 `platina migrate`·`pull`·drift 검사 때만 필요하므로 `platina[migrate]` 선택 extra로 두어, 런타임 코어는 SQLAlchemy에 의존하지 않는다.
- 변천: 처음에는 "Alembic은 SQLAlchemy 메타데이터에 묶여 독립 ORM에 맞지 않는다"며 마이그레이션 도구를 자체 구현하기로 했다. 그런데 Core를 쓰지 않는 근거(§8.1)가 틀렸고, Core가 실제로 아껴 주는 작업이 쿼리 컴파일이 아니라 DDL·리플렉션·마이그레이션이라는 점이 드러나 결정을 뒤집었다. MySQL을 붙일 때도 이쪽 작업을 공짜로 얻는다.
- 위험: 변환의 충실도. Alembic autogenerate가 약한 지점이 이 설계의 기능과 겹친다. ① `renamed_from` 힌트(autogenerate는 rename을 감지하지 못함 → `process_revision_directives` 훅으로 drop+add를 rename으로 바꾸는 방안), ② 람다로 선언한 `Check`, ③ `version` 트리거(Alembic은 트리거를 다루지 않음 → 서드파티 PG 객체 지원 검토), ④ 표현식·부분 인덱스, ⑤ 프레임워크 내부 테이블(특히 파티션). 이 다섯 가지가 왕복되는지가 스파이크 항목이다(§9). 결과([스파이크 0004](../spikes/0004-alembic-round-trip.md), §9.3): 컬럼, 테이블, 외래 키, 복합 유니크 키, 표현식 인덱스는 왕복된다. ①은 다운그레이드까지 만들고(Alembic이 만드는 rename의 역연산은 rename을 잃는다) rename을 맨 앞에 두는 재작성이 있을 때 컬럼에서만 동작하며, 테이블 rename은 테이블 이름에서 파생된 이름을 남기고, 어떤 rename이든 PostgreSQL 18의 NOT NULL 제약 이름을 남긴다. ②와 ④: CHECK나 부분 인덱스의 변경은 이름이 식과 함께 바뀔 때만 감지된다(CHECK는 Alembic의 opt-in 플러그인 `checkconstraint_byname`도 있어야 한다). 표현식 인덱스는 거짓 차이를 내지 않는다. ③은 서드파티 패키지 없이 Alembic 자체의 확장 지점(사용자 정의 연산과 비교자 플러그인)으로 동작하며, drift는 트리거 이름과 함수 본문으로만 감지한다. ⑤는 왕복되지 않는다: 마이그레이션 밖에서 만든 파티션(파티셔닝은 실험을 위해 가정한 것이고 결정된 것이 아니다)은 drop 대상으로 제안되고 다운그레이드는 이를 다시 만들지 못하며, 파티션 방식과 `xid8` 컬럼은 비교되지 않는다. 같은 리플렉션 공백(`xid8`, CHECK 본문, 부분 인덱스 조건식, NOT NULL 이름)은 `migrate`뿐 아니라 `platina pull`과 drift 비교도 제한한다. 이로써 남는 선택 중 이름 규칙은 [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md)가 정했고(#25), 인덱스가 걸린 컬럼의 rename과 나머지 충실도 문제는 #70(2차, §9.6)에서 정한다.
- **`platina migrate`** ([ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md), Proposed. #25): `new "메시지"`는 데이터베이스와 선언의 차이로 Alembic 리비전을 쓰고, `up`, `down`, `status`는 그것을 적용하고 되돌리고 보여 준다. 프로젝트는 `pyproject.toml`의 `[tool.platina]`에 `app = "shop.app:app"`, `migrations = "migrations"`로 적는다. 이름은 부분을 밑줄 두 개로 잇고(`ix__orders__user_id__created_at_desc`), 체크의 이름은 조건의 해시로 끝나므로 조건이 바뀌면 드러난다. 어떤 엔티티도 선언하지 않은 테이블은 이름만 알리고 절대 삭제하지 않는다. 자체 Alembic 환경이 있는 프로젝트는 `autogenerate_options(entities)`를 `context.configure`에 넘긴다.
- **드리프트 검사**(`platina.migrate.drift.compare_schema`)는 선언된 테이블을 임시 스키마에 만들고(롤백되는 트랜잭션 안에서) 양쪽에 대한 PostgreSQL의 설명을 비교한다. 같은 이름으로 손으로 바꾼 `CHECK`처럼 Alembic이 못 보는 것도 찾는다. Django나 SQLAlchemy가 마이그레이션하는 데이터베이스에서는 선언된 부분이 있는지만 보고, 어떤 엔티티도 모르는 필수 컬럼이 있으면 보고한다.
- **내부 테이블은 예외다**([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md), #63): 코어가 그 DDL을 전용 스키마의 버전 붙은 SQL로 제공하며, Alembic autogenerate는 기본 설정으로 이 스키마를 비교하지 않는다(연결의 기본 스키마만 비교한다). 다만 그 스키마가 `search_path`나 같은 이름의 롤(`"$user"`)을 통해 연결의 기본 스키마 *그 자체*라면, 비교되어 drop 대상으로 제안된다. 그래서 Platina의 Alembic 통합은 이 경우 autogenerate를 거부하고 고치는 방법을 알려 주는 오류를 내며, `platina check`도 이를 보고한다. 기동 시 DDL을 실행하는 것은 없다. `platina internal-schema apply`가 이를 적용하고(`print`는 SQL을 출력하고 `version`은 버전을 비교한다. 함수로는 `platina.migrate.apply_internal_schema(dsn)`이다), `platina[migrate]` 사용자는 자기 마이그레이션 이력에서 Alembic 연산으로 호출한다. 별도의 기동 시 검사는 없다. 내부 테이블에 대한 어떤 문장(첫 문장은 claim INSERT)에서든 `42P01` / `42703` / `42501`이 나면, 실행할 명령이나 필요한 권한을 힌트로 담은 `DatabaseError`가 된다. `platina check`는 버전을 비교한다. 스키마 이름은 `platina_internal`이다. `run_claim`과 `run_result`는 파티션하지 않는다([스파이크 0013](../spikes/0013-run-id-table-cleanup.md)). 파티션을 drop하면 열려 있는 모든 실행을 기다리면서 새 실행을 모두 막고, ID에 맞는 파티션이 없는 실행은 실패하기 때문이다. 키는 바이트 단위로 비교하는 text다. 자동 ID는 uuid7 그대로여서 키의 범위가 곧 시간의 범위이고, 호출자 키는 `key:`를, 작업 ID는 `job:`을 앞에 붙여 저장한다. 다운그레이드는 전진 전용(forward-only)이다. 릴리스한 단계는 바꾸지 않으며, 뒤의 단계는 바로 앞 릴리스가 계속 동작하게 한다. 그래서 배포 중에는 데이터베이스가 라이브러리보다 앞서도 된다.
- 근거(참고): Atlas는 코어가 Apache 2.0이지만 오픈코어이고 2025년 10월 v0.38에서 마이그레이션 린트를 유료 등급으로 옮겼다. sqldef는 SQL 파일 하나로 스키마를 관리하지만 Go 바이너리라 `pip install` 한 번으로 끝나는 경험을 깨뜨린다.

**Pydantic 연동**
- 결정: 코어는 Pydantic에 의존하지 않는다. 엔티티와 DTO는 자체 불변 클래스(slots)와 frozen dataclass. `platina-pydantic` 플러그인이 프로젝션·TypedSQL 결과에서 API 응답용 Pydantic 모델을 생성.

**Django 어댑터: 만들지 않음**
- 결정: 로드 계획을 Django QuerySet으로 컴파일하는 어댑터는 만들지 않는다. 공존은 `platina pull`(DB 카탈로그 → 엔티티) + `version` 트리거로 해결하며, Django·SQLAlchemy를 구분하지 않는다.

### 8.6 비동기·런타임

**최소 Python: 3.14**(3.14.1, [ADR-0015](../adr/0015-python-3-14-1-floor.md))
- 3.14.0은 제외한다. 이 릴리스의 `annotationlib`는 아직 정의되지 않은 이름이 든 어노테이션을 덜 평가하기 때문에, `Col[Annotated[Later, ...]]`를 가진 엔티티는 선언이 거부되고 에러는 엉뚱하게 키를 원인으로 지목한다.
- 근거: psycopg 3.3이 Python 3.14의 t-string을 이용한 안전한 쿼리 작성을 지원한다. 3.14부터 지연 평가 어노테이션이 기본이다. free-threaded 빌드는 PEP 779 승인으로 3.14에서 "실험적" 딱지를 뗐다. 3.15가 2026년 10월 9일 출시됐으므로, 2027년에 나올 신규 라이브러리가 3.14+를 요구하는 것은 무리가 없다.

**드라이버: psycopg 3.3+ 단일**
- 근거: sync·async 인터페이스를 모두 제공하고(sync 실행기를 1급으로 유지하려면 필수), 파이프라인 모드·COPY·t-string을 지원한다. asyncpg는 빠르지만 async 전용이라 sync 실행기를 만들 수 없다.
- 의존성: libpq를 번들하지 않은 `psycopg[pool]>=3.3`. 애플리케이션이 `psycopg[binary]`나 시스템 libpq 14+를 설치한다([ADR-0013](../adr/0013-psycopg-driver-replies.md)). 러너 때문에 `anyio`가 더해진다(#19).

**MySQL: 지원 계획 있음, 시점 미정**
- 결정: 컴파일러의 방언 계층 위에 MySQL(및 MariaDB) 방언을 추가할 계획이다. 시점은 PostgreSQL 구현이 안정화된 뒤 정한다.
- 현실적 제약: MySQL은 여전히 `RETURNING`을 지원하지 않고, 지원 요청 버그가 8.x·9.x 대상으로 열려 있다. 데이터 수정 CTE도 없다. 반면 MariaDB는 10.5부터 `INSERT … RETURNING`을 지원하고, 13.0 GA에서 `UPDATE … RETURNING`까지 추가했다.
- 그래서 MySQL은 **기능 축소 모드**로 지원한다.

| 기능 | PostgreSQL | MySQL에서의 대체 |
|---|---|---|
| 집합 변경 + outbox 한 문장 | 데이터 수정 CTE | `SELECT … FOR UPDATE`로 대상 ID 확보 → `UPDATE` → outbox `INSERT` (왕복 3회) |
| 청크 갱신 충돌 행 식별 | `UPDATE … RETURNING` | 선행 `SELECT … FOR UPDATE` 후 비교 |
| 로드 계획 한 번에 전송 | libpq 파이프라인 | 순차 실행 (또는 multi-statement, 드라이버에 따라) |
| 일관성 토큰 | WAL LSN | GTID |
| 기본 SERIALIZABLE | SSI (낙관적, 40001 재시도) | InnoDB는 잠금 기반이라 특성이 다름 → MySQL 기본값은 별도 결정 |
| 재귀 로드 | 단계 제한이 있는 `WITH RECURSIVE … UNION` | 같다 (8.0+) |

- 아직 정하지 않은 것: MySQL 드라이버(sync·async 둘 다 필요), MySQL에서의 기본 격리 수준, MariaDB를 MySQL과 같은 방언으로 묶을지 분리할지.

**trio: 미지원, 자체 wire protocol: 하지 않음**
- 근거: psycopg 공식 문서는 asyncio 인터페이스와 gevent 지원을 다룬다. anyio 지원 PR이 제안된 적은 있지만, 메인테이너는 후원 없이는 Trio 지원 작업을 하지 않겠다고 밝혔다. trio 전용 드라이버는 triopg(유지보수 중단 공지)와 순수 Python 구현인 pgtrio 정도라 기반으로 삼기 어렵다.
- 그래도 anyio API로 작성하는 이유: cancel scope와 shield라는 취소 의미론 때문. 백엔드는 asyncio로 고정.

**free-threaded Python**
- 결정: 코어(sans-IO, 불변 스냅샷)는 3.14t를 CI 대상에 포함. sync 실행기 + 스레드 조합의 공식 지원은 psycopg-binary가 free-threaded 휠을 내는 시점으로 미룬다.
- 근거: 2026-11-24 PyPI 확인 결과 psycopg-binary 3.3.9는 cp310~cp315 휠만 있고 free-threaded(`cp3xxt`) 휠은 없다. asyncpg 0.32.0은 cp314t 휠을 제공한다.

---

## 9. 실험 계획 (프로토타입 전에 확인할 것)

다섯 차례의 리뷰를 거치며 지적이 점점 구현 세부로 내려왔다. 남은 질문은 문서로는 답이 나오지 않고 실험으로만 답이 나온다. 특히 SSI 상호작용은 리뷰어와 설계자 모두 문서 위에서 같은 종류의 실수를 반복했다. 그래서 다음 네 실험을 구현보다 먼저 한다.

### 9.1 타입 스텁 스파이크 (최우선)
§4 문법 전체가 여기에 달려 있다. 구현 없이 스텁만으로 §11.8의 통과·실패 파일을 pyright와 mypy에 돌린다. 결과: [스파이크 0001](../spikes/0001-type-surface.md)(세 차례 독립적으로 재현함. round 3 이후에 추가한 프로브는 재현되지 않았다고 기록함), ADR-0003, ADR-0004. 후속: [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md)(독립적으로 재현함)이 owned 자식의 부모가 채우는 키(#49)와 비교 피연산자(#51)를 확인한다.
- [x] `Col[T]`: 클래스 접근 `Column[T]`, 인스턴스 접근 `T` - 성립. 클래스 접근은 이제 `Column[Owner, T]`(ADR-0004)
- [x] 생성자: `__set__(self, instance: Never, value: T)`로 생성자 파라미터 타입은 얻고 대입은 막히는가. 안 되면 생성된 모듈의 타입 붙은 생성 함수로 - `Entity` 기반 클래스 위에서 1단계로 성립. 생성은 `Order(...)`(ADR-0003)
- [x] `with chain(a, b) as (c, a, b)`: TypeVarTuple로 각 이름의 타입이 유지되는가 - 성립
- [x] `bind`: ParamSpec으로 이름·타입 검사, `INJECTED` 기본값 생략 - 성립(`INJECTED` 기본값에 대한 seal 규칙은 #48에서 결정, §4.5)
- [x] 임베디드 경로(`Order.total.amount`)와 값 객체 연산(`Wallet.balance.add(Decimal)`) - 쓰인 그대로는 불가. 소유자 타입 컬럼과 `Order.total.path(Money.amount)`는 성립하고, 증감은 경로를 거친다(ADR-0004)
- [x] `StepResult`끼리 `+`가 에러인가, Finder 인자 타입 - 성립

### 9.2 SSI 동시성 실험
실제 PostgreSQL에서 동시 실행으로 거짓 충돌(직렬화 실패) 비율을 잰다. 결과: [스파이크 0003](../spikes/0003-ssi-internal-tables.md)(세 차례 독립 재현); 계속 커지는 엔티티 키: [ADR-0007](../adr/0007-ever-increasing-entity-keys.md)(Proposed).
- [x] 실행 ID `run_claim` INSERT(uuid7)만으로는 거짓 충돌이 생기지 않는가 (INSERT의 유니크 검사가 읽기 잠금을 만들지 않는다는 가정) - 성립: 내부 테이블에 읽기 잠금이 없고(재사용·경합 키 포함), 부하에서 직렬화 실패가 없다
- [x] 대조군: "조회 후 INSERT", "INSERT 후 UPDATE" 방식에서 실제로 충돌이 나는가 (규칙의 근거 확인) - 부분 성립: 조회 후 INSERT는 시도의 72-78 %가 실패하고, INSERT 후 UPDATE는 같은 기제로 충돌하지만 시도의 약 0.1 % 이하다
- [x] 작업 ID를 실행 ID로 쓴 `run_claim` 펜싱(동시 완료 시 대기·23505 거동), inline 프로젝션의 재시도율 - 성립: 두 번째 claim은 기다렸다가 상대가 커밋하면 23505, 롤백하면 진행한다(`run_claim`을 읽지 않는 한); 서로 겹치지 않는 프로젝션 키는 재시도를 늘리지 않고, 인기 키는 늘린다(Zipf에서 시도의 약 27 %, 키 하나면 80 %)
- [x] 테이블이 작은 초기 상태(테이블 단위 잠금)에서의 거동 - 부분 성립: 릴레이션 단위 잠금은 크기가 아니라 순차 스캔 계획(작거나 빈, ANALYZE된 테이블)에서 생기며, 내부 테이블은 영향을 받지 않는다
- [x] 대표 워크로드에서 SERIALIZABLE 기본값의 처리량·재시도율 (REPEATABLE READ + version 대비) - 성립: 균등 접근에서 REPEATABLE READ 처리량의 약 10 % 이내, 커밋당 시도 1.007회 이하; 편중 접근의 재시도는 대부분 두 수준이 함께 겪는 같은 행 충돌이며, REPEATABLE READ는 write skew 불변식을 깼다
- [x] 핫 로우 한 행([ADR-0005](../adr/0005-hot-rows-under-serializable.md)): `lock="for_update"` 유무에 따른 재시도율, `RetryExhausted` 비율, `57014` 비율을 내구성 프로필에서 잰다 - 측정: 워커 8 / 32 / 64에서 시도의 약 31-41 / 75-78 / 90 %가 실패하고 커맨드의 7-10 / 35-41 / 64-69 %가 `RetryExhausted`로 끝나며, `lock="for_update"` 유무와 무관하다. 2초 타임아웃에서 `57014`는 없었다. 진짜 핫 로우를 위한 ADR-0005 후보들의 비교는 9.2에 포함되지 않으며, 이 측정을 기준선으로 쓰는 #64가 맡는다

### 9.3 MetaData → Alembic 왕복
엔티티 레지스트리를 SQLAlchemy `MetaData`로 변환해 Alembic autogenerate가 다음을 손실 없이 왕복하는지 본다. 결과: [스파이크 0004](../spikes/0004-alembic-round-trip.md)(pg-researcher가 독립적으로 재현함) - 부분적으로 성립하며, 이 결과로 바뀐 결정은 없다. 남는 선택 중 #25의 것은 [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md)가 정했고, 나머지는 #70의 몫이다(§8.5, §9.6).
- [x] `renamed_from` 힌트 (`process_revision_directives`로 drop+add → rename 변환) - 부분적으로 성립. 재작성이 다운그레이드를 직접 만들고 rename을 맨 앞에 두면 컬럼 rename은 왕복된다. 테이블 rename은 테이블 이름에서 파생된 이름(기본 키, 명명 규칙으로 이름 붙인 유니크 제약, PostgreSQL 18의 NOT NULL 제약)을 남긴다
- [x] 람다로 선언한 `Check` - 부분적으로 성립. 테이블과 함께 만들어지지만, 기존 테이블에서의 변경은 Alembic의 opt-in `checkconstraint_byname`을 쓰고 이름이 식과 함께 바뀔 때만 감지된다
- [x] `version` 트리거 - Alembic 자체의 확장 지점으로 성립. Alembic만으로는 트리거도 함수도 보지 못한다. `alembic_utils`는 읽어 보았으나 필요하지 않았다
- [x] 표현식·부분 인덱스 - 부분적으로 성립. 거짓 차이가 없고 식 변경은 감지되지만, 같은 이름에서 `WHERE`만 바뀐 경우는 감지되지 않는다
- [x] 프레임워크 내부 테이블(특히 파티션) - 성립하지 않음. 마이그레이션 밖에서 만든 파티션은 drop 대상으로 제안되고 다운그레이드는 이를 다시 만들지 못한다. 파티션 방식과 `xid8`은 비교되지 않는다

### 9.4 실제 유스케이스 10개를 이 문법으로 옮기기
각각 설계의 다른 부분을 시험하도록 골랐다. 종이에 옮겨지지 않는 게 나오면 문법을 고친다. 결과: [스파이크 0002](../spikes/0002-use-cases-on-paper.md) - 부분적으로 성립하며, 이 결과로 바뀐 문법은 없다. 유스케이스 셋은 결정이 필요하고(루트 삭제, 다른 인자로 멱등 키를 재사용하는 경우), 나머지는 우회책을 안고 있으며(집합 로드, `Load.after` 결과에 대한 로드, 중첩 로드 경로, 의존 로드에 대한 `bind` 규칙, 커밋 배치 안의 `insert_all`), 핫 로우 탈출구는 PostgreSQL에서 성립하지 않는다(ADR-0005, 수락됨). 판정은 스파이크의 것이고 architect 서브 에이전트가 검토했다(두 차례 끝에 합의). 타입 검사는 type-reviewer가, 데이터베이스 관찰은 pg-researcher가 재현했으며 바뀐 판정은 없다(타입 발견 하나가 정정되었고 데이터베이스 사실에는 조건이 붙었다. 보고서의 Reproduction 참고).

| # | 유스케이스 | 시험하는 부분 | 결과(스파이크 0002) |
|---|---|---|---|
| 1 | 결제 | 멱등 키, 실행 ID | 표현 불가: 다른 인자로 재사용한 키가 저장된 결과를 받는다 |
| 2 | 환불 | 의존 로드(`Load.when`/`after`) | 표현됨, 어색함: 컬럼 대 컬럼 `match`를 쓴 `Load.when`은 타입 에러이고(#51. 스파이크 0006 이후 허용됨), 의존 로드 파라미터는 기본값이 없으면 `bind`에 넘겨야 한다 |
| 3 | 쿠폰 적용 후 결제 | `chain` | 표현됨, 어색함: `chain`은 쓰인 그대로 성립한다. "이 고객이 썼는가?"가 관계를 필요 이상으로 읽는다 |
| 4 | 재고 예약 | 핫 로우, 비관적 락 프로필 | 표현됨, 어색함: 재고 행을 선언할 수 없고(호출자가 미리 읽음), `lock="for_update"`도 여전히 40001로 끝난다(ADR-0005) |
| 5 | 좌석 예약 | write skew, SERIALIZABLE | 표현됨, 어색함: write skew는 SERIALIZABLE이 막는다. 가용성 조회가 관계 전체를 필요 이상으로 읽는다 |
| 6 | 주문 병합 | 같은 타입 파라미터 둘, `Load.after` | 표현 불가: 루트 행을 삭제하는 방법이 없다 |
| 7 | 미결제 주문 일괄 만료 | 집합 변경, `emit_each` 순서 번호 | 표현됨, 주문마다 유스케이스 하나로 해야 해서 어색함. 집합 변경으로는 표현되지 않는다 |
| 8 | 계좌 이체 | 원장, 교환 가능한 증감 | 표현 불가: 1과 같은 키 재사용 문제. 한 행에 몰리는 증감은 여전히 충돌한다(ADR-0005) |
| 9 | 프로필 편집 | `expected_version`, `owned` 자식 | 표현됨 |
| 10 | 결제 승인 알림 | `@process`, 작업 파이프라인, 외부 멱등 키 | 표현됨, 어색함: 알림은 `then`이 아니라 두 번째 `@process`다 |

### 9.5 그 밖의 측정
- [x] 파이프라인 효과: 로드 단계를 한 왕복에 보낼 때와 순차 실행 대비 지연 (로컬 / 리전 간) ([스파이크 0016](../spikes/0016-prototype-measurements.md), #28: 클라이언트와 서버 사이가 1 ms일 때 3.0~3.8배, 멀리서는 3.5~5배, 같은 기계에서는 약 2배 빠르다)
- [x] 불변 스냅샷 + `.set` 연산과 이동 표시의 오버헤드 ([스파이크 0016](../spikes/0016-prototype-measurements.md): 로컬 DB에서 유스케이스 호출은 명령의 5~9 %이고, DB가 빠를수록 비중이 커진다)
- [ ] 읽기 추적(§10.8)의 오버헤드: 아직 만들지 않아 스파이크 0016에서 잴 수 없었다. 만들 때 잰다
- [x] `Load.after`가 실제로 얼마나 자주 필요하고 왕복을 몇 단계 늘리는지 ([스파이크 0016](../spikes/0016-prototype-measurements.md): 스파이크 0002의 유스케이스 열 개 중 셋, 각각 한 단계)
- [ ] `.set(Column.to(...))`의 장황함이 실사용에서 수용 가능한지 ([스파이크 0016](../spikes/0016-prototype-measurements.md)의 측정: 같은 함수를 속성 대입으로 쓸 때의 1.4배 토큰. 판단은 메인테이너의 몫이다)
- [ ] 실행 ID·작업 테이블의 쓰기 증폭과 정리 비용 (#6에서 나눔: 실행 ID 테이블 #72, [스파이크 0013](../spikes/0013-run-id-table-cleanup.md): 파티션 없이 묶음 `DELETE`, outbox 로그 #73, [스파이크 0014](../spikes/0014-outbox-log-cleanup.md): 파티션 없이 `PRIMARY KEY (xid, seq)`가 유일한 인덱스, 작업 테이블 #32, [스파이크 0017](../spikes/0017-job-table.md): 테이블 하나, 앞선 작업을 기다리는 작업은 뒤로 빼 둠. 재현에서 결함 셋과 잘못된 한계 하나가 나와 고쳤고, 고친 형태는 아직 재현하지 않았다)
- [x] seal 시간 (유스케이스 수백 개 규모) ([스파이크 0016](../spikes/0016-prototype-measurements.md): 유스케이스 500개에 약 60 ms, 선형)
- [ ] 엔티티 키 생성기([ADR-0007](../adr/0007-ever-increasing-entity-keys.md), 결정 전에; #65): 기본 키 인덱스가 `shared_buffers`의 약 1배와 10배일 때 uuid4와 uuid7의 INSERT 속도와 INSERT당 WAL 바이트; 계속 커지는 키의 거짓 충돌 창(스파이크 0003 C3에서 읽는 행을 INSERT N건만큼 묵혀 가며); 실제 외래 키가 있는 "부모와 자식 생성" 부하(스파이크 0003 A7을 동시 실행으로)에서 uuid7과 uuid4의 40001 비율과 `RetryExhausted` 비율

### 9.6 1차 범위 (결정됨, #6)
범위가 넓다는 지적을 반영한 제안에서 출발했고, 메인테이너가 2026-11-26에 #6에서 §9.1-9.4의 판정과 그로부터 나온 결정 이슈의 권고를 보고 확정했다. 1차는 처음으로 동작하는 `app.run`을 기준으로 둘로 나눈다. 어떤 부분이 아직 열려 있는 결정 이슈에 달려 있으면 그 이슈의 결정을 따른다.
- **Phase 1a - Core execution path**: 순수 유스케이스와 실행 엔진, PostgreSQL 방언, 실행 ID(#9-#22), 그다음 릴리스 파이프라인과 동작하는 0.0.1(#44, #30).
  - 종료 조건: [스파이크 0002](../spikes/0002-use-cases-on-paper.md)의 유스케이스 6(주문 병합, 루트 삭제), 8(계좌 이체, 새 루트 INSERT), 9(프로필 편집)가 PostgreSQL 위 통합 테스트로 로드 배치 1회와 커밋 배치 1회 안에서, 재시도와 실행 ID를 갖춘 SERIALIZABLE로 통과한다.
  - 그것이 막고 있는 구현 이슈보다 먼저: #49와 #51을 위한 타입 스파이크(완료: [스파이크 0006](../spikes/0006-parent-fk-and-column-operands.md))와 #9의 비교 결정을 위한 타입 스파이크([스파이크 0008](../spikes/0008-null-comparison-shapes.md)); 결정 #48, #54, #57, #58, #59, #60, #61, #63, #76, #91과 #48, #57, #59, #60의 형태를 위한 별도 타입 스파이크(완료: [스파이크 0007](../spikes/0007-phase-1a-type-shapes.md); 메인테이너가 2026-11-26에 `owns_many`, 새 루트의 owned 자식에 대한 후보 B, `Entity.where`의 필수 술어를 정했다. 첫 번째 후속 ADR인 [ADR-0010](../adr/0010-writes-beyond-set.md)(2026-11-26 수락, `.set` 너머의 쓰기, #57과 #60)은 §4.2-4.4 / 4.6 / 4.8 / 4.12 / 8.2 / 8.3 / 10.7 / 10.12를 바꾸고 1a 종료 조건의 유스케이스 6, 8, 9를 막고 있다. 두 번째인 [ADR-0011](../adr/0011-row-set-loads.md)(2026-11-26 수락됨, #59)은 §4.7과 §8.2의 의존 로드를 바꾸고, 상수 술어를 쓴 부분 `.where` 로드는 유지한다), 그리고 이 결정들이 요구하는 ADR(그중 하나는 #61의 실행 예산); #65 이후의 ADR-0007; #63이 스키마를 고정하기 전에 실행 ID 테이블의 정리 비용(#72). 이 결정들이 구현 이슈에 더하는 것은 각 결정을 따른다.
  - `expected_version`, `VersionMismatch`, owned 자식 변경 시 루트 `version` 증가는 #11, #13, #15, #17에 속한다. (#23 전까지는 이벤트를 내는 유스케이스를 실행할 때 거부했다.)
- **Phase 1b - Events, queries and tooling**: inline 프로젝션과 outbox 로그(#23), Query 경로(TypedSQL, #24), 스키마 도구(선택 extra, #25, CLI #26), 테스트 키트(#27, 완료), §9.5 측정(#28, 완료), 테스트로서의 문서 예제(#29, 완료). 종료 조건: 도입 3단계(§6).
  - 1b에 함께 들어가는 것: 집합 로드 구현(#83, #59와 [ADR-0011](../adr/0011-row-set-loads.md)을 따름. 완료: 스파이크 0002의 유스케이스 3과 5가 PostgreSQL에서 통과한다), #23 전에 outbox 로그의 정리 비용(#73), SSI 부하에서 `53200`의 분류(#74, 완료: [스파이크 0015](../spikes/0015-ssi-out-of-memory.md), [ADR-0022](../adr/0022-retry-when-ssi-has-no-room.md)).
  - 1차의 스키마 도구([스파이크 0004](../spikes/0004-alembic-round-trip.md)): 왕복되는 것은 Alembic이 생성한다(생성, 컬럼 추가·삭제, 타입 변경, `version` 트리거). 제약·인덱스 이름 규칙은 1b에서, 첫 이름이 만들어지기 전에 정한다. Alembic이 보지 못하는 것은 shadow 스키마 카탈로그 diff가 보고한다. `platina migrate`를 쓰는 프로젝트에서는 `platina check`가 CI에서 이를 실행하며, Platina가 마이그레이션하지 않는 DB의 선언된 테이블도 검사할 수 있다. rename, 바뀐 CHECK나 부분 인덱스는 손으로 쓰는 마이그레이션이고 drift 보고가 이를 잡는다. 내부 테이블은 #63을 따른다([ADR-0009](../adr/0009-internal-tables-owned-by-the-core.md): 전용 스키마의 버전 붙은 SQL, #72 이후에만 제공).
  - `platina gen`은 기존 DB를 스키마 소스로 받는다(#24, `--existing`).
- **2차**: async 프로젝션(#31, 완료), `then`·`@process`와 작업 파이프라인(#32, 완료), 배치 유스케이스와 집합 변경(#33. 집합 단위 삭제와 `insert_all`은 [ADR-0010](../adr/0010-writes-beyond-set.md)를 따른다), 마이그레이션 충실도(rename, 파생 이름, CHECK·부분 인덱스 변경, #70), `platina pull`(#71). 1차에는 외부 세계와의 경계가 없다. 스파이크 0002의 유스케이스 넷에 필요한 `@process` 핸들러는 여기서 들어온다.
- **이후**: MySQL·MariaDB 방언, saga 헬퍼, free-threaded 공식 지원, 사용자 정의 컬럼 타입의 공개 선언 API(#88), 숫자 타입이 다른 컬럼끼리 비교하기 위한 명시적 캐스트(#89)
- `platina pull`이 들어오기 전까지 도입 0단계(§6)는 조회 경로뿐이고, 손으로 쓴 엔티티는 drift 검사로 기존 스키마와 대조한다. §6은 최종 상태를 설명한다.

### 9.7 기타
- [x] 이름 확정: Platina (§8.1)

---

## 10. 내부 아키텍처 (코드베이스 설계)

### 10.1 원칙: ORM 자신도 철학을 따른다

사용자에게 요구하는 규칙을 Platina의 코드베이스에도 똑같이 적용한다.

> **IO 없는 코어(functional core)와 IO만 하는 얇은 껍데기(imperative shell).**

- **코어**: 스키마 레지스트리, 표현식 AST, 로드 계획, ChangeSet, 커밋 플래너, SQL 컴파일러, 실행 엔진. 소켓·드라이버·이벤트 루프를 import하지 않는다.
- **껍데기**: sync/async 실행기, psycopg 드라이버 어댑터, CLI, 프레임워크 통합.
- 이 경계는 리뷰가 아니라 **import-linter 계약으로 CI에서 강제**한다(§10.4). 사용자에게 권하는 도구를 우리가 먼저 쓴다.

### 10.2 참고한 내부 구조

| 출처 | 내부 구조 | 가져오는 것 | 피하는 것 |
|---|---|---|---|
| psycopg 3 | 네트워크 코드를 기다려야 할 때 yield하는 제너레이터로 작성하고, sync/async 차이는 `wait()` 함수에만 둔다. 상위 API의 sync 코드는 async 코드의 AST에서 자동 생성하고, CI에서 어긋남을 검사한다 | 실행 엔진을 **제너레이터 기반 상태 기계**로. 얇은 공개 API 층은 async→sync 자동 생성 | |
| SQLAlchemy | 1.4부터 SQL 컴파일 결과를 캐시 키로 캐싱. 캐시 키를 만들지 못하는 구성 요소는 경고가 나고 성능이 크게 떨어진다 | 컴파일 캐시 | 캐시 참여를 구성 요소별로 opt-in해야 하는 구조. 우리 AST는 **불변이라 구조적 해시가 기본으로** 생긴다 |
| SQLAlchemy | 서드파티 방언용 "dialect compliance suite"와, 방언별 지원 여부를 표시하는 `Requirements` 클래스 | 방언 **능력(capability) 플래그** + 호환성 테스트 스위트 (MySQL 방언 추가 시 필수 관문) | |
| Hibernate | ActionQueue가 쓰기 지연 DML을 모아 두었다가 flush 때 정해진 순서로 실행, 덕분에 배칭이 자동 적용됨 | 커밋 플래너가 변경을 모아 **정렬 + 배치**로 실행 | 고정 순서 (컬렉션 교체 시 유니크 위반). 우리는 의존성 그래프 |
| Ecto | Adapter behaviour가 어댑터의 최소 API를 정의하고, 조회 등은 `Ecto.Adapter.Queryable` 같은 별도 behaviour로 나뉜다 | 드라이버·방언 인터페이스를 **능력별 작은 Protocol**로 분리 | |
| Prisma | (설계 노트 §2) 사이드카 쿼리 엔진 → 순수 TS로 이전 | | 별도 엔진 프로세스. 우리는 전부 in-process |
| Django | 모델 메서드가 바로 DB를 치고, 시그널이 전역 부수효과로 연결됨 | | 전역 시그널. 확장은 명시적으로 등록한 플러그인만 |

### 10.3 패키지 구조

```
platina/
├── core/                    # ── IO 없음 (import-linter로 강제) ──
│   ├── model/               # 선언: Entity·@value·@event, 필드 지정자, 필드 디스크립터(Column[Owner, T] / T), @usecase·@step, Repository, 로드 선언(Load/Profile/when/after/recursive), `Registry`, seal의 순수 검사
│   ├── schema/              # 고정된 엔티티 메타데이터: 필드, 관계, 평가된 Check·Index 식, 타입 매핑, seal된 엔티티 맵; Id
│   ├── expr/                # 불변 표현식 AST (frozen dataclass + slots), 구조적 해시
│   ├── snapshot/            # 스냅샷 저장소와 상태(새 / 로드됨 / ref / chain 뷰), 이동 표시, 호출 컨텍스트
│   ├── changes/             # 필드 연산(.to/.add/items.add…), RowSet, Bound, 단계 내 +, chain, 최종 차이 계산
│   ├── plan/                # 로드 경로, seal된 로드 계획과 그 단계 DAG, 실행 옵션, seal된 유스케이스 기록
│   ├── planner/             # 커밋 플래너: 의존성 그래프 → 위상 정렬 → 배치
│   ├── engine/              # 실행 엔진: Command를 yield하는 상태 기계 (재시도·백오프 포함)
│   └── errors.py            # 예외 계층 (구조화된 필드 포함)
├── sql/                     # ── IO 없음 ──
│   ├── compiler/            # AST → SQL 공통 부분, 컴파일 캐시
│   └── dialects/
│       └── postgresql/      # 능력 표, PostgresCompiler; PG 방언 (MySQL은 나중에 여기 형제로)
├── app/                     # ── 껍데기 ── App, seal 조립, run/query (ADR-0001)
├── runners/                 # ── 껍데기 ──
│   ├── async_.py            # anyio + 드라이버 AsyncSession (원본)
│   └── sync_.py             # async_.py에서 자동 생성 (직접 수정 금지)
├── drivers/                 # 드라이버 계약(능력 Protocol, 문장 형태, 응답), SQLSTATE → 예외 매핑. psycopg 없음 (ADR-0013)
│   └── psycopg/             # psycopg를 import하는 유일한 곳: 연결 풀, 파이프라인, COPY, 풀별 타입 어댑터
├── outbox/                  # 이벤트 로그, 소비자 체크포인트(xid 워터마크), 프로젝션·process·then 디스패처
├── migrate/                 # [extra] seal된 엔티티 맵(core/schema) → SQLAlchemy MetaData 변환, Alembic 연동, drift 검사
├── codegen/                 # TypedSQL 타입 추론, platina pull, import-linter 계약 생성
├── testing/                 # 사용자용 테스트 키트 + 방언 호환성 스위트
├── integrations/fastapi/
└── cli/                     # platina check / gen / migrate / pull / contracts
```

코어의 하위 패키지가 서로를 import하는 순서는 [ADR-0012](../adr/0012-layering-inside-the-core.md)(#9)가 정한다. 선언(`model`)과 엔진은 맨 위에서 서로 독립인 형제이고, 값은 가운데, 고정된 메타데이터(`schema`)와 AST(`expr`)는 아래에 있다. 10.9의 `SealedRegistry`는 그것을 만드는 `app`에 있으므로, `app` 아래의 패키지는 그 코어 부분(`schema`의 엔티티 맵, `plan`의 seal된 유스케이스 기록)을 받는다. 방언 포트(`Dialect`, `CompiledSQL`, `DialectCapabilities`)는 유일한 호출자인 `engine`에 있다. 로드 계획과 커밋 플래너는 데이터를 내놓을 뿐 방언을 모른다(#16).

### 10.4 레이어 규칙

```toml
# pyproject.toml — Platina 자체 저장소의 계약
[[tool.importlinter.contracts]]
name = "platina layers: shell -> core only"
type = "layers"
containers = ["platina"]
exhaustive = true            # platina의 모든 직속 패키지가 레이어에 있어야 함
layers = [
    "cli | integrations | testing",
    "app",                   # App, seal 조립 (ADR-0001)
    "runners | outbox | migrate | codegen",
    "drivers",
    "sql",
    "core",
]

# 코어 내부 (ADR-0012). TYPE_CHECKING import도 센다
[[tool.importlinter.contracts]]
name = "core layers: declarations | engine -> values -> metadata (ADR-0012)"
type = "layers"
containers = ["platina.core"]
exhaustive = true
layers = [
    "model | engine",        # 선언 | 엔진: 서로 독립인 형제
    "planner | plan",
    "changes",
    "snapshot",
    "schema",                # 고정된 엔티티 메타데이터, 타입 매핑, 평가된 검사와 인덱스
    "expr",                  # AST, Pred, ColumnRef
    "errors",
]

[[tool.importlinter.contracts]]
name = "core: declarations never import the commit planner (ADR-0012)"
type = "forbidden"
source_modules = ["platina.core.model"]
forbidden_modules = ["platina.core.planner"]
```

- import-linter는 우리 패키지 사이의 레이어만 검사한다. 영역마다 어떤 *외부* 모듈을 쓸 수 있는지는 `tools/guards/archlint.py`가 강제한다: 코어(`core`, `sql`)는 허용 목록에 있는 표준 라이브러리 모듈만 import하고(그래서 psycopg, anyio, asyncio, socket, threading, time, random, os, logging, sqlalchemy, alembic 등은 쓸 수 없다), `async`가 없으며, 시계나 난수 ID 함수를 부르지 않는다. psycopg는 `drivers.psycopg`에서만(`drivers`의 드라이버 계약과 SQLSTATE 매핑은 psycopg를 import하지 않는다, ADR-0013), SQLAlchemy와 Alembic은 `migrate`(선택 extra)에서만 import한다.
- `time`까지 금지하는 이유: 백오프 대기조차 코어가 직접 하지 않고 `Sleep` 명령으로 요청한다. 덕분에 엔진 테스트가 실제 시간을 쓰지 않는다. 시간이나 우연에 따라 달라지는 값은 코어 안에서 만들지 않는다. 시계는 `Now` 파라미터로(§4.5), 지터용 난수는 엔진 인자로, 새 ID는 주입된 ID 소스에서 받는다(ADR-0002).

### 10.5 실행 엔진: sans-IO 상태 기계

엔진은 IO가 필요할 때마다 **명령(Command)을 yield**하고, 결과(Reply)를 받아 진행하는 제너레이터다. 실행기는 명령을 실제 IO로 바꿔 주는 루프일 뿐이다.

```python
# core/engine/commands.py   (`bounded`: 명령 전에 실행의 마감을 적용하는지 여부. ADR-0008)
@dataclass(frozen=True, slots=True)
class Pipeline:     statements: tuple[CompiledSQL, ...]; bounded = True   # 로드 단계 하나. 첫 번째는 트랜잭션을 시작하고 예산을 걸고 실행 ID를 선점한다
class CommitBatch:  statements: tuple[CompiledSQL, ...]; bounded = True   # 예산·쓰기·호출자 키의 결과·xid·COMMIT·LSN (한 왕복). 행 다음에 프로젝션, 그다음 이벤트
class Rollback:     statements: tuple[CompiledSQL, ...]; bounded = False  # 응답을 읽지 않는다. 롤백이 실패한 세션은 닫는다
class ResolveClaim: statements: tuple[CompiledSQL, ...]; bounded = False  # 커밋 도중 끊긴 뒤: BEGIN + claim만. 시도가 아님 (ADR-0008 Decision 6)
class FreshLsn:     statements: tuple[CompiledSQL, ...]; bounded = False  # 트랜잭션 밖에서 xid와 LSN 조회
class Sleep:        seconds: float; bounded: bool = True                  # 백오프. 끝나는 시점(now + seconds)으로 마감을 적용. ResolveClaim 사이의 대기에는 적용하지 않는다
class StoredResult: statements: tuple[CompiledSQL, ...]; bounded = False  # BEGIN READ COMMITTED, run_result 읽기, COMMIT (호출자 키, #22)
# 나중에: Copy (insert_all, 어떤 파이프라인에도 넣지 않음, ADR-0013)

# 실행기의 응답: 사실만
class Ran:             results: tuple[Result, ...]                        # Result(status, rows). 읽지 못한 행은 DatabaseError
class StatementFailed: results; error: DatabaseError; deadline_passed: bool   # 실패한 문장은 len(results)번째
class ConnectionLost:  results; error: DatabaseError                     # 결과가 있으면 그 문장은 실행된 것
class DeadlineReached: ...                                                # 명령을 시작하지 않았다

# core/engine/run.py  (IO 없음). record: core/plan의 seal된 유스케이스 (ADR-0012)
def run_usecase(record, arguments, run_id, settings, sources, entities, dialect
               ) -> Generator[Command, Reply, RunResult]:
    for attempt in count(1):
        try:
            return (yield from attempt_once())              # 아래. 시도가 어떻게 끝났는지를 예외로 알린다
        except Ended as end:                                # 선점됨 / 충돌 / 마감 / 결과 불명
            ended = end
        except Exception:                                   # 사용자 예외, NotFound, 23503 등은 그대로 나간다
            yield from rollback()
            raise
        yield from rollback()                               # 트랜잭션이 열려 있을 수 있을 때만
        match ended:
            case Claimed():                                 # claim의 23505: 이 ID의 실행이 이미 커밋됨
                return ...                                  # 작업: already_done. 호출자 키: 저장된 결과 또는 IdempotencyKeyReuse. 자동 ID: 에러
            case Deadline():                                # DeadlineReached, 또는 COMMIT 전 예산 때문에 난 57014
                raise RunTimeout(stage=...)                 # 재시도하지 않음
            case Conflict():                                # 40001 / 40P01, SSI의 53200, on_unique일 때의 23505
                require_attempts(attempt)                   # RetryExhausted
                if (yield Sleep(backoff(attempt))) is DeadlineReached: raise RunTimeout(stage="backoff")   # 원인은 마지막 충돌
            case Unknown():                                 # COMMIT의 응답 전에 연결이 끊김
                if (yield from committed_after_all()):      # ResolveClaim. 23505면 커밋된 것
                    return ...                              # 메모리의 결과 + 새 LSN
                require_attempts(attempt)                   # 커밋되지 않음: BEGIN과 claim부터 정상 시도

def attempt_once():
    values = {**arguments, **now}                           # Now는 시도마다 새 값
    for number, stage in enumerate(record.loads.stages):    # 단계 수는 seal에서 확정
        refs = named_rows(stage, values)                    # Load.after 함수가 여기서 실행된다(순수)
        reply = yield Pipeline(head(number) + reads(stage, refs))   # head: BEGIN, 예산, claim / 예산
        values |= stage_values(stage, refs, reply)          # 행 -> 스냅샷. NotFound, VersionMismatch
    with installed(sources.ids):
        changes = record.invoke(values)                     # 사용자 유스케이스(순수)
    reply = yield CommitBatch(budget, *writes(plan_commit(changes)), xid, COMMIT, lsn)
    return RunResult(...)                                   # COMMIT의 태그는 COMMIT. 그 뒤에 난 오류도 커밋된 것
```

```python
# runners/async_.py  (껍데기: 명령을 IO로 바꾸는 루프. 사실을 보고할 뿐 아무것도 정하지 않는다)
async def drive_async(engine, source, *, usecase, budget=None):
    held = _AsyncHeldSession(source, usecase, Deadline(budget))   # 예산은 여기서부터 센다
    try:
        command = next(engine)
        while True:
            reply = await held.answer(command)
            try:
                command = engine.send(reply)
            except StopIteration as stop:
                return stop.value
    finally:
        engine.close()
        await held.release()                                  # 역시 shield 안에서. 아직 열린 것은 드라이버가 롤백한다

# held.answer(command)
if deadline.stops(command):                                   # 마감 적용 여부는 Command가 정한다. Sleep은 now + seconds에 끝난다
    return DeadlineReached()
if isinstance(command, Sleep):
    await sleep(command.seconds)
    return Ran()
session = ...                                                 # 실행의 세션 하나. 연결이 끊긴 뒤에는 새 세션. 연결을 얻지 못하면 ConnectionLost
statements = deadline.bind(command.statements)                # 남은 밀리초
if isinstance(command, (CommitBatch, Rollback)):
    with shielded():                                          # anyio 취소는 이 뒤에 도착한다
        reply = await session.pipeline(statements)
else:
    reply = await session.pipeline(statements)
return facts(reply)                                           # Completed / Failed / Lost (ADR-0013) -> Ran / StatementFailed / ConnectionLost
```

드라이버는 문장 에러에 예외를 던지지 않으므로 실행기에는 `except psycopg.Error`가 없다. `facts`가 각 fault에 `database_error(fault, usecase=...)`로 타입을 붙이고, 마감이 지났는지를 덧붙인다.

- **스케치에 없는 엔진의 결정**(#17). 유스케이스가 낸 `RelationNotLoaded`에는 유스케이스 이름과, 각 파라미터가 그 엔티티에 대해 선언한 로드를 덧붙인다(§4.13). 취소된 실행은 제너레이터를 닫고, 엔진은 더 요청하지 않는다. 세션을 반납할 때 롤백된다. `Now`, 새 ID, 지터는 실행기가 넘기는 함수 세 개(`Sources`)에서 온다. inline 프로젝션의 본문은 유스케이스 바로 다음에 엔진 안에서 실행된다(`engine/projections.py`, #23).
- **결과 자체를 알아낼 수 없을 때**(#17; ADR-0008 Decision 6): `ResolveClaim`을 최대 8번 시도한다. 사이의 대기는 100ms에서 시작해 두 배씩, 5초까지 늘고 full jitter를 쓰며 마감을 적용하지 않는다. 한 번도 답을 얻지 못하면 실행 ID를 담은 `OutcomeUnknown`으로 끝난다. 그 실행은 한 번 반영됐거나 전혀 반영되지 않았고, 새 ID로 다시 실행하면 중복될 수 있다. `FreshLsn`의 실패는 에러가 아니다. 실행은 이미 커밋됐기 때문이다. 토큰의 위치가 `None`이 되고, 그런 토큰을 받은 조회는 primary에서 읽는다.
- **작업 ID의 커밋이 끊겼을 때**도 claim이 선점돼 있으면 `already_done`이다. 다른 워커가 그 claim을 기다리고 있었을 수 있으므로, 이 실행의 이벤트가 커밋됐다고 하지 않는다.
- **sync/async 의미가 100% 같다.** 둘 다 같은 엔진 제너레이터를 돌린다. 다른 건 루프의 `await`와 shield뿐이다.
- **실행기는 드라이버 예외를 잡지 않는다.** 드라이버(`platina.drivers`)는 왕복 한 번에 응답 하나를 돌려준다. 모든 문장이 실행됐거나, 문장 *i*가 실패했거나(그 앞의 문장은 실행됐고 뒤의 문장은 실행되지 않았다), 연결이 끊겼거나 깨끗하지 않은 상태로 남아 닫혔다(결과가 있으면 그 문장이 실행됐다는 증거이고, 없으면 아무것도 증명하지 않는다). 엔진은 이 응답에서 커밋 결과를 읽으며, `COMMIT` 결과의 태그를 확인한다(중단된 트랜잭션에서 `COMMIT`은 `ROLLBACK`으로 답한다). 에러는 `platina.drivers.errors.database_error`가 매핑하고, 실행기가 여기에 유스케이스를 넘긴다([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- **취소 지점이 명시적이다.** 엔진이 yield하는 곳만이 취소될 수 있는 곳이다.
- **엔진을 DB 없이 테스트할 수 있다.** 미리 준비한 응답을 `send`하면 된다(§11.4).
- 실행기 코드 자체는 psycopg와 같은 방식으로 `async_.py`를 원본으로 두고 `sync_.py`를 생성한다. psycopg 드라이버의 두 변형도 마찬가지다. 사람이 두 벌을 관리하지 않는다. `tools/syncgen.py`는 AST가 아니라 토큰을 다룬다. AST로 하면 주석이 사라지기 때문이다(#19). `make sync-gen`이 모듈을 쓰고, 낡은 모듈이 있으면 `make check`가 실패한다.
- **shield가 막는 것은 anyio의 취소뿐이다**(#19). 네이티브 `task.cancel()`은 커밋 배치를 중단시킨다. psycopg가 문장을 취소하며, 트랜잭션은 그래도 전체가 커밋되거나 전혀 커밋되지 않는다. 취소된 실행의 호출자는 어느 쪽이든 그것을 알 수 없다.
- **취소된 로드는 서버에서도 끝난다**(#19). 취소된 anyio 스코프는 그 안의 모든 `await`을 중단시키므로 psycopg의 뒷정리까지 끊기고, 문장은 열린 트랜잭션 안에서 계속 돌게 된다. 그래서 psycopg가 뒷정리를 시작하는 순간부터 드라이버가 왕복의 나머지를 shield로 감싼다. 길어야 2초이고, 그 뒤에는 연결을 닫는다. 응답하지 않는 네트워크가 호출자를 붙잡아 두면 안 되기 때문이다. 뒷정리 도중에 들어온 네이티브 `task.cancel()`은 막지 못한다. 이때는 연결이 닫히고, 문장은 스스로 끝날 때까지, 예산이 있는 실행이면 그 `statement_timeout`까지 돈다.
- **연결이 끊기면 풀이 유휴 연결을 새것으로 바꾼다**(#19). 페일오버 뒤에는 대개 그것들도 끊겨 있고, 그대로 두면 하나마다 커밋 여부를 알아내려는 엔진의 시도를 한 번씩 쓰게 된다. 살아 있는지 묻지 않고 버린다. 물으면 네트워크가 답할 때까지 기다려야 하기 때문이다. 그 전에 빌려 준 연결이 나중에 끊겨도 다시 바꾸지는 않는다.

### 10.6 SQL 컴파일러: 불변 AST + 방언 능력

- **컴파일된 문장은 `%s` 플레이스홀더로 바인딩하고**, 리터럴 `%`는 항상 `%%`로 쓴다. 드라이버가 빈 시퀀스라도 언제나 파라미터를 넘기므로 이스케이프 규칙이 하나로 유지된다([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- **AST 노드는 `frozen=True, slots=True` dataclass.** 구조적 동등성과 해시가 기본이라, 바인드 값을 뺀 AST 자체가 컴파일 캐시 키가 된다. 사용자 정의 표현식도 노드 규칙만 지키면 자동으로 캐시에 참여한다.
  - **노드 규칙**(#10): 노드의 필드에는 노드, 노드의 튜플, 그리고 문장 텍스트에 속하는 상수(문자열과 bytes, 컬럼·관계 참조, `int`, `bool`, enum 멤버, 클래스, `None`. `float`을 비롯해 그 밖의 것은 안 된다)만 둔다. 바인딩할 값은 모두 `Param`이다. `cache_key.split(node)`은 키와 바인드 값을 나눠 주고, 규칙을 어긴 필드가 있으면 에러를 낸다. 그런 값이 키에 남으면 한 번도 적중하지 않는 캐시가 되기 때문이다. 모든 필드가 노드 자신의 클래스와 함께 키에 들어가므로, 서브클래스가 베이스와 같은 키를 갖는 일은 없다. `IN`에는 `Param` 자체만 두고 그 서브클래스는 두지 않는다.
  - **컴파일러가 지킬 것**(#16): 텍스트는 키에만 의존한다. 즉 바인딩할 값의 어떤 것에도 의존하지 않는다. 타입에도(키가 같은 두 노드가 `int`와 `float`을 바인딩할 수 있다), 크기에도 마찬가지다. 캐스트는 컬럼 타입에서 얻으므로, 곁에 컬럼이 없는 값에는 따로 캐스트가 필요하다. 값은 언제나 지금 손에 있는 노드에서, 필드 순서대로 깊이 우선으로 가져온다. 컴파일 결과는 플레이스홀더마다 그 값의 인덱스를 갖고 있으므로, 텍스트가 값을 다른 순서로 쓰거나 두 번 써도 된다.
  - **`in_`은 배열 하나를 바인딩한다**(리스트로 넘긴다. psycopg는 튜플을 복합 타입으로 바인딩한다). 값의 개수는 0개일 때도 키에 들어가지 않는다. 빈 배열은 어떤 행과도 일치하지 않는다.
  - **불리언 논리**: `where(a, b)`와 `.where(a, b)`는 AND로 묶인다(`And`). `Or`와 `Not` 노드는 있지만 이를 만드는 공개 문법은 아직 없고, 쿼리 문법(#52)과 함께 정한다. `server_now()`는 서버 기본값 전용이며 피연산자가 될 수 없다. 조건식은 시각을 테스트에서 고정할 수 있는 `Now` 파라미터에서 읽는다.
- **컴파일은 방언별 `match` 디스패치.** `PostgresCompiler`가 공통 `Compiler`를 상속하고, 다른 노드만 재정의한다. 컴파일러는 앱 하나에 속한다. seal된 엔티티 맵을 받고 컴파일 캐시를 갖는다.
- **로드 스테이지가 읽는 것**(#16): 파라미터마다, 관계마다 문장 하나이고 함께 보낸다. 관계의 행은 부모 행의 조건으로 찾는다(`WHERE order_id IN (SELECT id FROM orders WHERE number = $1)`. 관계가 가리키는 바로 그 컬럼으로 부모를 지정했으면 `WHERE order_id = $1`). Python이 본 키로 찾지 않으므로 중첩해도 왕복이 늘지 않고 JSON도 필요 없다(Finder의 컬럼으로 지정한 부모가 없어도 그 관계의 행은 읽힐 수 있다. 그런 행은 아무 데도 붙지 않는다). 컬럼은 각자의 타입으로 도착한다. 한 스테이지의 문장들은 같은 스냅샷을 본다. 컬렉션의 행은 `order_by=`, 그다음 키로 정렬하므로 시도마다 순서가 같다. `Load.when`은 원본 행에서 시작하는 `LEFT JOIN`이다. 행이 없으면 조건이 거짓이고, `NULL`로 된 행이면 대상 행이 없는 것이다.
- **커밋 문장이 바인딩하는 것**(#16): 컬럼마다 배열 하나다(`INSERT ... SELECT * FROM unnest($1::uuid[], $2::text[])`, `UPDATE ... FROM unnest(...)`, `DELETE ... = ANY($1)`). 그래서 텍스트가 행 수에 의존하지 않고, 파라미터 65,535개 제한에도 걸리지 않는다.
- **값은 컬럼의 기본 클래스로 바인딩한다**(#16): enum 멤버는 그 값으로, `float` 컬럼의 `int`는 `float`으로, `str`이나 `int`의 서브클래스는 그 클래스 자체로. 드라이버에 어댑터가 필요 없고, 배열의 값은 모두 한 클래스다. 모든 파라미터에는 컬럼 타입에서 얻은 캐스트가 붙는다. `varchar(n)` 컬럼은 `text`로 캐스트한다. `varchar(n)`으로 캐스트하면 긴 값이 조용히 잘리지만, 그대로 저장하면 에러가 나기 때문이다(PostgreSQL은 끝을 넘는 공백만 잘라 낸다). 엔티티의 생성자는 실행 시점에 값을 확인하지 않으므로 커밋이 확인한다. §8.2의 값 검사가 거부하는 값은 임베디드 값 안에 있어도 그 필드를 밝히는 `UsageError`다. 그러지 않으면 캐스트가 `1.9`나 `True`를 `int` 컬럼에 저장한다. `None`은 컬럼의 `NOT NULL`에 맡긴다.
- **식별자는 언제나 따옴표로 감싼다**(`"Users"`와 `"users"`는 다른 테이블이다). `"`는 두 번 쓰고 `%`는 `%%`로 쓴다.
- **방언 차이는 if문이 아니라 전략으로.**

```python
@dataclass(frozen=True)
class DialectCapabilities:
    update_returning: bool          # PG ✓, MySQL ✗, MariaDB 13+ ✓
    data_modifying_cte: bool        # PG ✓, MySQL ✗
    pipeline: bool                  # PG(libpq 14+) ✓
    copy: bool
    ssi: bool                       # 낙관적 SERIALIZABLE

# 플래너는 능력을 보고 전략을 고른다
set_update_strategy = CteWithOutbox if caps.data_modifying_cte else LockSelectUpdateInsert
```

MySQL 지원은 이 전략 몇 개와 방언 컴파일러를 추가하는 일이 된다. 코어 곳곳에 `if dialect == "mysql"`이 퍼지지 않는다.

### 10.7 커밋 플래너 (Hibernate ActionQueue에 해당)

```
ChangeSet
  → RowOp 목록 (Insert / Update / Delete / AggregateDelete / LinkAdd / LinkRemove)
  → 의존성 그래프
       · FK: 부모 INSERT → 자식 INSERT,  자식 DELETE → 부모 DELETE;
           행의 INSERT → FK가 그 행을 가리키게 하는 UPDATE;
           FK를 바꾸거나 비우는 UPDATE → 그 FK가 가리키던 행의 DELETE
       · 유니크 키: 값을 비우는 연산(DELETE, 값 변경) → 같은 값을 차지하는 연산
       · AggregateDelete(루트 테이블, 루트 키) - ADR-0010: 루트 키로 모든 owned 관계와
           루트를 삭제하는 문장 하나 (WITH ... DELETE);
           집계의 테이블을 가리키는 FK를 가진 행의 DELETE, 그런 FK를 바꾸거나 비우는 UPDATE
           → AggregateDelete;
           AggregateDelete → owned 테이블로의 INSERT, 그 유니크 컬럼의 UPDATE. 단 parent_fk 컬럼이
           없는 유니크 제약에 한한다 (플래너가 볼 수 없는 값을 비운다: 자식은 로드되지 않았다);
           X의 테이블이 Y의 테이블을 가리키는 FK를 가지면 AggregateDelete(X) → AggregateDelete(Y)
           (레지스트리에서 얻는다. 행은 로드되지 않았다); 서로 참조하는 집계는 한 문장으로
           합친다 (PostgreSQL 18에서 확인함)
  → 위상 정렬 (동률이면 테이블·연산·컬럼 집합으로 묶이게 정렬)
  → 배치 묶기: multi-row INSERT / unnest UPDATE / DELETE … WHERE id = ANY($1)
  → Pipeline 명령 (COPY는 별도 명령)
```

- 순환이 생기면 `CommitCycle` 에러로 어떤 행·제약 때문인지 보고하고, `DEFERRABLE INITIALLY DEFERRED` 제약을 안내한다. 서로만 기다리는 DELETE들은 순환이 아니다. 한 문장으로 실행한다. 서로를 가리키는 두 테이블(`users.default_address_id`와 `addresses.user_id`)도 순환이 아니다. 간선은 행 사이에 있고, 바뀌지 않은 컬럼은 순서를 정하지 않는다.
- 플래너는 변경이 언급한 행만 알고, 삭제되는 루트의 owned 행은 모른다. 그런 행이 유니크 값을 갖거나 FK의 대상일 수 있으면 간선을 둔다. 그래서 삭제되는 루트를 지나는 `CommitCycle`은 실제 데이터로는 순서가 있었더라도 보고될 수 있다. 결과는 변경에만 달려 있고, 아무도 로드하지 않은 행에는 달려 있지 않다. 변경이 자식을 언급하면 그 루트는 남는 것이므로 어떤 루트의 삭제도 기다리지 않는다. 가능성일 뿐인 대기는 메시지에 그렇게 표시한다. 서로를 가리키는 새 행 두 개도 순환이다. INSERT 하나로 둘 다 쓸 수는 있지만, 이를 위해 INSERT를 합치지는 않는다.
- owned 자식의 쓰기는 루트의 `version`을 루트의 UPDATE로 올리며, 이 UPDATE도 다른 연산과 함께 계획된다. 새 루트의 `version`은 1부터 시작한다. `version`을 비교하는 문장은 없다. 그 일은 SERIALIZABLE이 하고, `expected_version`은 로드할 때 확인했다.
- 대체 공간의 ID(스텁의 ID나 실행 밖에서 만든 엔티티의 ID)가 키나 쓰는 컬럼에 있으면 `UsageError`다: "a test-only ID reached a commit"([ADR-0002](../adr/0002-injected-id-source.md)). 컬럼과 다른 타입의 값도 마찬가지다(§10.6).
- `LinkAdd` / `LinkRemove`는 `many_to_many`와 함께, 집합 변경은 #33에서 들어온다.
- `insert(root, *children)`는 루트의 Insert와 자식마다 하나씩의 Insert이며, FK 간선으로 순서가 정해진다. `root.delete()`는 루트 테이블마다 하나의 `AggregateDelete`이고, 삭제되는 루트들에 걸쳐 배치로 묶인다(`WITH c1 AS (DELETE FROM items WHERE order_id = ANY($1)), c2 AS (DELETE FROM tickets WHERE order_id = ANY($1)) DELETE FROM orders WHERE id = ANY($1)`). 루트가 자기 owned 테이블을 가리키는 FK와 owned 테이블 사이의 FK는 그 안에서 순서가 필요 없다. NO ACTION FK는 문장 전체가 끝난 뒤 검사하기 때문이다. 삭제되는 루트의 owned 자식에 대해 chain의 앞 단계에서 온 RowOp(Update, `remove`에서 온 Delete, `add`에서 온 Insert)는 버려진다. 그 문장이 이를 덮기 때문이다(자식의 `parent_fk`를 바꾸는 연산은 없다: 그 컬럼에 대한 `.to()`는 호출 시점에 `UsageError`다, #9). 한 단계 안의 그런 쌍은 에러이고, 결코 버려지지 않는다([ADR-0010](../adr/0010-writes-beyond-set.md)).
- 플래너는 순수 함수라 속성 기반 테스트의 주 대상이다(§11.3).

### 10.8 스냅샷, ref, 이동 표시

- **엔티티마다 클래스를 생성하지 않고, `Entity`에는 메타클래스가 없다**(메인테이너, 2026-11-30, [스파이크 0010](../spikes/0010-entity-base-shapes.md)에서). 타입 체커가 보는 메타클래스가 있으면 mypy가, 그리고 `**kwargs`를 받는 `__new__`가 있으면 pyright도 테이블 키워드를 검사하지 않는다. `Entity`는 슬롯 하나, `__platina_state__`를 선언하고, 여기에 `core/snapshot`의 frozen 상태를 담는다: 생성한 엔티티는 `NewRow`, 로드한 엔티티나 stub은 `LoadedRow`, ref는 `RefRow`, chain 뷰는 `ViewRow`다. 상태의 컬럼 값은 선언 순서의 튜플이고, 값이 없는 컬럼은 `UNSET`이다. 각 서브클래스는 쓰이지 않는 `__dict__`를 유지하며, `__setattr__`는 결코 여기에 쓰지 않는다. 체커가 보면 안 되는 멤버(`__init__`, `__eq__`, `__hash__`, `__setattr__`, ...)는 `Entity`의 본문 뒤에 설정한다: `__setattr__`가 보이면 두 체커 모두 어떤 속성 대입이든 받아들인다. 엔티티는 객체 동일성(identity)으로 식별되므로, 엔티티의 `copy`, `deepcopy`, `pickle`은 `UsageError`다. 필드 접근은 디스크립터를 거치고, 클래스에서 접근하면 `Column[Owner, T]`, 인스턴스에서 접근하면 `T`를 돌려준다. `Col`은 `__set_name__`에서 자신의 소유자와 이름을 알게 된다. 클래스를 맡는 데코레이터나 베이스(`@value`, `@event`, `Entity`)가 인스턴스 값을 읽는 방법을 한 번 설치하고, 아무도 맡지 않은 클래스의 `Col`은 접근하면 `UsageError`를 낸다. `Column`은 데이터를 드러내지 않고(소유자, 이름, 참조가 없다) 필드의 `__set_name__`이 이를 만들거나, 임베디드 값 안으로 가는 경로라면 `path()`가 만든다(그 `ColumnRef`는 값의 필드를 중첩한다, `ColumnRef(Order, "total", ColumnRef(Money, "amount"))`): 코어는 `column_ref()`로 그 `ColumnRef`를 읽고, 이것이 하위 계층이 쥐는 유일한 형태다. 참조는 던더 이름의 슬롯(`__platina_ref__`)에 있고, 관례상 비공개이며 런타임에 읽는다. 클래스 접근 객체는 불변이라 `copy`와 `deepcopy`는 같은 객체를 돌려준다. 공개 멤버는 연산 `.to()`, `.add()`, `.path()`(§4.4), 여섯 비교 연산자, `in_()`, 그리고 null을 허용하는 컬럼에서는 `is_null()` / `is_not_null()`이다(§4.3). 비교는 `ColumnRef`와 `Param` 값 위의 AST 노드(`Compare`, `InValues`, `IsNull`)를 담은 `Pred`를 만들고, 컬럼은 해시할 수 없으며 진릿값이 없다(§8.2). 관계도 같은 방식으로 동작한다(#9): `Rel` / `Owned`는 `__set_name__`에서 소유자와 이름을 알게 되고 클래스 접근인 `Relation` / `OwnedRelation` / `RelColumn`을 만들며, 코어는 그 `RelationRef`를 `relation_ref()`로 읽는다. `Entity`가 관계를 맡고, 어떤 엔티티도 맡지 않은 클래스의 관계는 접근하면 `UsageError`를 내며, 관계는 상태 밖에 있으므로 동등성, 해시, `repr`, 생성자는 관계를 보지 않는다. 디스크립터는 선언이므로 필드 지정자와 함께 `core/model`에 둔다(#9: 클래스 접근이 다른 코어 패키지를 위한 술어와 연산을 만든다). `core/snapshot`은 디스크립터가 읽는 저장소와 상태를 둔다. #9는 새 엔티티의 `NewRow` 상태와, #11의 `stub`이 채우는 `LoadedRow` 상태를 만든다. `NewRow`는 그 생성자, 동등성, 해시에 필요하기 때문이다. ref, 로드된 관계, chain 뷰, 이동 표시는 #11에서 만든다. `Entity.ref` / `where` / `stub` / `set` / `delete`는 #9가 최종 시그니처로 선언하므로, 예약된 이름을 가진 필드는 타입 에러이자 클래스 생성 에러다. 모두 구현되었다: `ref`, `stub`, 관계 읽기는 #11, `set`과 `delete`는 #13, `where`는 #83에서. 코어의 하위 패키지가 서로를 import하는 순서는 [ADR-0012](../adr/0012-layering-inside-the-core.md)가 정하고, import-linter가 이를 강제한다.
- 새 엔티티의 **ID 소스**는 `core/snapshot`의 `ContextVar`다(ADR-0002, 읽는 쪽은 #9가 만든다). `installed(source)`는 블록 안에서 소스를 활성화하고, 어떻게 빠져나가든 바깥 소스를 되돌린다. free-threaded 3.14t에서 새 스레드는 부모 컨텍스트의 사본으로 시작하므로(`sys.flags.thread_inherit_context`가 1이고, GIL 빌드에서는 0이다. 3.14.7에서 측정), 스레드를 시작하기 전에 설치한 소스는 3.14t에서는 그 스레드 안에서도 활성이고, GIL 빌드에서는 그렇지 않다. 소스는 동기 호출을 감싸서만 설치하고, 엔진 제너레이터의 `yield`를 가로질러 설치하지 않는다(#17). 그래서 테스트는 소스를 픽스처가 아니라 언제나 테스트 본문 안에서 설치한다.
- **ref**는 같은 클래스의 "로드되지 않은" 인스턴스다. 식별 정보(PK나 Finder 키)만 갖고, 필드를 읽으면 `UnloadedReference`를 낸다. 실행기가 로드 계획을 만들 때 ref를 수집한다.
- **새 엔티티**는 아직 값이 없는 컬럼(커밋 전의 `identity` 키, 서버 기본값, `version`, 호출자가 생성한 owned 자식의 부모 키)을 `None`과 구별되는 상태인 값 없음(unset)으로 둔다: 디스크립터는 그런 컬럼을 읽을 때 평범한 `UsageError`(`entity`, `field`, `hint`)를 내고, `__eq__`는 값 없음을 값 없음과만 같다고 보며(#54), `__repr__`은 에러 없이 값 없음으로 보여 준다(#76). 엔진은 호출자가 생성한 객체에 부모 키를 결코 쓰지 않는다. 엔진이 돌려주는 스냅샷(`r.inserted(Item)`, 뒤 `chain` 단계의 뷰)은 변경으로부터 키를 채워 만든다.
- **단계 호출이 하는 일**(#13): `call_step()`은 사용자의 함수를 단계 스코프 안에서 실행하고, 활성 소스가 없으면(테스트의 직접 호출, ADR-0002 Decision 3) 대체 ID 소스를 설치하며, 함수가 생성한 엔티티를 생성한 줄과 함께 모은다. 함수가 반환하면 `Changes`를 돌려줬는지, 생성한 엔티티를 모두 삽입했는지 검사한 다음, 쓴 행의 `@invariant` 메서드를 실행한다(ADR-0016). `@step`과 `@usecase`는 이를 감싼 얇은 래퍼라서, 다른 유스케이스 안에서 직접 호출하거나 `c.run`으로 실행한 유스케이스는 바깥 호출의 소스에서 ID를 뽑는다(#12). seal은 각 유스케이스를 `core/plan`의 기록(이름, 위치, 옵션, 파라미터, 모든 파라미터의 값을 받는 `invoke`)으로 바꾸고, 엔진은 이 기록을 실행한다(#94, #17). 둘 다 평범한 `def`만 받는다. 코루틴, 제너레이터, 클래스는 데코레이터를 적용할 때 `UsageError`다. 어노테이션은 데코레이터가 아니라 seal에서 읽으므로, 나중에 정의되는 클래스를 써도 된다. 호출하면 `StepResult`가 나오고 테스트는 그 `events`를 읽는다. `r.updated`, `r.inserted`, `r.removed`는 테스트 키트와 함께 들어온다(#27).
- **chain 뷰**: `chain(order, wallet)`이 돌려주는 값은 chain의 최신 상태를 가리키는 뷰 객체다(타입상 원래 엔티티). `c.run`에 넘길 때 그 시점의 불변 스냅샷으로 바뀌고, 블록을 벗어나면 최종 상태로 고정되며 `.set`과 `.delete()`는 `ChainClosed`를 낸다.
- **이동 표시**: `chain(order, ...)`은 현재 단계의 `contextvars` 기록에 "이 스냅샷 객체는 이동됨"을 남긴다. 같은 이름 재바인딩으로 대부분의 원본 참조는 구조적으로 사라지고, 이 표시는 chain 전에 만든 별칭을 막는다. 디스크립터가 필드를 읽을 때와 `__eq__`·`__hash__`가 실행될 때 이 표시를 확인해 `MovedSnapshotAccess`를 낸다. 표시는 단계 스코프별이라, 이미 실행 중인 다른 코루틴·스레드가 같은 스냅샷을 쓰는 데는 영향이 없다. 단계 *안에서 시작한* 것은 컨텍스트를 복사하므로 표시를 그대로 갖지만(스레드는 free-threaded 빌드에서만), 단계는 동기이고 그런 것을 시작할 이유가 없다. 중첩된 단계는 자신을 실행하는 단계의 표시를 이어받아 시작하고, 단계 안에서 남긴 표시는 그 단계가 끝나면 사라진다(`step_scope()`, #11).
- **읽기 추적**은 정확성 책임에서 빠졌다. "선언했지만 안 쓴 관계" 경고와 `RelationNotLoaded`의 원인 표시용으로 개발·테스트 모드에서만 켠다.
- 스냅샷은 끝까지 불변이라 스레드 간 공유가 안전하다. 쓰기는 모두 필드 연산 값으로 표현되므로 프록시가 필요 없다.

### 10.9 레지스트리와 seal

- 선언은 아무것도 등록하지 않는다. seal 때 `app`이 `App(modules=[...])`의 모듈을 import하고, 그 모듈들이 정의한 선언(엔티티, 값, 이벤트, Repository, 유스케이스, `Module(...)` 선언)으로 불변 `Registry`를 만든다([ADR-0014](../adr/0014-explicit-registry.md)). seal의 순수 검사는 그것을 인자로 받는다.
- `seal()`은 검증을 모두 통과하면 **불변 `SealedRegistry`**를 만든다. 레지스트리 밖의 클래스는 앱의 일부가 아니다. free-threaded 환경에서도 런타임에 공유되는 메타데이터에 락이 필요 없다.
- seal 검증 단계: ① 엔티티·관계·제약 해석(지연 어노테이션 평가) → ② 로드 계획 해석·컴파일 → ③ 모듈 경계 → ④ 불변식과 집합 변경 충돌 → ⑤ DTO 필드의 타입과 `@query` 메서드의 반환 어노테이션(쿼리의 컬럼은 서술을 만들 때, 그리고 실행할 때 데이터베이스와 비교해 검사한다) → ⑥ DB 카탈로그와의 drift 비교. 데이터베이스가 필요하므로 `seal()`은 실행하지 않고 `platina check`가 실행한다(#26). `platina migrate`를 쓰는 프로젝트의 CI에서는 필수, 코어만 설치한 경우에는 선택이다.
- 단계가 있는 곳(ADR-0001, ADR-0012): 순수 검사(①, ③, ④, ⑤ 중 SQL이 필요 없는 부분)와 그것이 읽는 `Registry`는 `core/model`에 있다. `app`이 seal을 조립해 `SealedRegistry`를 만들고, `SealedRegistry`는 `app`에 있다. 로드 계획은 seal에서 정해지고, 계획의 SQL 텍스트는 처음 쓸 때 컴파일해 캐시한다(#21). seal이 검사하지 않은 잘못이 거기서 새로 나올 수 없기 때문이다. ⑥단계는 껍데기에서 돈다. 그 고정된 엔티티 메타데이터는 `core/schema`의 것이고 seal된 유스케이스 기록은 `core/plan`의 것이다. `outbox`, `migrate`, `codegen`은 `SealedRegistry`가 아니라 이 부분들을 받는다. 공개 이름은 `platina/__init__.py`가 `core`, `sql`, `app`에서만 재수출한다.

### 10.10 확장 지점: 명시적 플러그인

전역 시그널은 두지 않는다. 플러그인은 `App(plugins=[...])`로 명시적으로 등록하고, 인터페이스는 세 종류뿐이다.

| Protocol | 하는 일 | 예 |
|---|---|---|
| `ChangesTransformer` | 커밋 직전 ChangeSet을 다른 ChangeSet으로 변환 (순수) | soft delete(DELETE → `deleted_at` UPDATE), 감사 행 추가 |
| `QueryTransformer` | 로드·조회 AST에 조건 추가 (순수) | soft delete 필터, 테넌트 필터 |
| `Observer` | 실행 결과 관찰 (읽기 전용, 부수효과 허용) | 메트릭, 로그, 트레이싱 |

지금까지 구현한 것은 `Observer`다(#23). `run_ended(report: RunReport)`는 `app.run`마다 끝난 뒤 한 번 호출되며, 취소된 실행도 마찬가지다. 잘못된 호출이라 거부된 것은 실행이 아니다. 보고에는 유스케이스, 걸린 초, 에러, 그리고 트랜잭션을 시도할 때마다 `Attempt`가 있다. `Attempt`는 `outcome`(`committed`, `conflict`, `claimed`, `deadline`, `unknown`, `cancelled`, `failed`. `unknown`은 응답을 잃었고 반영됐는지 알아내지 못한 커밋이다), `sqlstate`, 쓰려던 `projections`, 문장이 실패한 `refused`를 담는다. `COMMIT`에서야 드러난 충돌은 어느 문장의 것도 아니다. 관찰자가 던진 예외는 로그로 남기고, 실행에는 영향을 주지 않는다. `consumed(report: ConsumerReport)`를 가진 플러그인(`ConsumerObserver`, #31)은 소비자가 이벤트 로그를 볼 때마다, 그리고 작업을 가져오지 못할 때마다 호출된다(이때 `projection`은 핸들러 이름이나 `then`이다). 보고에는 `projection`, `outcome`(`applied`, `idle`, `moved`, `failed`, `stopped`), `events`, `seconds`, `error`, `lag`(커밋됐지만 아직 적용하지 않은 가장 오래된 이벤트의 나이), `held`(먼저 시작해 아직 열려 있는 트랜잭션을 기다리는 가장 오래된 이벤트의 나이)가 있다. `job_ended(report: JobReport)`를 가진 플러그인(`JobObserver`, #32)은 작업을 시도할 때마다 끝난 뒤 호출된다. 보고에는 `job`, `handler`, `ending`(`done`, `later`, `dead`), `attempt`, `seconds`, `wait`, `error`가 있다.

변환 플러그인도 순수 함수라 등록 순서대로 결정적으로 적용되고, 단위 테스트할 수 있다.

### 10.11 성능 최적화 경로

- v1은 순수 Python. 행 디코딩은 psycopg의 C 구현이 이미 맡는다.
- 핫 패스(스냅샷 생성, 플래너, 컴파일 캐시 조회)는 작은 인터페이스 뒤에 둔다. 필요하면 나중에 Rust(PyO3) 확장으로 교체한다.
- mypyc는 쓰지 않는다. mypyc는 아직 free-threaded 빌드를 지원하지 않는다. 반면 PyO3는 free-threaded Python용 확장 빌드를 지원한다.

### 10.12 예외 계층

```
PlatinaError
├── SealError                 # 기동 시 검증 실패 (모듈 경계, 불변식, 매핑)
│   └── ModuleBoundaryError   # 다른 모듈이 소유한 엔티티를 사용함
├── UsageError                # 프로그래밍 오류, 재시도 안 함
│   ├── RelationNotLoaded
│   ├── UnloadedReference     # ref의 필드를 읽거나 ref에 .set, .delete(), ==, hash()
│   ├── ChainClosed           # chain 블록 밖에서 뷰에 .set이나 .delete()
│   ├── MovedSnapshotAccess   # chain으로 이동된 원본을 읽음 (==, hash() 포함)
│   ├── ConflictingWrites     # 한 단계 안에서 같은 필드를 두 번 씀; 한 스냅샷의 .delete()와 .set
│   ├── IntraUsecaseConflict
│   └── CommitCycle
├── InvariantViolation        # 단계가 쓴 행에 대해 @invariant가 False를 반환 (ADR-0016. 재시도 안 함. 필드 invariant)
├── NotFound                  # 루트 ref나 필수 의존 로드의 행이 없음
├── IdempotencyKeyReuse       # 호출자 키를 다른 인자로 재사용 (#58. 재시도 없음, 클라이언트의 실수)
├── ConsumerStopped           # 이벤트 로그의 소비자가 적용할 수 없는 이벤트나 다른 서버의 위치를 만났거나, 작업을 가져올 수 없다 (#31, #32)
├── RunTimeout                # 실행의 timeout= 예산 소진: 마감 또는 COMMIT 전 57014 (ADR-0008. 재시도 없음.
│                             #   필드 budget, stage "load" / "backoff" / "commit", sqlstate)
├── OutcomeUnknown            # 커밋 도중 연결이 끊겼고, 커밋됐는지 알아낼 수 없음 (#17. 필드 run_id)
├── ConcurrencyError
│   ├── RetryExhausted        # 40001/40P01(또는 SSI의 53200) 재시도 한도 초과
│   └── VersionMismatch       # expected_version 불일치 (요청 사이 낙관적 락)
└── DatabaseError             # 그 외 DB 오류, SQLSTATE와 원본 예외 보존
    └── UniqueViolation, CheckViolation, ForeignKeyViolation (23503 / 23001, ADR-0010), ...
(사용자 도메인 예외는 감싸지 않고 그대로 전파)
```

`ForeignKeyViolation`(23503, 그리고 RESTRICT 외래 키에서 오는 23001)은 [ADR-0010](../adr/0010-writes-beyond-set.md)에서 결정했다. `UniqueViolation`, `CheckViolation`처럼 드라이버가 SQLSTATE로 타입을 정하는 `DatabaseError`이고, 재시도하지 않는다 - 유스케이스가 읽지 않은 행에 달려 있기 때문이다. owned가 아닌 행을 손으로 넘긴 키로 직접 쓰고, 삭제가 그런 행을 유스케이스에 맡기게 되면 흔해진다. PostgreSQL의 진단 정보는 참조하는 테이블과 제약을 알려 준다. 이 에러는 제약에 [ADR-0017](../adr/0017-names-and-drift-of-the-entity-tables.md)의 이름이 있으면 참조하는 엔티티와 필드를(그렇지 않으면 테이블을) 알려 주고, 그 행들을 먼저 삭제하거나 다른 행을 가리키게 하라는 힌트를 준다. 엔진은 이 에러를 그것을 낸 psycopg 호출이 아니라 문장의 위치로 귀속시킨다(파이프라인에서는 뒤의 호출이 이를 낼 수 있다). #18에서 추가하며, #18은 두 SQLSTATE를 모두 이 예외로 매핑하고 위의 힌트를 붙인다. 엔티티와 필드는 제약의 이름으로 알아내며(#25), `UniqueViolation`과 `CheckViolation`도 마찬가지다(체크에는 필드가 하나로 정해지지 않는다). 그 밖의 제약에서는 `Table:` 줄이 참조하는 테이블을 알려 준다([ADR-0013](../adr/0013-psycopg-driver-replies.md)). 쓰기의 `UsageError`(새 엔티티에 대한 `.set`이나 `.delete()`, 로드한 스냅샷의 `insert`, owned 자식을 직접 씀, 만들고 끝내 삽입하지 않은 엔티티)는 `hint`를 가진 평범한 `UsageError`다(ADR-0010). #9의 거부된 비교와 자식 이동(§8.2)도 마찬가지다: `None`과의 비교(힌트가 `is_null()` / `is_not_null()`을 알려 준다), enum 컬럼의 순서 비교, 임베디드 값 컬럼의 비교(힌트가 `path(...)`를 알려 준다), 술어의 진릿값, `parent_fk` 컬럼에 대한 `.to()`. 각각은 술어나 연산을 만드는 연산자가 낸다. seal이 평가하는 `Check`, `Index`, `@invariant(fields=...)` 람다 안에서 연산자가 실행되면, seal은 선언을 알려 주는 `SealError`를 내고 `UsageError`를 `__cause__`로 둔다. 새 엔티티에서 아직 값이 없는 컬럼 읽기(#76, §8.2)도 평범한 `UsageError`이고, 디스크립터가 `entity`, `field`, `hint`(owned 자식의 부모 키라면 부모의 id)와 함께 낸다.

모든 예외는 메시지 외에 구조화된 필드(`usecase`, `entity`, `field`, `location`, `hint`, 그리고 추가 줄을 담는 `details`)를 가진다. CLI·IDE 연동이나 테스트 단언에서 문자열 파싱이 필요 없다. 필드의 타입, 생성자, 렌더링은 [ADR-0006](../adr/0006-exception-fields-and-rendering.md)이 정한다.

- 메시지만 위치 인자이고, 필드는 키워드 전용이며 읽기 전용이다. `usecase: str | None`(유스케이스의 레지스트리 이름), `entity: type[object] | None`(엔티티 클래스), `field: str | None`(`entity` 기준 속성 경로, `"address.city"`), `location: SourceLocation | None`(`file`, `line`, `function`. `file`은 최상위 패키지 기준 경로이며 절대 경로가 아니다), `hint: str | None`(`Fix:`로 렌더링), 그리고 다섯 필드로 담을 수 없는 줄을 순서대로 담는 `details: tuple[tuple[str, str], ...]`.
- 계층 밖에 내부 신호가 하나 있다. `platina.drivers.interface.SessionUnavailable`(연결을 얻을 수 없음: 풀이 닫힘, 시간 초과, 연결 거부)은 드라이버 fault를 담고 사용자에게 보이지 않는다. 드라이버나 세션을 여는 쪽(실행기, 풀을 여는 `App`)이 이를 `database_error(e.fault, usecase=...)`로 바꾼다([ADR-0013](../adr/0013-psycopg-driver-replies.md)). `platina.core.engine.reading.NoRows`는 사용자에게는 `UsageError`다(`app.query`에 준 문장이 행을 내지 않을 때). 이 클래스는 블록이 끝났다는 것을 리더에게만 알린다.
- `DatabaseError`는 필수 `sqlstate: str | None`을 더 가진다(파이프라인 안에서 연결이 끊긴 경우처럼 SQLSTATE가 없는 드라이버 에러는 `None`). 연결이 끊겼거나 연결을 얻지 못했으면 `connection_lost`가 참이다. 원본 드라이버 예외는 필드가 아니라 `__cause__`다. `UniqueViolation`과 `CheckViolation`은 이 값을 고정하고(`"23505"`, `"23514"`) `sqlstate`를 받지 않는다. `ForeignKeyViolation`은 둘 중 하나를 받는다(`Literal["23503", "23001"]`). `platina.drivers.errors.database_error`가 드라이버의 fault와 실행기가 넘긴 유스케이스로 이들을 만들고, `Constraint:` / `Table:` 상세 줄을 붙이며, 키 값이 들어 있는 서버의 `DETAIL` 텍스트는 절대 넣지 않는다([ADR-0013](../adr/0013-psycopg-driver-replies.md)).
- 모든 예외는 `pickle`, `copy`, `deepcopy`를 거쳐도 모든 필드를 유지한다(`PlatinaError`의 `__reduce__` 하나로).

---

## 11. 테스트 전략

### 11.1 원칙

- **코어는 DB 없이 테스트한다.** 아키텍처를 sans-IO로 잡은 가장 큰 이유가 이것이다.
- **DB 의미는 진짜 PostgreSQL로 테스트한다.** 인메모리 가짜 DB는 만들지 않는다. 격리 수준, NULL 처리, 제약 같은 의미가 달라서 거짓 안심을 준다.
- **문서의 예제는 실행되는 테스트다**(#29, `tests/integration/docs`). §4의 예제는 하나의 애플리케이션이다. 누구의 엔티티를 쓰는지 밝힌 §4.12의 하나만 예외다. 파일 이름으로 시작하는 블록(`# shop/billing/repos.py`)은 뒤의 블록에 남고, 나머지 블록은 그것을 보기만 하고 아무것도 남기지 않으며, 무언가를 실행하는 블록은 PostgreSQL에서 실행된다. 모든 유스케이스는 자신이 선언한 것에 맞춰 뽑은 행으로 호출되고(`platina.testing.strategies`), 그 과정에서 `Load.after`의 함수도 모두 호출된다. 아무것도 평가하지 않은 함수나 `type` 별칭은 에러다. 실행할 수 없는 블록은 영어 원문에서 블록 앞 주석 `<!-- skip: next "..." -->`으로 이유를 밝힌다. 어떤 이슈를 기다리거나, 내부 구조를 스케치했거나, 다른 테스트가 다루는 형태를 보여 주는 것이다. 번역본의 Python과 SQL은 원문과 같다. ADR과 스파이크 기록은 그날의 기록이므로 실행하지 않는다.

### 11.2 테스트 계층

| 계층 | 대상 | DB | 도구 | 실행 시점 |
|---|---|---|---|---|
| 코어 단위 + 속성 기반 | 필드 연산, chain 뷰·이동 표시, 플래너, 로드 단계 계획 | ✗ | pytest, Hypothesis | 모든 PR |
| 컴파일러 스냅샷 | AST → SQL 문자열 | ✗ | inline-snapshot | 모든 PR |
| 엔진 상태 기계 | 재시도, 롤백, 취소, 오류 주입 | ✗ | 준비된 응답 스크립트 | 모든 PR |
| 아키텍처 | 레이어·IO 금지 계약, sync/async 생성물 일치 | ✗ | import-linter, 생성 스크립트 `--check` | 모든 PR |
| 타입 | 공개 API의 타입 추론, 잘못된 사용이 타입 에러인지 | ✗ | pyright + mypy, `assert_type` | 모든 PR |
| 통합 | 실제 SQL 실행, 마이그레이션, outbox, 코드젠 | ✓ | docker compose, pytest-xdist | 모든 PR (최신 PG), nightly (PG 14~18) |
| 문서 | README와 이 문서의 Python 예제 | ✓ | Sybil | 모든 PR |
| 동시성 | write skew, 재시도, 데드락, 스트레스 불변식 | ✓ | anyio 이벤트로 순서 제어 | nightly |
| 차등 테스트 | 컴파일러의 의미 정확성 | ✓ | Hypothesis + 참조 평가기 | nightly (2단계) |
| 호환성 스위트 | 방언별 능력 기반 공통 테스트 | ✓ | `platina.testing.suite` | 방언별 CI |
| free-threaded | 코어의 스레드 안전성 | ✗ | 3.14t + pytest-run-parallel | 모든 PR |
| 성능 | §9 벤치마크 시나리오, 회귀 감지 | ✓ | pytest-benchmark | nightly |
| 변이 테스트 | 플래너·ChangeSet 테스트의 실효성 | ✗ | mutmut | 주 1회 |

### 11.3 코어: 속성 기반 테스트

ChangeSet과 플래너는 "법칙"으로 테스트한다. 예제 몇 개가 아니라 Hypothesis가 생성한 수천 개의 입력에서 성질이 성립하는지 본다.

```python
from hypothesis import given, strategies as st
from platina.testing.strategies import snapshots
from tests.support.strategies import steps, changesets, fk_schemas, load_plans
from tests.support.laws import (
    apply_sequentially, executed_stage_counts, read_through_moved_alias,
    replay_on_reference, run_chain,
)

@given(snapshots(Order), steps(Order), steps(Order))
def test_chain_equals_sequential_apply(order, f, g):
    """chain으로 f, g를 이은 결과 == f를 적용한 스냅샷 위에서 g를 실행한 결과."""
    # when
    chained = run_chain(order, f, g)                    # 헬퍼: with chain(order) ... c.changes
    # then
    assert order.applied(chained) == apply_sequentially(order, f, g)

@given(snapshots(Order), steps(Order), st.sampled_from(Order.fields()))
def test_alias_of_moved_snapshot_is_always_rejected(order, f, field):
    """chain 전에 만든 별칭으로 어떤 필드를 읽어도 예외 없이 MovedSnapshotAccess다."""
    # when
    error = read_through_moved_alias(order, f, field)   # 헬퍼: chain 전에 별칭, 블록 안에서 읽기
    # then
    assert isinstance(error, MovedSnapshotAccess)

@given(load_plans())
def test_stage_count_is_fixed_at_seal(plan):
    """로드 단계 수는 데이터와 무관하다: 어떤 조건 결과에서도 실행 단계 수 == seal에서 계산한 깊이."""
    # when
    counts = executed_stage_counts(plan)                # 헬퍼: 모든 조건 결과를 시뮬레이션
    # then
    assert counts == {plan.sealed_depth}

@given(fk_schemas().flatmap(lambda s: st.tuples(st.just(s), changesets(s))))
def test_planner_never_violates_constraints(schema_and_changes):
    """플래너가 만든 실행 순서를 참조 모델에서 재생하면 FK·유니크 제약이 한 번도 깨지지 않는다."""
    # given
    schema, changes = schema_and_changes
    # when
    violations = replay_on_reference(plan_commit(changes, schema), schema)   # 제약만 검사하는 작은 Python 모델
    # then
    assert violations == []
```

ADR-0010과 함께, 생성하는 스키마와 변경 집합은 다음도 다룬다: owned 자식이 로드되지 않은 루트의 삭제(참조 모델은 변경 집합이 결코 언급하지 않는 행을 가진다), 한 루트의 owned 테이블 사이의 FK, 루트가 자기 owned 테이블을 가리키는 FK, 루트와 자식 테이블의 유니크 컬럼, 이미 로드된 루트나 새 루트에 추가된 행, 쓰인 모든 루트의 `version`, 그리고 owned 자식을 참조하는 집계 밖의 행(여러 컬럼에 걸친 유니크 키는 그것을 선언하는 제약과 함께 들어온다). `CommitCycle`은 (변경이 언급한 행에 대해. 삭제되는 루트가 소유한 행은 §10.7) 유효한 순서가 없을 때만, 그리고 그때는 반드시 보고되며, `.set`과 `.delete()`의 `chain`은 삭제와 같다.

테스트는 저장소의 테스트 형식을 따른다: Given/When/Then 표시, 테스트 모듈 안 제어 흐름 금지. 조건 결과나 행 연산을 도는 반복문은 `tests/support/` 아래 헬퍼에 둔다.

### 11.4 엔진: 오류 주입을 전수로

엔진이 sans-IO라서, **모든 yield 지점에 오류를 넣어 보는 테스트**를 결정적으로 돌릴 수 있다.

```python
FAULTS = [SerializationFailure(), Deadlock(), ConnectionLost(), Cancelled(), DeadlineReached()]
RETRYABLE = [SerializationFailure(), Deadlock()]
POINTS = yield_points(pay_usecase)                   # 헬퍼: 정상 흐름의 모든 yield 위치

@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("point", POINTS)
def test_fault_at_any_yield_point_never_commits_partial_state(point, fault):
    # given
    script = happy_path_script(pay_usecase)          # 정상 흐름의 (명령, 응답) 목록
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG), script, inject=(point, fault))
    # then
    assert trace.commits_after_error() == 0
    assert trace.ends_with_rollback_or_retry()

@pytest.mark.parametrize("fault", RETRYABLE)
@pytest.mark.parametrize("point", POINTS)
def test_retryable_fault_restarts_from_begin(point, fault):
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG),
                   happy_path_script(pay_usecase), inject=(point, fault))
    # then
    assert trace.restarted_from_begin()              # 재시도는 항상 로드부터
```

```python
@pytest.mark.parametrize("committed", [True, False], ids=["committed", "rolled-back"])
def test_commit_unknown_is_resolved_by_rerun_with_same_run_id(committed):
    """커밋 배치 도중 연결이 끊기면, 같은 실행 ID의 claim으로 커밋 여부를 판정한다."""
    # when
    trace = replay(run_usecase(pay_usecase, ARGS, POLICY, PG),
                   happy_path_script(pay_usecase), inject=("CommitBatch", ConnectionLost()),
                   server_state={"committed": committed})
    # then
    assert trace.second_attempt_run_id == trace.first_attempt_run_id
    assert trace.applied_once()                      # 커밋됐으면 23505, 재생 경로. 아니면 롤백 뒤 정상 시도
```

- 취소 주입 시 `CommitBatch`/`Rollback` 명령 도중에는 취소가 전달되지 않는지(shield)도 같은 방식으로 확인한다.
- `Sleep` 명령 덕분에 백오프 테스트에 실제 시간이 걸리지 않는다.
- 구현된 모습(#17, `tests/support/replay.py`): yield마다가 아니라, 방해받지 않은 실행의 모든 명령의 **문장**마다 오류를 넣는다. 위치가 그 의미를 정하기 때문이다. 커밋을 잃은 뒤의 명령에는 첫 문장에만 넣는다. 각각에 대해 확인하는 성질은 이렇다. 실행은 커밋됐을 때만, 그리고 커밋됐으면 반드시 결과로 끝난다(커밋 여부를 알 수 없는 `OutcomeUnknown`은 따로 테스트한다). 커밋은 많아야 한 번이다. 열린 채 남는 트랜잭션이 없다. 선점한 ID는 하나다. 이 도구는 트랜잭션 밖의 문장이나 두 번째 `BEGIN`에서도 실패한다. 몇 가지 실행은 실제 PostgreSQL에서도 돌린다(`tests/integration/engine/`).

### 11.5 통합 테스트: 실제 PostgreSQL

- docker compose로 PostgreSQL을 띄우고(`make db-up`, 측정은 내구성 프로필 `make db-up-durable`), 테스트 스키마를 적용한 **템플릿 DB**를 한 번 만든다. 각 테스트는 `CREATE DATABASE … TEMPLATE`으로 복제한 DB를 받는다. 트랜잭션 롤백 방식의 격리는 쓰지 않는다. 우리 실행기가 트랜잭션 경계를 직접 소유하기 때문이다.
- pytest-xdist 워커마다 템플릿을 따로 가져서 병렬 실행한다(`make test-int`, 워커 4개. `INT_WORKERS=0`이면 한 프로세스로 돈다). 템플릿은 처음 필요로 하는 테스트가 있을 때 만든다. 빈 데이터베이스나 자기만의 스키마가 필요한 테스트는 그것을 받는다(#20).
- **동시성 테스트는 자기가 기대는 실행 계획을 밝힌다**([스파이크 0003](../spikes/0003-ssi-internal-tables.md)). 복제본은 템플릿의 통계를 물려받는데, 통계가 있는 작은 테이블은 순차 스캔으로 읽히고 그러면 무관한 쓰기끼리 충돌한다. 이런 테스트는 충분한 행을 넣고 직접 ANALYZE한다.
- 컴파일러 스냅샷에 저장된 모든 SQL은 통합 단계에서 실제로 `PREPARE`해 문법 오류가 없는지 한 번 더 확인한다.
- 매트릭스: PR에서는 최신 PostgreSQL 하나, nightly에서는 PG 14~18 전체.

### 11.6 동시성 테스트

순서를 운에 맡기지 않고, 이벤트로 두 트랜잭션의 끼어드는 지점을 고정한다.

```python
async def test_write_skew_is_prevented(app_with_db):
    """당직 의사가 최소 1명은 남아야 한다는 규칙. 두 명이 동시에 빠지려 할 때."""
    # given
    both_loaded = asyncio.Barrier(2)

    async def go_off(doctor_id):
        with app_with_db.pause_after_load(both_loaded):            # 로드 후 대기 지점
            return await app_with_db.run(go_off_call.bind(doctor=Doctor.ref(doctor_id), shift=SHIFT))

    # when
    await gather_settled(go_off(1), go_off(2))
    # then
    on_call = await app_with_db.query(doctors.on_call(shift=SHIFT))
    assert len(on_call) >= 1                                   # 불변식 유지
    assert app_with_db.stats.retries(go_off_call) >= 1         # SSI가 한쪽을 재시도시켰음
```

```python
async def test_unrelated_commands_do_not_conflict_on_internal_tables(app_with_db):
    """서로 다른 주문을 다루는 커맨드 수백 개를 동시에 실행해도, 실행 ID·outbox INSERT 때문에
    생기는 직렬화 실패는 0이어야 한다 (내부 추가 전용 테이블 규칙 검증)."""
    # given
    calls = pay_calls_on_disjoint_orders(500)       # 헬퍼: 서로 다른 주문·지갑에 대한 pay.bind(...)
    # when
    await run_concurrently(app_with_db, calls)      # 헬퍼: app.run을 gather로 동시 실행
    # then
    assert app_with_db.stats.serialization_failures() == 0
```

- **스트레스 불변식 테스트**: 워커 N개가 임의의 계좌 이체를 수천 번 실행한 뒤, 총 잔액이 그대로인지 확인한다. 이때 재시도율도 기록해 §9의 "SERIALIZABLE 기본값의 비용" 근거로 쓴다.
- 어떤 일이 *일어나는지*를 보는 테스트는 빠른 테스트 DB를 써도 된다. *비율*(재시도율, 처리량)을 내는 것은 내구성을 켠 프로필(`make db-up-durable`)에서 돌린다. tmpfs에 fsync를 끈 DB는 커밋이 짧아 트랜잭션이 덜 겹치므로 충돌을 실제보다 적게 보여 준다.

### 11.7 차등 테스트 (2단계)

Hypothesis로 고정 스키마·데이터 위에서 임의의 조회 AST를 만들고, PostgreSQL 실행 결과와 작은 Python 참조 평가기의 결과를 비교한다. NULL과 3값 논리, 조인, 그룹핑에서 컴파일러가 의미를 바꾸는 버그를 잡는 게 목적이다. 참조 평가기 구현 비용이 커서 컴파일러가 안정된 뒤에 도입한다.

### 11.8 타입 테스트

```python
# tests/typing/pass_composition.py — pyright와 mypy 둘 다 통과해야 함
result = await app.run(pay.bind(order=Order.ref(oid), wallet=wallets.by_user(uid)))
assert_type(result.token, ConsistencyToken)
rows = await app.query(orders.summaries(user_id=uid))
assert_type(rows, list[OrderSummary])
assert_type(Order.status, Column[Order, OrderStatus])
assert_type(order.status, OrderStatus)
with chain(order, wallet) as (c, o2, w2):
    assert_type(o2, Order)
    assert_type(w2, Wallet)
money = Money(amount=Decimal("1000"))                            # 값: 키워드 생성자 (#9)
assert_type(Money.amount, Column[Money, Decimal])
new = Order(number="A-1", total=money, user_id=uid)              # 필수 필드 검사
item = Item(sku="A", price=money, position=1)                    # order_id 없음: 부모가 채운다
assert_type(order.set(Order.items.add(item)), Changes)
assert_type(insert(Transfer(amount=money), Transfer.legs.add(leg)), Changes)   # ADR-0010
assert_type(order.delete(), Changes)
assert_type(Wallet.user_id == Order.user_id, Pred[Wallet | Order])  # 두 소유자에 대한 술어
assert_type(Order.paid_at.is_null(), Pred[Order])                # null을 허용하는 컬럼의 null 검사 (#9)

# tests/typing/fail_misuse.py — 각 줄이 지정한 코드 [pyright 규칙, mypy 코드]의 타입 에러여야 함
# fmt: off
pay.bind(order=oid, wallet=w)                 # expect-error[reportArgumentType, arg-type]: UUID는 Order가 아님
pay.bind(ordr=Order.ref(oid), wallet=w)       # expect-error[reportCallIssue, call-arg]: 파라미터 이름 오타
order.set(Order.status.to(123))               # expect-error[reportArgumentType, arg-type]: int는 OrderStatus가 아님
Order.number.add(1)                           # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: .add()는 int, float, Decimal 컬럼만 받음
order.status = OrderStatus.PAID               # expect-error[reportAttributeAccessIssue, misc, arg-type]: 스냅샷은 불변
order.items.append(item)                      # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: Sequence에는 append 없음
apply_coupon(o, c) + pay(o, w)                # expect-error[reportOperatorIssue, reportUnusedExpression, operator]: StepResult끼리 + 불가
orders.by_number(42)                          # expect-error[reportArgumentType, arg-type]: Finder[Order, str]
Order(number="A-1")                           # expect-error[reportCallIssue, call-arg]: 필수 필드 total, user_id 누락
Money(Decimal("1000"))                        # expect-error[reportCallIssue, call-arg]: 값의 생성자는 키워드 전용
money.amount = Decimal(1)                     # expect-error[reportAttributeAccessIssue, misc, arg-type]: 값은 불변
Item(order_id=order.id, sku="A", price=money, position=1)  # expect-error[reportCallIssue, call-arg]: owned 자식의 키는 부모가 채운다
assert Order.total.path(Money.amount) >= 0    # expect-error[reportOperatorIssue, operator]: 값은 정확히 T, 확장 없음
Order.where(Order.user_id == Wallet.user_id)  # expect-error[reportArgumentType, arg-type]: Order | Wallet에 대한 술어
rows = Order.where()                          # expect-error[reportCallIssue, reportUnknownVariableType, call-arg]: row set에는 술어가 필요
order.set(Order.payments.add(payment))        # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownArgumentType, attr-defined]: owned가 아님, 쓰기 연산 없음
insert(transfer, Transfer.amount.to(money))   # expect-error[reportArgumentType, arg-type]: insert는 owned 자식의 add만 받는다
Order.number.is_null()                        # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: null을 허용하지 않음
Order.where(Order.paid_at == None)            # expect-error[reportArgumentType, arg-type]: == None은 술어가 아님. is_null()
assert Order.created_at >= None               # expect-error[reportOperatorIssue, operator]: null을 허용하지 않는 컬럼을 None과 순서 비교
# fmt: on
```

- `tools/typetests.py`가 두 체커를 돌려 표시한 줄마다 검사한다: 각 체커가 그 줄에 에러를 내야 하고, 그 줄의 에러는 모두 나열한 코드 중 하나여야 한다(`report`로 시작하면 pyright 규칙, 나머지는 mypy 코드). 코드가 없으면 엉뚱한 이유(이름 오타)로 실패하는 줄도 통과해 버린다.
- 위 코드는 스파이크 0001이 관찰한 코드이고(§9.1), 부모 키와 비교 줄은 스파이크 0006이, 쓰기 줄(`insert`, `delete`, `where`, 관계 연산; ADR-0010)은 스파이크 0007이, null 검사 줄(#9)은 스파이크 0008이, `.add()` 줄은 스파이크 0011이, `tests/typing/pass_relations.py` / `fail_relations.py`의 관계 줄은 #9의 C2 프로브(메인테이너가 재현했다)가, `pass_comparisons.py` / `fail_comparisons.py`의 비교 줄은 #9의 D 프로브(메인테이너가 재현했다)가 관찰한 코드다. 타입으로 할 수 없는 §4.4와 §8.2의 거부 - null을 허용하는 컬럼과 `None`의 순서 비교, enum 순서 비교, 임베디드 값의 비교, 기본 키, `parent_fk` 컬럼, `version`에 대한 또는 경로를 거친 `.to()`, 키, `version`, 임베디드 값 전체, null을 허용하는 숫자, 그 밖의 값 타입(`int`의 `NewType` 포함)에 대한 `.add()`, `@value`나 `@event`의 필드에 대한 `.to()`와 `.add()`, 값으로 쓴 컬럼이나 술어, 임베디드 값이 아니거나 null을 허용하는 임베디드 값이거나 그 자체가 경로인 수신자, 또는 다른 클래스의 필드를 받은 `path()`, 술어의 진릿값, 잘못된 지정자나 형태로 선언한 관계, 그리고 자식 클래스의 엔티티가 아닌 것이나 자식의 컬럼 연산이 아닌 연산을 받은 owned 관계의 `add` / `remove` / `update` - 는 여기가 아니라 연산자, 연산, 선언의 단위 테스트(`tests/unit/core/model/test_column_{to,add,path,compare,null,in,values,truth}.py`, `test_relation_declaration.py`, `test_owned_relation_ops.py`)로 고정한다. 일부 줄은 체커마다 코드를 둘 이상 갖는다. mypy는 불변성 줄에 `misc`(frozen)와 `arg-type`(`__set__`의 `Never` instance)을 둘 다 내고, pyright strict는 `append` 줄에 `reportUnknownMemberType`을, 맨 `+` 식에 `reportUnusedExpression`을 더한다(`_ = ...`로 쓰면 대신 `reportUnknownVariableType`이 된다).
- 마커가 줄을 길게 만든다. `ruff format`은 문장을 줄바꿈해 에러가 나는 줄에서 마커를 떼어 놓으므로, 실패 파일은 오용 블록을 `# fmt: off` / `# fmt: on`으로 감싼다.
- 거부되는 비교는 `assert` 문 안에 둔다. pyright strict는 타입을 얻지 못한 식을 다른 방식으로 쓰면 코드를 하나 더 붙인다(맨 식에는 `reportUnusedExpression`, 대입에는 `reportUnknownVariableType`, 호출 인자에는 `reportUnknownArgumentType`). `assert` 안에서는 두 체커 모두 연산자 코드만 내고, 받아들여진 비교는 아무것도 내지 않으므로 그 줄이 실패한다(스파이크 0006).

### 11.9 호환성 스위트

SQLAlchemy의 방식처럼, 방언과 무관한 공통 테스트를 `platina.testing.suite`로 공개하고, 방언은 `DialectCapabilities`로 지원 여부를 선언한다. 지원하지 않는 기능의 테스트는 건너뛰는 게 아니라 **축소 모드 전략의 테스트로 바뀐다.** PostgreSQL 방언이 이 스위트의 첫 사용자이고, MySQL 방언은 이 스위트를 통과하는 것이 출시 조건이다.

### 11.10 free-threaded 검증

단위 테스트(코어가 먼저)를 3.14t에서 pytest-run-parallel로 돌린다. 이 플러그인은 테스트 스위트 전체를 병렬로 돌리는 게 아니라 같은 테스트를 여러 스레드에서 동시에 실행해 스레드 안전성 문제를 찾는다. 불변 스냅샷과 `SealedRegistry` 설계가 실제로 락 없이 안전한지를 여기서 확인한다. 모든 PR에서 돌며, GIL이 켜져 있어도 실패한다: 확장 모듈이 GIL을 다시 켜는 의존성이 있으면 그 실행은 평범한 GIL 실행이 되기 때문이다.

### 11.11 사용자용 테스트 키트 (`platina.testing`)

| 제공 기능 | 용도 |
|---|---|
| `Entity.stub(...)` | DB 없는 유스케이스 단위 테스트용 스냅샷 |
| `Entity.ref(...)`, Finder 호출 | `bind` 인자로 넘길 자리표시자 (통합 테스트) |
| `r.updated()`, `.inserted()`, `.removed()`, `.written`, `.events`, `Add` | 단계의 변경에 대한 단언(§4.12) |
| `contents(row)`, `compiled(app, query)` | 집계 전체의 비교, DB 없는 SQL 스냅샷 |
| pytest 플러그인: `pg_database`, `app_with_db` | 템플릿 DB 복제 기반 통합 테스트 픽스처 |
| `app.freeze_now(at)` | `Now` 주입값 고정 |
| `app.expect_roundtrips(max=N)` | 왕복 예산 단언 (N+1 회귀 방지) |
| `app.pause_after_load(meeting)` | 동시성 시나리오 재현 |
| `app.stats` | 실행이 몇 번, 왜 재시도됐는지 |
| `strategies` (Hypothesis) | 사용자 엔티티용 스냅샷과 `.set` 연산 생성기 |

구현 방식(#27):

- 위의 `app`은 `TestApp(app, dsn)`이다. 사용자의 `App`(선언, 기본값, observer)을 다른 데이터베이스에서 실행한다. 실행마다 자기 연결을 쓰므로 몇 개의 실행이든 서로를 기다릴 수 있고 테스트가 끝나면 열린 것이 남지 않는다. 풀은 시험 대상이 아니다.
- `freeze_now`, `expect_roundtrips`, `pause_after_load`는 `with` 블록이고, 그 안에서 시작한 실행에 적용된다. 같은 태스크나 블록 안에서 시작한 태스크가 해당한다. 스레드는 자기 블록을 연다. 블록 없이 스레드가 실행한 것은 세지도 않고 시각을 고정하지도 않는다. 새 스레드가 기본으로 컨텍스트를 물려받는 free-threaded Python에서만(§10.8) 스레드가 자신을 시작한 블록 안에 있다.
- `pause_after_load`는 실행마다 한 번, 마지막 로드 뒤와 커밋 배치 앞에서(유스케이스가 거부했으면 롤백 앞에서) 기다린다. 재시도한 시도는 기다리지 않는다. 그때는 상대가 이미 끝났기 때문이다. 아무도 보내 주지 않는 실행은 `timeout`(10초) 뒤에 실패한다.
- 플러그인은 설치만으로 켜지지 않고 `pytest_plugins = ["platina.testing.plugin"]`로 이름을 적어 켠다. 앱과 마이그레이션은 `[tool.platina]`에서, 서버는 `PLATINA_TEST_DSN`이나 libpq 환경 변수에서 가져온다. 템플릿에는 프로젝트의 마이그레이션을 적용하고, 없으면 선언된 테이블을 만든다. 다른 도구가 스키마를 만들면 `platina_schema` 픽스처를 바꾼다.
- `snapshots(Order, count=st.integers(1, 9))`는 컬럼의 타입이 허용하는 모든 값을 뽑는다. `Check`와 `@invariant`는 읽지 않으므로 그런 컬럼에는 테스트가 전략을 준다. 관계는 줄 때만 로드되고, 그 행들은 이 행의 키를 받는다. 한 번에 뽑은 모든 행의 키는, 전략으로 준 키가 아니면 서로 다르다. `operations(Order)`는 컬럼과 임베디드 값 전체에는 `.to`를, 숫자에는 `.add`도 뽑는다. 외래 키와 관계의 쓰기는 테스트가 직접 만든다.
- 선택 extra `platina[testing]`이 pytest, Hypothesis, 스키마 도구를 가져온다. `Entity.stub`과 `r.updated`를 쓰는 단위 테스트에는 아무것도 필요 없다.

우리가 쓰는 테스트 도구를 그대로 사용자에게도 준다. 인메모리 가짜 DB는 제공하지 않는다. 순수 유스케이스는 DB가 필요 없고, DB가 필요한 테스트는 진짜 PostgreSQL이 맞다.

---

## 출처

- Hibernate ORM 7.0 Apache 2.0 재라이선스: https://in.relation.to/2025/03/14/orm-asl/ , https://docs.hibernate.org/orm/7.0/migration-guide/
- psycopg 파이프라인 모드: https://psycopg.org/psycopg3/docs/advanced/pipeline.html
- psycopg 3.3 t-string 지원: https://www.postgresql.org/about/news/psycopg-33-released-3187/
- psycopg 비동기(asyncio·gevent): https://psycopg.org/psycopg3/docs/advanced/async.html
- psycopg Trio 지원 논의: https://github.com/psycopg/psycopg/issues/29
- PostgreSQL 직렬화 실패 처리: https://www.postgresql.org/docs/16/mvcc-serialization-failure-handling.html
- PEP 779 (free-threaded 지원 단계): https://discuss.python.org/t/pep-779-criteria-for-supported-status-for-free-threaded-python/84319/123
- PEP 649/749, annotationlib: https://docs.python.org/3/library/annotationlib.html
- PEP 810 (explicit lazy imports): https://peps.python.org/pep-0810/
- Python 3.15 출시: https://docs.python.org/3.15/whatsnew/3.15.html
- MySQL RETURNING 요청: https://bugs.mysql.com/bug.php?id=117915
- MariaDB INSERT…RETURNING: https://mariadb.com/kb/en/insertreturning/ , MariaDB 13.0 UPDATE…RETURNING: https://mariadb.com/resources/blog/announcing-mariadb-community-server-13-0-ga.md
- triopg / pgtrio: https://awesome.ecosyste.ms/projects/github.com%2Fpython-trio%2Ftriopg , https://pypi.org/project/pgtrio/0.5.1/
- Atlas 라이선스·v0.38 변경: https://atlasgo.io/features , https://dev.to/mickelsamuel/atlas-paywalled-their-migration-linter-here-are-your-free-alternatives-4god
- sqldef: https://github.com/sqldef/sqldef
- Prisma TypedSQL DB 연결 요구: https://www.prisma.io/docs/orm/v6/prisma-client/using-raw-sql/typedsql
- sqlc DB 기반 분석: https://docs.sqlc.dev/en/latest/howto/generate.html
- outbox 폴링·CDC: https://encore.dev/articles/transactional-outbox-pattern , https://oneuptime.com/blog/post/2026-07-22-transactional-outbox-duplicate-events/view
- import-linter 계약: https://import-linter.readthedocs.io/en/v2.0/contract_types.html
- PyPI 이름·휠 확인: https://pypi.org (2026-11-24 직접 조회)
- psycopg 내부 설계(제너레이터·wait, async→sync 자동 변환): https://psycopg.org/articles/tag/psycopg3 , https://www.postgresql.org/message-id/CA%2Bmi_8YaYErxx0L56Z1HdXkMmdMd-TSYZ%3DUDjQZAOSQ4zUTKPQ%40mail.gmail.com
- SQLAlchemy 컴파일 캐시: https://docs.sqlalchemy.org/en/21/faq/performance.html
- SQLAlchemy dialect compliance suite: https://sources.debian.org/src/sqlalchemy/2.0.45%2Bds1-1/README.dialects.rst
- Hibernate ActionQueue: https://vladmihalcea.com/hibernate-facts-knowing-flush-operations-order-matters/ , https://docs.hibernate.org/orm/7.2/javadocs/org/hibernate/engine/spi/ActionQueue.html , https://forum.hibernate.org/viewtopic.php?p=2431155
- Ecto Adapter behaviour: https://hexdocs.pm/ecto/3.7.0/Ecto.Adapter.Queryable.html
- free-threaded 확장 도구 지원(mypyc·PyO3): https://py-free-threading.github.io/dependencies , https://docs.rs/crate/pyo3/0.28.0/source/guide/src/free-threading.md
- pytest-run-parallel: https://pypi.org/project/pytest-run-parallel
- Python 3.14 uuid7: https://docs.python.org/3.14/library/uuid.html
- SSI의 B-tree 리프 페이지 단위 읽기 잠금: https://postgresql.org/message-id/CAHXaXTy%3DaJROA0pXXifb%3DjkvP%2B2_62s9%2BictzqkmfhOJVjHWxg%40mail.gmail.com , https://www.interdb.jp/pg/pgsql05/09.html
- 디스크립터 필드와 dataclass_transform 생성자 타입 논의(2026-10): https://discuss.python.org/t/plain-annotations-for-descriptor-backed-fields-orms-dataclass-transform/109427
- 커밋 결과 확인용 txid_status(이전 안의 근거): https://www.enterprisedb.com/blog/traceable-commit-postgresql-10
