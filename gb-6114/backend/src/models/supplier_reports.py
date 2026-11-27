from sqlalchemy import JSON, BigInteger, Column, Integer, String, Table, UniqueConstraint

from .base import metadata


supplier_reports = Table(
    "supplier_reports",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("batch", String(64), nullable=False),
    Column("report_no", Integer, nullable=False),
    Column("content_hash", String(64), nullable=False),
    Column("payload", JSON(none_as_null=True), nullable=False),
    Column("actor", String(48), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    UniqueConstraint("batch", "report_no", name="uq_supplier_report_batch_no"),
)


supplier_report_conflicts = Table(
    "supplier_report_conflicts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("batch", String(64), nullable=False, index=True),
    Column("report_no", Integer, nullable=False),
    Column("content_hash", String(64), nullable=False),
    Column("payload", JSON(none_as_null=True), nullable=False),
    Column("reason", String(320), nullable=False),
    Column("actor", String(48), nullable=False),
    Column("created_at", BigInteger, nullable=False),
)


supplier_handoffs = Table(
    "supplier_handoffs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("batch", String(64), nullable=False),
    Column("end_no", Integer, nullable=False),
    Column("digest", String(64), nullable=False),
    Column("snapshot", JSON(none_as_null=True), nullable=False),
    Column("actor", String(48), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    UniqueConstraint("batch", "end_no", name="uq_supplier_handoff_batch_end"),
)
