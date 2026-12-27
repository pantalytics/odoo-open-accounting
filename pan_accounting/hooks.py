# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, fields


def post_init_hook(env):
    companies = env["res.company"].search([])
    companies._pan_set_follow_up()
    env["account.chart.template"]._pan_set_bank_fees_account(companies)
    env["account.journal"].search([("type", "=", "bank")])._pan_add_sepa_transfer()
    _post_depreciation_by_itself(env)


def _post_depreciation_by_itself(env):
    """Depreciation is posted when its date has come. The OCA ships this job switched off.
    It stays off in books that have depreciation waiting from before: the first night would
    book all of it. Post Depreciation in the menu does that when the bookkeeper wants it."""
    cron = env.ref(
        "account_asset_management.ir_cron_assets_generator", raise_if_not_found=False
    )
    waiting = env["account.asset.line"].search_count(
        [
            ("type", "=", "depreciate"),
            ("init_entry", "=", False),
            ("move_check", "=", False),
            ("line_date", "<", fields.Date.today()),
        ],
        limit=1,
    )
    if cron and not waiting:
        cron.active = True


def uninstall_hook(env):
    """Community's own groups and menu get their names and links back."""

    def ref(xmlid):
        return env.ref(xmlid, raise_if_not_found=False)

    user, readonly = (
        ref("account.group_account_user"),
        ref("account.group_account_readonly"),
    )
    manager, menu = ref("account.group_account_manager"), ref("account.menu_finance")
    if manager and user:
        manager.implied_ids = [Command.unlink(user.id)]
    if user:
        user.write({"name": "Show Full Accounting Features", "privilege_id": False})
    if readonly:
        readonly.write(
            {"name": "Show Accounting Features - Readonly", "privilege_id": False}
        )
    if menu:
        menu._pan_accounting_icon_back()
    env["res.company"]._pan_menus_back()


def keep_bill_terms(cr):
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
           AND ROUND(line.amount_currency, 6) = ROUND(
                 item.amount_residual_currency
                 * CASE WHEN ord.payment_type = 'outbound' THEN -1 ELSE 1 END, 6)
        """
    )


def pre_init_hook(env):
    """A first install in books with payment orders is the same as an upgrade"""
    keep_bill_terms(env.cr)
    mark_untouched_lines(env.cr)


def mark_untouched_lines(cr):
    """A bank line that nothing was found for kept what the screen shows from the day of
    the import. Nobody chose anything on it, so the screen can look for an invoice."""
    cr.execute(
        """
        UPDATE account_bank_statement_line line
           SET reconcile_data = reconcile_data || '{"pan_untouched": true}'
         WHERE NOT COALESCE(is_reconciled, FALSE)
           AND jsonb_typeof(reconcile_data) = 'object'
           AND NOT EXISTS (
                   SELECT 1
                     FROM jsonb_array_elements(reconcile_data -> 'data') row
                    WHERE row ->> 'kind' NOT IN ('liquidity', 'suspense')
               )
        """
    )


def repair_date_formats(cr):
    """The screen showed DD-MM-JJJJ as the example in Dutch, and only DD and MM were
    understood"""
    cr.execute(
        """
        UPDATE account_statement_import_sheet_mapping
           SET timestamp_format = REGEXP_REPLACE(
                   REGEXP_REPLACE(timestamp_format, '(jjjj|aaaa)', '%Y', 'i'),
                   '(jj|aa)', '%y', 'i')
         WHERE timestamp_format ~* '%d.*%m|%m.*%d'
           AND timestamp_format ~* 'jj|aa'
        """
    )
