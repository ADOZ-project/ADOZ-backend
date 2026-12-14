"""기존 DB 보강: create_all()은 이미 있는 테이블에 새 컬럼을 추가해주지 않으므로,
시작할 때 모델에는 있는데 DB에는 없는 컬럼을 ALTER TABLE로 추가한다. (Alembic 도입 전까지의 간이 방식)

- 컬럼 추가만 한다(삭제·타입 변경 없음). 새 컬럼은 NULL 허용이거나 server_default가 있어야 안전하다.
- 새 테이블은 create_all()이 만든다.
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.schema import Column

log = logging.getLogger("adoz.migrate")


def _column_ddl(col: Column, engine: Engine) -> str:
    q = engine.dialect.identifier_preparer.quote
    ddl = f"{q(col.name)} {col.type.compile(dialect=engine.dialect)}"
    if col.server_default is not None:
        ddl += f" DEFAULT {col.server_default.arg}"
    if not col.nullable and col.server_default is not None:
        ddl += " NOT NULL"  # 기본값이 있을 때만 NOT NULL (없으면 기존 행 때문에 추가 불가)
    return ddl


def ensure_columns(engine: Engine, metadata) -> list[str]:
    """누락된 컬럼을 추가하고, 추가한 '테이블.컬럼' 목록을 돌려준다"""
    added: list[str] = []
    insp = inspect(engine)
    q = engine.dialect.identifier_preparer.quote
    for table in metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue  # 새 테이블은 create_all이 처리
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            if not col.nullable and col.server_default is None:
                log.warning("컬럼 %s.%s 은(는) NOT NULL + 기본값 없음이라 자동 추가를 건너뜀", table.name, col.name)
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {q(table.name)} ADD COLUMN {_column_ddl(col, engine)}"))
            added.append(f"{table.name}.{col.name}")
    if added:
        log.info("DB 컬럼 추가: %s", ", ".join(added))
    return added
