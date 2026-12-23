# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_set_follow_up(self):
        """Make payment follow-up work without setup. OCA ships its levels without the
        receivable accounts they are for, and a run then finds nothing."""
        # The levels are shared: they hold accounts of companies the user may not see.
        self = self.sudo()
        default = self.env.ref(
            "account_credit_control.credit_control_3_time", raise_if_not_found=False
        )
        Account = self.env["account.account"]
        for company in self:
            policy = company.credit_policy_id or default
            if not policy or policy.do_nothing:
                continue
            mine = Account._check_company_domain(company)
            if not policy.account_ids.filtered_domain(mine):
                accounts = Account.with_company(company).search(
                    [
                        *mine,
                        ("account_type", "=", "asset_receivable"),
                        ("non_trade", "=", False),
                    ]
                )
                if not accounts:
                    continue
                policy.account_ids = [Command.link(account.id) for account in accounts]
            company.credit_policy_id = policy
