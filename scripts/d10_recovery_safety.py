"""Safety checks for isolated D10 recovery experiments."""

from urllib.parse import urlparse


def assert_isolated_d10_environment(settings):
    """Refuse to run synthetic recovery tests outside the isolated local setup."""
    database = urlparse(settings.database_url)
    redis = urlparse(settings.redis_url)

    safe_database = (
        database.scheme == "postgresql+asyncpg"
        and database.hostname in {"localhost", "127.0.0.1"}
        and database.port == 5433
        and database.path == "/carecover_d10_test"
    )

    safe_redis = (
        redis.scheme == "redis"
        and redis.hostname in {"localhost", "127.0.0.1"}
        and redis.port == 6380
    )

    if settings.app_env != "local" or not safe_database or not safe_redis:
        raise RuntimeError(
            "D10 recovery tests require APP_ENV=local, "
            "PostgreSQL localhost:5433/carecover_d10_test, "
            "and Redis localhost:6380. Refusing to continue."
        )
