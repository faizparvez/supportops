"""A minimal pgvector column type, so the app needs no `pgvector` Python package (spec 03, R5).

pgvector reads and writes vectors as text like "[0.1,0.2]". Converting a list of floats to and
from that form is all a column type needs; numpy and the extra dependency aren't worth it here.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy import cast
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.elements import BindParameter, ColumnElement
from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType[list[float]]):
    """`vector(N)`: a list of floats in Python, pgvector's text form on the wire."""

    cache_ok = True

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dimension})"

    def bind_processor(self, dialect: Dialect) -> Callable[[list[float] | None], str | None]:
        def process(value: list[float] | None) -> str | None:
            if value is None:
                return None
            return "[" + ",".join(repr(float(x)) for x in value) + "]"

        return process

    def bind_expression(self, bindvalue: BindParameter[list[float]]) -> ColumnElement[list[float]]:
        # The driver sends text; an explicit cast means the insert never relies on an implicit
        # text-to-vector cast, and the database also checks the dimension.
        return cast(bindvalue, self)

    def result_processor(
        self, dialect: Dialect, coltype: object
    ) -> Callable[[str | None], list[float] | None]:
        def process(value: str | None) -> list[float] | None:
            if value is None:
                return None
            return [float(x) for x in value.strip("[]").split(",")]

        return process
