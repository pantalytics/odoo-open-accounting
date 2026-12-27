# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def migrate(cr, version):
    """The entries of changes that were made before, and what took them back"""
    cr.execute(
        """
        WITH RECURSIVE changes AS (
                SELECT move_id AS id FROM pan_asset_change WHERE move_id IS NOT NULL
                 UNION
                SELECT move.id FROM account_move move
                  JOIN changes ON move.reversed_entry_id = changes.id)
        UPDATE account_move_line line
           SET pan_no_cash = TRUE
          FROM changes
         WHERE line.move_id = changes.id
           AND NOT EXISTS (
                SELECT FROM account_move_line item
                  JOIN account_account account ON account.id = item.account_id
                 WHERE item.move_id = changes.id
                   AND account.account_type = 'asset_cash')
        """
    )
