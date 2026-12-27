# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api

TAXES = "account.account_reports_taxes_and_fiscal_menu"
GROUPS = (
    "account.group_account_manager",
    "account.group_account_user",
    "account.group_account_readonly",
)
# (menu, sequence it had, sequence)
RETURNS = (("menu_dutch_vat_return", 10, 10), ("menu_dutch_audit_file", 20, 50))
COPIES = ("menu_dutch_general_ledger", "menu_dutch_trial_balance")


def _menus_to_taxes(env):
    """The heading Netherlands goes: its returns to the other tax returns, and the general
    ledger and trial balance were there twice. What somebody moved stays where it is."""

    def ref(name):
        name = name if "." in name else f"pan_l10n_nl_books.{name}"
        return env.ref(name, raise_if_not_found=False)

    heading, taxes = ref("menu_dutch_bookkeeping"), ref(TAXES)
    if (
        not heading
        or not heading.active
        or not taxes
        or heading.parent_id != env.ref("account.menu_finance_reports", False)
    ):
        return
    for name, old, new in RETURNS:
        menu = ref(name)
        if menu and menu.parent_id == heading:
            vals = {"parent_id": taxes.id}
            if not menu.group_ids:
                vals["group_ids"] = [Command.link(ref(group).id) for group in GROUPS]
            if menu.sequence == old:
                vals["sequence"] = new
            menu.write(vals)
    for name in COPIES:
        menu = ref(name)
        if menu and menu.parent_id == heading:
            menu.unlink()
    if not heading.with_context(active_test=False).child_id:
        heading.unlink()


def migrate(cr, version):
    _menus_to_taxes(api.Environment(cr, api.SUPERUSER_ID, {}))
    _icp_company(cr)


def _icp_company(cr):
    """The ICP lines had only the company of the return itself. No amount changes."""
    cr.execute(
        """UPDATE pan_l10n_nl_icp_line line
              SET company_id = statement.company_id
             FROM l10n_nl_vat_statement statement
            WHERE statement.id = line.statement_id AND line.company_id IS NULL"""
    )
