"""constrain settled over sequence

Revision ID: dff01b17b1e0
Revises: aeaf1b34e577
Create Date: 2026-12-24 19:59:58.715229

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'dff01b17b1e0'
down_revision: Union[str, None] = 'aeaf1b34e577'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_over_results_positive_sequence"),
        "over_results",
        "seq > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_over_results_positive_sequence"),
        "over_results",
        type_="check",
    )
