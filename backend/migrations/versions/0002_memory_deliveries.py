"""Persist memory deliveries and retry leases."""
from alembic import op
import sqlalchemy as sa

revision = "0002_memory_deliveries"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("memory_deliveries"):
        columns = {column["name"]: column for column in inspector.get_columns("memory_deliveries")}
        required = {"id", "incident_id", "document_id", "display_id", "service", "narrative",
                    "attempts", "available_at", "delivered_at", "lease_id"}
        nullable = {"delivered_at", "lease_id"}
        lengths = {"id": 36, "incident_id": 36, "document_id": 128, "display_id": 32, "service": 128,
                   "lease_id": 36}
        indexes = inspector.get_indexes("memory_deliveries")
        unique = inspector.get_unique_constraints("memory_deliveries")
        if (set(columns) != required
                or any(column["nullable"] != (name in nullable) for name, column in columns.items())
                or any(not isinstance(columns[name]["type"], sa.String)
                       or columns[name]["type"].length != length for name, length in lengths.items())
                or not isinstance(columns["narrative"]["type"], sa.Text)
                or not isinstance(columns["attempts"]["type"], sa.Integer)
                or any(not isinstance(columns[name]["type"], sa.DateTime) for name in ("available_at", "delivered_at"))
                or inspector.get_pk_constraint("memory_deliveries")["constrained_columns"] != ["id"]
                or not any(item["column_names"] == ["document_id"] for item in unique + [
                    item for item in indexes if item.get("unique")
                ])
                or not {"ix_memory_deliveries_incident_id", "ix_memory_deliveries_available_at"}
                <= {item["name"] for item in indexes}
                or not any(item["constrained_columns"] == ["incident_id"] and item["referred_table"] == "incidents"
                           for item in inspector.get_foreign_keys("memory_deliveries"))):
            raise RuntimeError("Existing memory delivery schema is incompatible")
        return
    op.create_table(
        "memory_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("incident_id", sa.String(36), sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.String(128), nullable=False, unique=True),
        sa.Column("display_id", sa.String(32), nullable=False),
        sa.Column("service", sa.String(128), nullable=False),
        sa.Column("narrative", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("lease_id", sa.String(36), nullable=True),
    )
    op.create_index("ix_memory_deliveries_incident_id", "memory_deliveries", ["incident_id"])
    op.create_index("ix_memory_deliveries_available_at", "memory_deliveries", ["available_at"])


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back the memory delivery schema")
