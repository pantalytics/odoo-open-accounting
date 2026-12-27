# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    pan_budget_cost = fields.Float(
        string="Cost in a Budget",
        compute="_compute_pan_budget_cost",
        store=True,
        digits=0,
        help="The whole line in the currency of the company, with the tax that is not "
        "recovered: what a bill of this line books as costs.",
    )
    pan_budget_account_id = fields.Many2one(
        "account.account",
        string="Expense Account",
        compute="_compute_pan_budget_account_id",
        store=True,
        compute_sudo=True,
    )
    pan_over_budget = fields.Boolean(
        string="Over Budget", compute="_compute_pan_over_budget", compute_sudo=True
    )

    @api.depends(
        "price_subtotal",
        "price_total",
        "tax_ids",
        "product_qty",
        "order_id.currency_rate",
        "order_id.company_id",
        "display_type",
    )
    def _compute_pan_budget_cost(self):
        Tax = self.env["account.tax"]
        for line in self:
            company = line.order_id.company_id or self.env.company
            if line.display_type or not line.product_qty or line.is_downpayment:
                line.pan_budget_cost = 0.0
                continue
            base = line._prepare_base_line_for_taxes_computation()
            Tax._add_tax_details_in_base_lines([base], company)
            Tax._round_base_lines_tax_details([base], company)
            Tax._add_accounting_data_in_base_lines_tax_details([base], company)
            details = base["tax_details"]
            cost = details["total_excluded"] + details.get("delta_total_excluded", 0.0)
            for tax_data in details["taxes_data"]:
                for part in tax_data["tax_reps_data"]:
                    # The same as Community does on the bill.
                    if (
                        tax_data["tax"].analytic
                        or not part["tax_rep"].use_in_tax_closing
                    ):
                        cost += part["tax_amount"]
            line.pan_budget_cost = company.currency_id.round(cost)

    @api.depends(
        "product_id",
        "order_id.company_id",
        "order_id.fiscal_position_id",
        "display_type",
    )
    def _compute_pan_budget_account_id(self):
        for line in self:
            company = line.order_id.company_id or self.env.company
            line = line.with_company(company)
            account = self.env["account.account"]
            if not line.display_type:
                accounts = line.product_id.product_tmpl_id.get_product_accounts(
                    fiscal_pos=line.order_id.fiscal_position_id
                )
                # Goods that go on stock on the balance sheet: with stock_account only.
                if (
                    "valuation" in line.product_id._fields
                    and line.product_id.is_storable
                    and line.product_id.valuation == "real_time"
                ):
                    account = accounts.get("stock_valuation") or account
                account = account or accounts["expense"]
            line.pan_budget_account_id = account

    @api.depends(
        "analytic_distribution",
        "pan_budget_cost",
        "pan_budget_account_id",
        "product_qty",
        "order_id.state",
        "order_id.date_order",
        "order_id.date_approve",
        "order_id.company_id",
    )
    def _compute_pan_over_budget(self):
        """Would the costs of all orders, this one in it as it is on the screen, be more than
        the budget? A quotation counts as if it is confirmed."""
        self.pan_over_budget = False
        for order, lines in self.grouped("order_id").items():
            for budget_line, order_lines in order._pan_budget_lines().items():
                if budget_line._pan_over_budget(
                    budget_line._pan_committed_without(order)
                    + order._pan_budget_amount(budget_line, order_lines)
                ):
                    (order_lines & lines).pan_over_budget = True

    def _pan_unbilled(self):
        """The part that is not on a posted bill, between 0 and 1."""
        self.ensure_one()
        billed = 0.0
        for item in self._origin.invoice_lines:
            move = item.move_id
            if move.state != "posted" and move.payment_state != "invoicing_legacy":
                continue
            if move.move_type == "in_refund" and self._pan_only_price(item):
                continue
            quantity = item.product_uom_id._compute_quantity(
                item.quantity, self.product_uom_id, round=False
            )
            billed += -quantity if move.move_type == "in_refund" else quantity
        if not self.product_qty:
            return 0.0
        return max(1 - billed / self.product_qty, 0.0)

    def _pan_only_price(self, item):
        """A credit note at another price than its bill and the order makes the bill cheaper:
        nothing went back. The report does the same in SQL."""
        move, order = item.move_id, self._origin.order_id
        known = [
            line
            for line in move.reversed_entry_id.invoice_line_ids
            if line.purchase_line_id == self._origin and line.quantity
        ]
        if not known:
            return False
        prices = [
            (line.price_subtotal / line.quantity, line.product_uom_id) for line in known
        ]
        if move.currency_id == order.currency_id and self._origin.product_qty:
            prices.append(
                (
                    self._origin.price_subtotal / self._origin.product_qty,
                    self._origin.product_uom_id,
                )
            )
        return all(
            abs(
                item.price_subtotal
                - price
                * item.product_uom_id._compute_quantity(
                    item.quantity, unit, round=False
                )
            )
            > 1.1 * move.currency_id.rounding
            for price, unit in prices
        )

    def _pan_budget_share(self, budget_line):
        """The part of this order line that is for a budget line, or None."""
        self.ensure_one()
        if self.display_type or self.is_downpayment:
            return None
        account = self.pan_budget_account_id
        if budget_line.general_budget_id:
            if account not in budget_line.general_budget_id.account_ids:
                return None
        elif account and account.internal_group != "expense":
            return None
        wanted = set(budget_line._get_analytic_accounts().ids)
        if not wanted:
            return 1.0
        shares = [
            percent
            for key, percent in (self.analytic_distribution or {}).items()
            if wanted <= {int(part) for part in key.split(",")}
        ]
        return sum(shares) / 100 if shares else None
