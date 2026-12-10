from alembic import context

from backend.app.database import engine
from backend.app.models import (
    batches,  # noqa: F401
    control,  # noqa: F401
    predictions,  # noqa: F401
)
from backend.app.models.telemetry import Base


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        url=engine.url.render_as_string(hide_password=False),
        target_metadata=Base.metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
elif connection := context.config.attributes.get("connection"):
    migrate(connection)
else:
    with engine.connect() as connection:
        migrate(connection)
