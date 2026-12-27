"""imports: several files per batch (#19)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-27

A batch's files move to `import_files` (original bytes kept for re-parsing, decision 51). Each
staged row records its file and its row number in that file; `row_number` stays the batch-wide
order of the combined rows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_files",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("raw", sa.LargeBinary(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batches.id"],
            name=op.f("fk_import_files_batch_id_import_batches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=op.f("fk_import_files_household_id_households"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_files")),
        sa.UniqueConstraint("batch_id", "position", name=op.f("uq_import_files_batch_id_position")),
    )
    op.create_index(
        op.f("ix_import_files_household_id"), "import_files", ["household_id"], unique=False
    )
    # Every existing batch has exactly one file.
    op.execute(
        """
        INSERT INTO import_files (id, household_id, batch_id, position, filename, raw)
        SELECT gen_random_uuid(), household_id, id, 0, filename, raw FROM import_batches
        """
    )
    op.add_column("import_rows", sa.Column("file_id", sa.Uuid(), nullable=True))
    op.add_column("import_rows", sa.Column("file_row", sa.Integer(), nullable=True))
    op.execute(
        """
        UPDATE import_rows r SET file_id = f.id, file_row = r.row_number
        FROM import_files f WHERE f.batch_id = r.batch_id
        """
    )
    op.alter_column("import_rows", "file_id", nullable=False)
    op.alter_column("import_rows", "file_row", nullable=False)
    op.create_foreign_key(
        op.f("fk_import_rows_file_id_import_files"),
        "import_rows",
        "import_files",
        ["file_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(op.f("ix_import_rows_file_id"), "import_rows", ["file_id"], unique=False)
    op.drop_column("import_batches", "raw")


def downgrade() -> None:
    # Keeps each batch's first file only; rows of later files go with them. Broker statement
    # summaries go back to the single `statement` (the first file's) the old code reads.
    op.execute(
        """
        UPDATE import_batches SET options = (options - 'statements' - 'other_accounts')
            || jsonb_build_object('statement', (options -> 'statements' -> 0)
                || jsonb_build_object('other_accounts',
                    coalesce(options -> 'other_accounts', '[]'::jsonb)))
        WHERE options ? 'statements' AND jsonb_array_length(options -> 'statements') > 0
        """
    )
    op.add_column("import_batches", sa.Column("raw", sa.LargeBinary(), nullable=True))
    op.execute(
        """
        UPDATE import_batches b SET raw = f.raw
        FROM import_files f WHERE f.batch_id = b.id AND f.position = (
            SELECT min(position) FROM import_files WHERE batch_id = b.id
        )
        """
    )
    op.execute("UPDATE import_batches SET raw = '' WHERE raw IS NULL")
    op.alter_column("import_batches", "raw", nullable=False)
    op.execute(
        """
        DELETE FROM import_rows r USING import_files f
        WHERE f.id = r.file_id AND f.position > (
            SELECT min(position) FROM import_files WHERE batch_id = f.batch_id
        )
        """
    )
    op.drop_index(op.f("ix_import_rows_file_id"), table_name="import_rows")
    op.drop_constraint(
        op.f("fk_import_rows_file_id_import_files"), "import_rows", type_="foreignkey"
    )
    op.drop_column("import_rows", "file_row")
    op.drop_column("import_rows", "file_id")
    op.drop_index(op.f("ix_import_files_household_id"), table_name="import_files")
    op.drop_table("import_files")
