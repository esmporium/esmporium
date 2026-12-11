"""one source vocabulary and a branch point per pair of axes

Revision ID: d9512c350d12
Revises: 0cb639d37c84
Create Date: 2026-12-11 12:38:01.104259

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

# SQLModel's string columns autogenerate as `sqlmodel.sql.sqltypes.AutoString`,
# so migration scripts need this importable even though it looks unused.
# The submodule is imported explicitly (rather than just `import sqlmodel`)
# so that type checkers can see where `AutoString` comes from.
import sqlmodel.sql.sqltypes
from alembic import op

revision: str = "d9512c350d12"
down_revision: str | None = "0cb639d37c84"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration"""
    # A parent read from the search index is recorded under the source name every other
    # table uses for it. The column is a plain string, so only the stored value changes.
    op.execute(
        "UPDATE datasetversionparentinfo SET source = 'search_record' "
        "WHERE source = 'search_metadata'"
    )

    # A branch point is now one per published branch point *per pair of axes*, so the
    # one-per-parent-info uniqueness becomes an expression index. Written by hand:
    # autogenerate cannot compare expression indexes on SQLite.
    with op.batch_alter_table("datasetversionbranchpoint", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_datasetversionbranchpoint_parent_info_id"))
        batch_op.create_index(
            batch_op.f("ix_datasetversionbranchpoint_parent_info_id"),
            ["parent_info_id"],
            unique=False,
        )

    op.create_index(
        "datasetversionbranchpoint_identity_idx",
        "datasetversionbranchpoint",
        [
            "parent_info_id",
            "in_parent_units",
            sa.text("coalesce(in_child_units, '')"),
        ],
        unique=True,
    )


def downgrade() -> None:
    """Undo this migration"""
    op.drop_index(
        "datasetversionbranchpoint_identity_idx",
        table_name="datasetversionbranchpoint",
    )
    with op.batch_alter_table("datasetversionbranchpoint", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_datasetversionbranchpoint_parent_info_id"))
        batch_op.create_index(
            batch_op.f("ix_datasetversionbranchpoint_parent_info_id"),
            ["parent_info_id"],
            unique=True,
        )

    op.execute(
        "UPDATE datasetversionparentinfo SET source = 'search_metadata' "
        "WHERE source = 'search_record'"
    )
