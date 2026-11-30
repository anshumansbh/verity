"""Programmatic access to the Alembic environment shipped inside the package."""

from alembic.config import Config
from alembic.script import ScriptDirectory

SCRIPT_LOCATION = "verity.db:migrations"


def alembic_config(database_url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", SCRIPT_LOCATION)
    if database_url is not None:
        # '%' must be escaped for ConfigParser interpolation.
        cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def script_heads() -> frozenset[str]:
    return frozenset(ScriptDirectory.from_config(alembic_config()).get_heads())
