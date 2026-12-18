"""Version the prototype schema, preserving records in an existing database."""

from alembic import op
import sqlalchemy as sa

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Keep this metadata frozen; future schema edits belong in new revisions.
    schema = sa.MetaData()
    statuses = sa.Enum("OPEN", "INVESTIGATING", "RESOLVED", name="incidentstatus")
    incidents = sa.Table(
        "incidents", schema,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("display_id", sa.String(32), nullable=False, unique=True, index=True),
        sa.Column("service", sa.String(128), nullable=False, index=True),
        sa.Column("environment", sa.String(64), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("symptoms", sa.Text(), nullable=False),
        sa.Column("logs", sa.Text(), nullable=False),
        sa.Column("status", statuses, nullable=False),
        sa.Column("cause", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    sa.Table(
        "actions", schema,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("incident_id", sa.ForeignKey(incidents.c.id, ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("cause", sa.String(128), nullable=False),
        sa.Column("action", sa.String(256), nullable=False),
        sa.Column("result", sa.String(32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
    )
    sa.Table(
        "incident_diagnoses", schema,
        sa.Column("incident_id", sa.ForeignKey(incidents.c.id, ondelete="CASCADE"), primary_key=True),
        sa.Column("recommendation_id", sa.String(36), nullable=False, unique=True),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("decision", sa.String(16)),
    )
    sa.Table(
        "changes", schema,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("service", sa.String(128), nullable=False, index=True),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    sa.Table(
        "checks", schema,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("incident_id", sa.ForeignKey(incidents.c.id, ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
    )
    sa.Table(
        "agent_steps", schema,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("incident_id", sa.ForeignKey(incidents.c.id, ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("step", sa.String(64), nullable=False),
        sa.Column("tool", sa.String(128), nullable=False),
        sa.Column("input", sa.Text(), nullable=False),
        sa.Column("output", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    users = sa.Table(
        "users", schema,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(160), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
    )
    sa.Table(
        "login_sessions", schema,
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.ForeignKey(users.c.id, ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False, index=True),
    )

    connection = op.get_bind()
    inspector = sa.inspect(connection)
    existing = set(inspector.get_table_names())
    for table in schema.tables.values():
        if table.name not in existing:
            continue
        actual = {column["name"]: column for column in inspector.get_columns(table.name)}
        expected = set(table.columns.keys())
        if actual.keys() != expected:
            raise RuntimeError(f"Legacy schema {table.name} has incompatible columns; reconcile it before migration.")
        for column in table.columns:
            existing_column = actual[column.name]
            if (existing_column["type"]._type_affinity != column.type._type_affinity
                    or existing_column["nullable"] != column.nullable
                    or getattr(existing_column["type"], "length", None) != getattr(column.type, "length", None)):
                raise RuntimeError(f"Legacy schema {table.name}.{column.name} has an incompatible type or nullability.")
        actual_pk = set(inspector.get_pk_constraint(table.name)["constrained_columns"])
        if actual_pk != set(table.primary_key.columns.keys()):
            raise RuntimeError(f"Legacy schema {table.name} has incompatible primary key.")
        actual_unique = {frozenset(item["column_names"]) for item in inspector.get_unique_constraints(table.name)}
        actual_unique.update(frozenset(item["column_names"]) for item in inspector.get_indexes(table.name) if item["unique"])
        expected_unique = {frozenset(item.columns.keys()) for item in table.constraints if isinstance(item, sa.UniqueConstraint)}
        expected_unique.update(frozenset(item.columns.keys()) for item in table.indexes if item.unique)
        if actual_unique != expected_unique:
            raise RuntimeError(f"Legacy schema {table.name} has incompatible uniqueness constraints.")
        actual_foreign_keys = {
            (tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]), item.get("options", {}).get("ondelete"))
            for item in inspector.get_foreign_keys(table.name)
        }
        expected_foreign_keys = {
            (tuple(item.columns.keys()), item.referred_table.name, tuple(element.column.name for element in item.elements), item.ondelete)
            for item in table.foreign_key_constraints
        }
        if actual_foreign_keys != expected_foreign_keys:
            raise RuntimeError(f"Legacy schema {table.name} has incompatible foreign keys.")
    schema.create_all(connection, checkfirst=True)


def downgrade():
    raise RuntimeError("Baseline downgrade could destroy legacy records; restore a verified backup instead.")
