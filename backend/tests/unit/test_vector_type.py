"""The local pgvector column type (spec 03, R5): DDL, and the text form in both directions."""

from sqlalchemy import Column, MetaData, Table, insert
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import psycopg

from supportops.db.types import Vector

DIALECT = psycopg.dialect()


def test_column_spec_names_the_dimension() -> None:
    assert Vector(384).get_col_spec() == "vector(384)"


def test_bind_processor_writes_pgvector_text() -> None:
    process = Vector(2).bind_processor(DIALECT)

    assert process([0.1, 0.2]) == "[0.1,0.2]"
    assert process(None) is None


def test_bind_expression_casts_to_vector() -> None:
    table = Table("t", MetaData(), Column("embedding", Vector(2)))

    compiled = str(insert(table).values(embedding=[0.1, 0.2]).compile(dialect=postgresql.dialect()))

    assert "CAST(" in compiled
    assert "AS vector(2))" in compiled, "the cast also checks the dimension"


def test_result_processor_reverses_the_text_form() -> None:
    process = Vector(2).result_processor(DIALECT, None)

    assert process("[0.1,0.2]") == [0.1, 0.2]
    assert process(None) is None


def test_round_trip() -> None:
    vector = [0.25, -1.0, 3e-05]
    write = Vector(3).bind_processor(DIALECT)
    read = Vector(3).result_processor(DIALECT, None)

    assert read(write(vector)) == vector
