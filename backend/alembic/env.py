from alembic import context
from sqlalchemy import create_engine, pool

from ledger import models  # noqa: F401  (registers tables on Base.metadata)
from ledger.config import Settings
from ledger.db import Base

config = context.config
url = config.get_main_option("sqlalchemy.url") or Settings().database_url

connectable = create_engine(url, poolclass=pool.NullPool)
with connectable.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
