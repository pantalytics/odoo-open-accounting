# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def migrate(cr, version):
    """What the bills of open payment orders say, kept with their lines. A line of less than
    what is open can be a part payment, or a bill that went up since: nobody can tell, so
    it is left empty and the order asks. Orders that are done stay as they are."""
    cr.execute(
        """
        ALTER TABLE account_payment_line
            ADD COLUMN IF NOT EXISTS bill_currency_id integer,
            ADD COLUMN IF NOT EXISTS bill_open_amount numeric,
            ADD COLUMN IF NOT EXISTS bill_bank_id integer,
            ADD COLUMN IF NOT EXISTS bill_date_due date
        """
    )
    cr.execute(
        """
        UPDATE account_payment_line line
           SET bill_currency_id = item.currency_id,
               bill_open_amount = line.amount_currency,
               bill_bank_id = move.partner_bank_id,
               bill_date_due = item.date_maturity
          FROM account_move_line item, account_move move, account_payment_order ord
         WHERE item.id = line.move_line_id
           AND move.id = item.move_id
           AND ord.id = line.order_id
           AND ord.state IN ('draft', 'open')
           AND line.currency_id = item.currency_id
           AND ROUND(line.amount_currency, 2) = ROUND(
                 item.amount_residual_currency
                 * CASE WHEN ord.payment_type = 'outbound' THEN -1 ELSE 1 END, 2)
        """
    )
