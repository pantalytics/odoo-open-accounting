# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The OCA modules each bring their own menu and words. This puts them where a bookkeeper
looks for them: Accounting for the daily work, Reporting for the reports, one word for one
thing. It runs at every install and upgrade, and passes over what is not there."""

from odoo import Command, api, models

READONLY = "account.group_account_readonly"
USER = "account.group_account_user"
MANAGER = "account.group_account_manager"
PRIVILEGE = "account.res_groups_privilege_accounting"
CREDIT = "account_credit_control."
LEDGER = "account_financial_report."
ENTRIES = "account.account_transactions_menu"
CLOSING = "account.account_closing_menu"
PARTNERS = "account.account_reports_partners_reports_menu"
MANAGEMENT = "pan_accounting.menu_management"
LEDGERS = "pan_accounting.menu_ledgers"

# (menu, name, parent, sequence, group); None: leave it as it is
MENUS = (
    ("account.menu_finance", "Accounting", None, None, None),
    (
        "account_statement_import_file.account_statement_import_menu",
        "Import Bank Statement",
        ENTRIES,
        11,
        None,
    ),
    ("account_reconcile_oca.account_account_reconcile_menu", None, ENTRIES, 12, None),
    ("account_asset_management.account_asset_menu", None, MANAGEMENT, 10, None),
    ("account_budget_oca.menu_act_crossovered_budget_view", None, MANAGEMENT, 20, None),
    (
        "account_asset_management.account_asset_compute_menu",
        "Post Depreciation",
        CLOSING,
        10,
        None,
    ),
    (
        "account_lock_date_update.account_update_lock_date_menu",
        None,
        CLOSING,
        20,
        MANAGER,
    ),
    (CREDIT + "base_credit_control_menu", "Follow-up", None, 5, None),
    (CREDIT + "credit_control_run_menu", "Follow-up Runs", None, None, None),
    (CREDIT + "credit_control_line_action_menu", "Overdue Items", None, None, None),
    (
        CREDIT + "credit_control_communication_action_menu",
        "Reminders Sent",
        None,
        None,
        None,
    ),
    (
        CREDIT + "credit_control_manual_action_menu",
        "Manual Follow-ups",
        None,
        None,
        None,
    ),
    (CREDIT + "base_credit_control_configuration_menu", "Follow-up", None, None, None),
    (
        CREDIT + "credit_policy_configuration_action_menu",
        "Follow-up Levels",
        None,
        None,
        None,
    ),
    (CREDIT + "credit_control_analysis_menu", "Follow-up Analysis", PARTNERS, 60, None),
    (LEDGER + "menu_general_ledger_wizard", None, LEDGERS, None, None),
    (LEDGER + "menu_trial_balance_wizard", None, LEDGERS, None, None),
    (LEDGER + "menu_journal_ledger_wizard", None, LEDGERS, None, None),
    (LEDGER + "menu_aged_partner_balance_wizard", None, PARTNERS, None, READONLY),
    (LEDGER + "menu_open_items_wizard", None, PARTNERS, None, READONLY),
    (
        LEDGER + "menu_vat_report_wizard",
        None,
        "account.account_reports_taxes_and_fiscal_menu",
        None,
        READONLY,
    ),
    (
        "account_asset_management.account_asset_report_menu",
        "Assets",
        None,
        None,
        READONLY,
    ),
    ("mis_builder.mis_report_finance_menu", "Custom Reports", None, None, None),
    ("mis_builder.mis_report_conf_menu", "Custom Reports", None, None, None),
)

# Where the OCA has the menus that hang under one of ours, or under another of Community's.
ENTRIES_OCA = "account.menu_finance_entries"
REPORTS_OCA = "account.menu_finance_reports"
ASSETS_OCA = "account_asset_management.menu_finance_assets"
OCA_PARENTS = {
    "account_statement_import_file.account_statement_import_menu": ENTRIES_OCA,
    "account_reconcile_oca.account_account_reconcile_menu": ENTRIES_OCA,
    "account_asset_management.account_asset_menu": ASSETS_OCA,
    "account_asset_management.account_asset_compute_menu": ASSETS_OCA,
    "account_budget_oca.menu_act_crossovered_budget_view": ENTRIES_OCA,
    "account_lock_date_update.account_update_lock_date_menu": ENTRIES_OCA,
    CREDIT + "credit_control_analysis_menu": REPORTS_OCA,
    **{
        f"{LEDGER}menu_{name}_wizard": LEDGER + "menu_oca_reports"
        for name in (
            "general_ledger",
            "trial_balance",
            "journal_ledger",
            "aged_partner_balance",
            "open_items",
            "vat_report",
        )
    },
}

# The aged balance and the open items need accounts: start with the ones they are about.
OPEN_ACCOUNTS = (
    "{'default_receivable_accounts_only': True, 'default_payable_accounts_only': True}"
)
ACTIONS = {
    CREDIT + "credit_control_run": {"name": "Follow-up Runs"},
    CREDIT + "credit_control_line_action": {"name": "Overdue Items"},
    CREDIT + "credit_control_communication_action": {"name": "Reminders Sent"},
    CREDIT + "credit_policy_configuration_action": {"name": "Follow-up Levels"},
    "account_asset_management.account_asset_compute_action": {
        "name": "Post Depreciation"
    },
    LEDGER + "action_aged_partner_balance_wizard": {"context": OPEN_ACCOUNTS},
    LEDGER + "action_open_items_wizard": {"context": OPEN_ACCOUNTS},
}

# Community hides the bookkeeping groups. Show them on the user form, and let the
# administrator of Accounting be a bookkeeper too.
GROUPS = {
    READONLY: ({"name": "Read-only", "sequence": 10}, ()),
    USER: (
        {
            "name": "Bookkeeper",
            "sequence": 30,
            "comment": "Everything of the daily books: journal entries, bank "
            "reconciliation, reports, assets, follow-up and payment orders.",
        },
        (
            CREDIT + "group_account_credit_control_user",
            "account_payment_batch_oca.group_account_payment",
        ),
    ),
    MANAGER: ({}, (USER, CREDIT + "group_account_credit_control_manager")),
}


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _pan_arrange(self):
        def ref(xmlid):
            return self.env.ref(xmlid, raise_if_not_found=False)

        privilege = ref(PRIVILEGE)
        for xmlid, (vals, implied) in GROUPS.items():
            if not (group := ref(xmlid)):
                continue
            links = [Command.link(other.id) for name in implied if (other := ref(name))]
            if vals and privilege:
                vals = {**vals, "privilege_id": privilege.id}
            group.write({**vals, "implied_ids": links})
        for xmlid, name, parent, sequence, group in MENUS:
            if not (menu := ref(xmlid)):
                continue
            vals = {"name": name, "sequence": sequence}
            vals = {key: value for key, value in vals.items() if value is not None}
            if parent and (above := ref(parent)):
                vals["parent_id"] = above.id
            if group and (allowed := ref(group)):
                vals["group_ids"] = [Command.link(allowed.id)]
            menu.write(vals)
        for xmlid, vals in ACTIONS.items():
            if action := ref(xmlid):
                action.write(vals)

    @api.model
    def _pan_menus_back(self):
        """Uninstall: a menu under one of ours would become an app of its own."""
        for xmlid, parent in OCA_PARENTS.items():
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            above = self.env.ref(parent, raise_if_not_found=False)
            if menu and above:
                menu.parent_id = above
