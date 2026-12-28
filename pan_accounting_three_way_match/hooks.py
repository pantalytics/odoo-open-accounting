# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def pre_init_hook(env):
    """No company has the setting yet, so every answer is empty. With the column there,
    Odoo does not go over all entries of all years to find that out."""
    env.cr.execute(
        "ALTER TABLE account_move ADD COLUMN IF NOT EXISTS pan_should_be_paid varchar"
    )
