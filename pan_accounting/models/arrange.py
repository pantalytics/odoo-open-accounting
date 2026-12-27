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
TAXES = "account.account_reports_taxes_and_fiscal_menu"
COMMUNITY_MANAGEMENT = "account.account_reports_management_menu"
TECHNICAL = "base.group_no_one"
MANAGEMENT = "pan_accounting.menu_management"
LEDGERS = "pan_accounting.menu_ledgers"

# (menu, name, parent, sequence, group); None: leave it as it is
MENUS = (
    ("account.menu_finance", "Accounting", None, None, None),
    # the tax returns come right after the balance sheet
    (TAXES, None, None, 2, None),
    (LEDGERS, None, None, 3, None),
    (PARTNERS, None, None, 4, None),
    (
        "account_statement_import_file.account_statement_import_menu",
        "Import Bank Statement",
        ENTRIES,
        11,
        None,
    ),
    ("account_reconcile_oca.account_account_reconcile_menu", None, ENTRIES, 12, None),
    ("account_asset_management.account_asset_menu", None, MANAGEMENT, 10, None),
    # Configuration is for the administrator, and a first asset needs a profile
    (
        "account_asset_management.account_asset_profile_menu",
        None,
        MANAGEMENT,
        11,
        USER,
    ),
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
        TAXES,
        40,
        READONLY,
    ),
    (
        "account_asset_management.wiz_account_asset_report_menu",
        "Asset Report",
        COMMUNITY_MANAGEMENT,
        45,
        READONLY,
    ),
    (
        "account_asset_management.menu_action_account_asset_report",
        "Asset Analysis",
        COMMUNITY_MANAGEMENT,
        46,
        READONLY,
    ),
    ("mis_builder.mis_report_finance_menu", "Custom Reports", None, None, None),
    ("mis_builder.mis_report_conf_menu", "Custom Reports", None, None, None),
    # nobody sets these up by hand
    (
        "account_payment_method_base.account_payment_method_menu",
        None,
        None,
        None,
        TECHNICAL,
    ),
    (
        "account_payment_sepa_base.account_pain_regulatory_reporting_menu",
        None,
        None,
        None,
        TECHNICAL,
    ),
)

# A name that is not one of these is of the user
OCA_NAMES = {
    "account.menu_finance": "Invoicing",
    "account_statement_import_file.account_statement_import_menu": "Import Statement",
    "account_asset_management.account_asset_compute_menu": "Compute Assets",
    "account_asset_management.wiz_account_asset_report_menu": "Financial Assets report",
    "account_asset_management.menu_action_account_asset_report": "Assets analysis",
    CREDIT + "base_credit_control_menu": "Credit Control",
    CREDIT + "credit_control_run_menu": "Runs",
    CREDIT + "credit_control_line_action_menu": "Lines",
    CREDIT + "credit_control_communication_action_menu": "Communications",
    CREDIT + "credit_control_manual_action_menu": "Do Manual Follow-Ups",
    CREDIT + "base_credit_control_configuration_menu": "Credit Control",
    CREDIT + "credit_policy_configuration_action_menu": "Credit Control Policies",
    CREDIT + "credit_control_analysis_menu": "Credit Control Analysis",
    "mis_builder.mis_report_finance_menu": "MIS Reporting",
    "mis_builder.mis_report_conf_menu": "MIS Reporting",
    CREDIT + "credit_control_run": "Credit Control Run",
    CREDIT + "credit_control_line_action": "Credit Control Lines",
    CREDIT + "credit_control_communication_action": "Credit Control Communications",
    CREDIT + "credit_policy_configuration_action": "Credit Control Policies",
    "account_asset_management.account_asset_compute_action": "Compute Assets",
}
SEQUENCES = {TAXES: 4, PARTNERS: 3}

# Where the OCA has the menus that hang under one of ours, or under another of Community's.
ENTRIES_OCA = "account.menu_finance_entries"
REPORTS_OCA = "account.menu_finance_reports"
ASSETS_OCA = "account_asset_management.menu_finance_assets"
ASSET_REPORTS_OCA = "account_asset_management.account_asset_report_menu"
OCA_PARENTS = {
    "account_statement_import_file.account_statement_import_menu": ENTRIES_OCA,
    "account_reconcile_oca.account_account_reconcile_menu": ENTRIES_OCA,
    "account_asset_management.account_asset_menu": ASSETS_OCA,
    "account_asset_management.account_asset_profile_menu": (
        "account_asset_management.menu_finance_config_assets"
    ),
    "account_asset_management.account_asset_compute_menu": ASSETS_OCA,
    "account_asset_management.wiz_account_asset_report_menu": ASSET_REPORTS_OCA,
    "account_asset_management.menu_action_account_asset_report": ASSET_REPORTS_OCA,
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

PLACES = {row[0]: row[2] for row in MENUS if row[2]}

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
            if name:
                self._pan_rename(xmlid, menu, name)
            above = parent and ref(parent)
            theirs = parent and ref(OCA_PARENTS[xmlid])
            if above and menu.parent_id not in (above, theirs):
                continue  # somebody has it elsewhere
            vals = {"parent_id": above.id} if above else {}
            if sequence is not None:
                vals["sequence"] = sequence
            if group and (allowed := ref(group)):
                vals["group_ids"] = [Command.link(allowed.id)]
            menu.write(vals)
        for xmlid, vals in ACTIONS.items():
            if action := ref(xmlid):
                if name := vals.get("name"):
                    self._pan_rename(xmlid, action, name)
                else:
                    action.write(vals)

    @api.model
    def _pan_rename(self, xmlid, record, name):
        """In English. oca_words.py has the other languages, for later ones too."""
        record = record.with_context(lang="en_US")
        if record.name == OCA_NAMES[xmlid]:
            record.name = name

    @api.model
    def _pan_menus_back(self):
        """Uninstall: a menu under one of ours would become an app of its own, and our name
        for a menu says nothing without our screens."""

        def ref(xmlid):
            return self.env.ref(xmlid, raise_if_not_found=False)

        for xmlid, parent in OCA_PARENTS.items():
            menu, above, ours = ref(xmlid), ref(parent), ref(PLACES[xmlid])
            if menu and above and menu.parent_id == ours:
                menu.parent_id = above
        for xmlid, sequence in SEQUENCES.items():
            if menu := ref(xmlid):
                menu.sequence = sequence
        for xmlid, _name, _parent, _sequence, group in MENUS:
            if group == TECHNICAL and (menu := ref(xmlid)):
                menu.group_ids = [Command.unlink(ref(TECHNICAL).id)]
        self._pan_names_back()

    @api.model
    def _pan_names_back(self):
        names = {row[0]: row[1] for row in MENUS if row[1]}
        names.update(
            {xmlid: vals["name"] for xmlid, vals in ACTIONS.items() if "name" in vals}
        )
        for xmlid, ours in names.items():
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if not record or ours == OCA_NAMES[xmlid]:
                continue
            record = record.with_context(lang="en_US")
            if record.name != ours:
                continue
            languages = [
                value["lang"]
                for value in record.get_field_translations("name")[0]
                if value["lang"] != "en_US"
            ]
            record.name = OCA_NAMES[xmlid]
            record.update_field_translations("name", dict.fromkeys(languages, False))
        modules = {xmlid.split(".")[0] for xmlid in names}
        self.env["ir.module.module"].search(
            [("name", "in", list(modules)), ("state", "=", "installed")]
        )._update_translations()
