"""Generic repository base.

The repository layer is the only place that talks to `db.session`. Services
compose repositories; views compose services. This keeps query logic testable
and stops SQL leaking into templates or blueprints.
"""

from __future__ import annotations

from typing import Any, Generic, Iterable, Sequence, TypeVar

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Query

from app.extensions import db
from app.utils.errors import NotFoundError
from app.utils.pagination import Page, PageRequest

T = TypeVar("T")


class BaseRepository(Generic[T]):
    model: type[T]

    def __init__(self, session=None):
        self.session = session or db.session

    # -- reads ------------------------------------------------------------
    def get(self, entity_id: int) -> T | None:
        return self.session.get(self.model, entity_id)

    def get_or_404(self, entity_id: int) -> T:
        entity = self.get(entity_id)
        if entity is None:
            raise NotFoundError(f"{self.model.__name__} {entity_id} was not found.")
        return entity

    def get_by(self, **filters: Any) -> T | None:
        stmt = select(self.model).filter_by(**filters).limit(1)
        return self.session.execute(stmt).scalars().first()

    def list_by(self, *, order_by=None, limit: int | None = None, **filters: Any) -> list[T]:
        stmt = select(self.model).filter_by(**filters)
        if order_by is not None:
            stmt = stmt.order_by(order_by)
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.execute(stmt).scalars().all())

    def all(self, *, order_by=None) -> list[T]:
        stmt = select(self.model)
        if order_by is not None:
            stmt = stmt.order_by(order_by)
        return list(self.session.execute(stmt).scalars().all())

    def count(self, **filters: Any) -> int:
        stmt = select(func.count()).select_from(self.model)
        if filters:
            stmt = stmt.filter_by(**filters)
        return int(self.session.execute(stmt).scalar_one())

    def exists(self, **filters: Any) -> bool:
        return self.count(**filters) > 0

    def paginate(self, stmt: Select, page_request: PageRequest) -> Page:
        total = int(
            self.session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        )
        rows = (
            self.session.execute(stmt.limit(page_request.per_page).offset(page_request.offset))
            .scalars()
            .all()
        )
        return Page(
            items=list(rows),
            total=total,
            page=page_request.page,
            per_page=page_request.per_page,
        )

    # -- writes -----------------------------------------------------------
    def add(self, entity: T, *, flush: bool = True) -> T:
        self.session.add(entity)
        if flush:
            self.session.flush()
        return entity

    def add_all(self, entities: Iterable[T], *, flush: bool = True) -> None:
        self.session.add_all(list(entities))
        if flush:
            self.session.flush()

    def bulk_insert(self, mappings: Sequence[dict[str, Any]]) -> int:
        if not mappings:
            return 0
        self.session.bulk_insert_mappings(self.model, list(mappings))
        return len(mappings)

    def create(self, **attrs: Any) -> T:
        entity = self.model(**attrs)  # type: ignore[call-arg]
        return self.add(entity)

    def update(self, entity: T, **attrs: Any) -> T:
        for key, value in attrs.items():
            if hasattr(entity, key):
                setattr(entity, key, value)
        self.session.flush()
        return entity

    def delete(self, entity: T) -> None:
        self.session.delete(entity)
        self.session.flush()

    def delete_where(self, **filters: Any) -> int:
        stmt = delete(self.model).filter_by(**filters)
        result = self.session.execute(stmt)
        return int(result.rowcount or 0)

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()
