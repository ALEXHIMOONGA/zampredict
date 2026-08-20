"""Query-string driven pagination, sorting and filtering helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from typing import Any, Iterable, Sequence

from flask import request, url_for


@dataclass(slots=True)
class PageRequest:
    page: int = 1
    per_page: int = 25
    sort: str | None = None
    direction: str = "desc"
    search: str | None = None
    filters: dict[str, Any] = field(default_factory=dict)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    @classmethod
    def from_request(
        cls,
        *,
        default_sort: str | None = None,
        allowed_sorts: Sequence[str] = (),
        default_per_page: int = 25,
        max_per_page: int = 200,
        filter_keys: Sequence[str] = (),
    ) -> "PageRequest":
        args = request.args
        try:
            page = max(int(args.get("page", 1)), 1)
        except ValueError:
            page = 1
        try:
            per_page = int(args.get("per_page", default_per_page))
        except ValueError:
            per_page = default_per_page
        per_page = max(5, min(per_page, max_per_page))

        sort = args.get("sort") or default_sort
        if allowed_sorts and sort not in allowed_sorts:
            sort = default_sort
        direction = (args.get("dir") or "desc").lower()
        if direction not in {"asc", "desc"}:
            direction = "desc"

        filters = {key: args.get(key) for key in filter_keys if args.get(key)}
        return cls(
            page=page,
            per_page=per_page,
            sort=sort,
            direction=direction,
            search=(args.get("q") or "").strip() or None,
            filters=filters,
        )


@dataclass(slots=True)
class Page:
    items: list[Any]
    total: int
    page: int
    per_page: int

    @property
    def pages(self) -> int:
        return max(ceil(self.total / self.per_page), 1) if self.per_page else 1

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def prev_page(self) -> int:
        return max(self.page - 1, 1)

    @property
    def next_page(self) -> int:
        return min(self.page + 1, self.pages)

    @property
    def start_index(self) -> int:
        return 0 if not self.total else (self.page - 1) * self.per_page + 1

    @property
    def end_index(self) -> int:
        return min(self.page * self.per_page, self.total)

    def window(self, radius: int = 2) -> list[int | None]:
        """Return a compact page window, using ``None`` for ellipsis gaps."""
        if self.pages <= 7:
            return list(range(1, self.pages + 1))
        pages: list[int | None] = [1]
        low = max(2, self.page - radius)
        high = min(self.pages - 1, self.page + radius)
        if low > 2:
            pages.append(None)
        pages.extend(range(low, high + 1))
        if high < self.pages - 1:
            pages.append(None)
        pages.append(self.pages)
        return pages

    def to_dict(self, serializer=None) -> dict[str, Any]:
        return {
            "items": [serializer(i) if serializer else i for i in self.items],
            "meta": {
                "page": self.page,
                "per_page": self.per_page,
                "total": self.total,
                "pages": self.pages,
                "has_prev": self.has_prev,
                "has_next": self.has_next,
            },
        }


def paginate_query(query, page_request: PageRequest) -> Page:
    """Paginate a SQLAlchemy 2.0 select via Flask-SQLAlchemy's session."""
    from app.extensions import db
    from sqlalchemy import func, select

    count_stmt = select(func.count()).select_from(query.subquery())
    total = db.session.execute(count_stmt).scalar_one()
    items = (
        db.session.execute(
            query.limit(page_request.per_page).offset(page_request.offset)
        )
        .scalars()
        .all()
    )
    return Page(items=list(items), total=total, page=page_request.page, per_page=page_request.per_page)


def page_url(endpoint: str, page: int, **extra: Any) -> str:
    """Build a URL preserving current query parameters but overriding page."""
    args = request.args.to_dict()
    args.update(extra)
    args["page"] = page
    view_args = dict(request.view_args or {})
    view_args.update(args)
    return url_for(endpoint, **view_args)


def sort_url(endpoint: str, column: str) -> str:
    args = request.args.to_dict()
    current_sort = args.get("sort")
    current_dir = args.get("dir", "desc")
    args["sort"] = column
    args["dir"] = "asc" if current_sort == column and current_dir == "desc" else "desc"
    args["page"] = 1
    view_args = dict(request.view_args or {})
    view_args.update(args)
    return url_for(endpoint, **view_args)


def chunked(iterable: Iterable[Any], size: int) -> Iterable[list[Any]]:
    batch: list[Any] = []
    for item in iterable:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
