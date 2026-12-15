from supportops.db.engine import to_libpq_url


def test_to_libpq_url() -> None:
    url = "postgresql+psycopg://user:s3cret@ep-x.neon.tech/supportops?sslmode=require"

    assert to_libpq_url(url) == "postgresql://user:s3cret@ep-x.neon.tech/supportops?sslmode=require"
