<!-- i18n: source=README.md source-sha256=9550b67270f9 translation-sha256=b3e94fdb2f27 -->
# Platina

원문(영어): [README.md](README.md)

> *Platina*는 백금(platinum)의 옛 스페인어 이름이다. 백금이 산에도 녹지 않고 반응하지 않듯,
> 도메인 코드는 DB와 반응하지 않는다.

Platina는 Python 3.14.1+와 PostgreSQL용 ORM이고, 규칙 하나 위에 서 있다. **도메인 코드는 DB가
존재한다는 사실을 몰라야 한다.** 유스케이스는 필요한 데이터를 시그니처에 선언하고, 불변
스냅샷을 받는 순수 함수로 실행되며, 변경을 데이터로 돌려준다. 모든 IO는 한 곳
(`app.run` / `app.query`)에서, 라이브러리가 소유한 트랜잭션 안에서 일어나고, 기본값은
SERIALIZABLE과 자동 재시도다.

```python
type PayableOrder = Annotated[Order, orders.payable]

@usecase
def pay(order: PayableOrder, wallet: Annotated[Wallet, Load()], now: Now = INJECTED) -> Changes:
    if order.status is not OrderStatus.PENDING:
        raise AlreadyPaid(order.id)
    return (
        order.set(Order.status.to(OrderStatus.PAID), Order.paid_at.to(now))
        + wallet.set(Wallet.balance.path(Money.amount).add(-order.total.amount))
    )

await app.run(pay.bind(order=Order.ref(order_id), wallet=wallets.by_user(user_id)))
```

## 상태

**만드는 중이며, 릴리스한 것은 없다.** `App`이 PostgreSQL에서 유스케이스를 실행한다. 로드와 쓰기,
재시도를 포함한 SERIALIZABLE, 비동기와 동기를 모두 지원한다([`tests/market`](tests/market/)이 작은 예제
애플리케이션이다). 첫 실행 전에 `platina internal-schema apply --dsn ...`으로 Platina가
쓰는 내부 테이블을 만든다. 엔티티 테이블의 마이그레이션은 `platina migrate`(추가 설치 `platina[migrate]`)가
쓰고 적용한다. 이벤트는 실행의 변경과 함께 저장되고, 프로젝션이 읽기 모델을 갱신한다. inline은 같은 트랜잭션에서, async는 워커 `platina work`에서 갱신한다. `app.query`는 Python이나 SQL로 쓴 쿼리를 실행하고, `platina gen`은 `.sql` 파일로 타입 붙은 함수를 만든다. `platina check`는 CI에서 앱, 생성 코드, 데이터베이스를 비교한다. 유스케이스는 호출해서 테스트하고, `platina.testing`(추가 설치 `platina[testing]`)은 테스트마다 데이터베이스를 하나씩 만들어 앱을 실행한다. 커밋 뒤의 일도 같은 워커가 처리한다. `then(...)`은 다른 유스케이스를 실행하고, `@process` 핸들러는 데이터베이스 밖의 서비스와 통신한다. 문법은 설계 문서의 것이며 아직 바뀔 수 있다. Platina는 `anyio`와, libpq를
번들하지 않은 `psycopg[pool]`에 의존한다. 그 옆에 `psycopg[binary]`를 설치하거나 시스템
libpq 14+를 둔다([ADR-0013](docs/adr/0013-psycopg-driver-replies.md)). 실험은
[`docs/spikes/`](docs/spikes/)에 있고, 그중에는 타입 표면([`docs/spikes/0001-type-surface.md`](docs/spikes/0001-type-surface.md)),
종이 위에 옮긴 실제 유스케이스 10개([`docs/spikes/0002-use-cases-on-paper.md`](docs/spikes/0002-use-cases-on-paper.md)),
SSI 동시성([`docs/spikes/0003-ssi-internal-tables.md`](docs/spikes/0003-ssi-internal-tables.md)),
Alembic 왕복([`docs/spikes/0004-alembic-round-trip.md`](docs/spikes/0004-alembic-round-trip.md))이 있다.

- 설계 문서: [`docs/design/design.md`](docs/design/design.md) (한국어: [`design-KO.md`](docs/design/design-KO.md))
- 현재 아키텍처: [`docs/architecture.md`](docs/architecture.md)
- 설계 문서 이후의 결정: [`docs/adr/`](docs/adr/)
- 저장소 개발 방식(코딩 에이전트 + 사람 메인테이너):
  [`docs/workflow.md`](docs/workflow.md) (한국어: [`workflow-KO.md`](docs/workflow-KO.md))

## 빠른 시작

[`examples/quickstart.py`](examples/quickstart.py)는 엔티티 하나와 유스케이스 둘을 담은 파일 하나다.
주문을 넣고, 같은 요청이 두 번 와도 한 번만 결제한다. Python 3.14.1+와 PostgreSQL이
필요하다. 첫 릴리스 전까지는 체크아웃에서 설치한다.

```bash
git clone https://github.com/devgyurak/platina
cd platina/examples
pip install "psycopg[binary]" ..             # psycopg[binary] 대신 시스템 libpq도 된다
export DATABASE_URL=postgresql://user:password@localhost:5432/database
platina internal-schema apply --dsn "$DATABASE_URL"
python quickstart.py
```

## 개발

[uv](https://docs.astral.sh/uv/)가 필요하고, 통합 테스트에는 Docker, free-threaded 테스트에는 시스템 libpq가 필요하다.

```bash
uv sync              # 의존성 (libpq는 `binary` 그룹의 psycopg-binary에서)
make check           # 빠른 게이트: lint, pyright + mypy, 가드, 단위·타입 테스트
make db-up           # PostgreSQL 18, localhost:26432
make check-all       # 전부: + free-threaded 단위 테스트, 통합 테스트, wheel
make test-wheel      # 빌드한 wheel만 설치해 예제를 실행
make test-unit-ft    # free-threaded CPython 3.14t에서 단위 테스트
make help            # 전체 타깃
```

에이전트와 사람은 같은 규칙을 따른다: [`AGENTS.md`](AGENTS.md).

## 라이선스

Apache-2.0.
