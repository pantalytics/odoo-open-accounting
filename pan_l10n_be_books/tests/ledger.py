# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A second calculation of the return, without Odoo.

It knows the documents and the rules of the return, nothing of tax grids, taxes or
journal items. A test gives the same documents to Odoo and to this ledger."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
RATE_GRID = {21: "03", 12: "02", 6: "01", 0: "00"}
REVERSE = {  # what is bought: (grid of the base, grid of the VAT, grid of credit notes)
    "eu_goods": ("86", "55", "84"),
    "eu_services": ("88", "55", "84"),
    "co_contractor": ("87", "56", "85"),
    "import": ("87", "57", "85"),
}


def cent(amount):
    return amount.quantize(CENT, ROUND_HALF_UP)


class Ledger:
    def __init__(self):
        self.grids = defaultdict(Decimal)

    def _add(self, **amounts):
        for grid, amount in amounts.items():
            self.grids[grid.removeprefix("g")] += amount

    def sale(self, base, rate):
        base = Decimal(str(base))
        self.grids[RATE_GRID[rate]] += base
        self._add(g54=cent(base * rate / 100))

    def sale_credit(self, base, rate):
        base = Decimal(str(base))
        self._add(g49=base, g64=cent(base * rate / 100))

    def other_sale(self, grid, base):
        self.grids[grid] += Decimal(str(base))

    def purchase(self, grid, base, rate, deductible=100):
        base = Decimal(str(base))
        vat = cent(base * rate / 100)
        back = cent(vat * deductible / 100)
        self.grids[grid] += base + vat - back
        self._add(g59=back)

    def purchase_credit(self, grid, base, rate, deductible=100):
        base = Decimal(str(base))
        vat = cent(base * rate / 100)
        back = cent(vat * deductible / 100)
        self.grids[grid] -= base + vat - back
        self._add(g85=base + vat - back, g63=back)

    def reverse(self, kind, grid, base, rate, deductible=100):
        base = Decimal(str(base))
        base_grid, vat_grid, _credit = REVERSE[kind]
        vat = cent(base * rate / 100)
        back = cent(vat * deductible / 100)
        self.grids[grid] += base + vat - back
        self.grids[base_grid] += base
        self.grids[vat_grid] += vat
        self._add(g59=back)

    def reverse_credit(self, kind, grid, base):
        """The VAT was due and deductible: both are given back, so nothing is left"""
        base = Decimal(str(base))
        base_grid, _vat_grid, credit = REVERSE[kind]
        self.grids[grid] -= base
        self.grids[base_grid] -= base
        self.grids[credit] += base

    @property
    def balance(self):
        due = sum(self.grids[g] for g in ("54", "55", "56", "57", "61", "63"))
        return due - sum(self.grids[g] for g in ("59", "62", "64"))

    def amounts(self):
        result = {grid: float(amount) for grid, amount in self.grids.items() if amount}
        balance = self.balance
        if balance:
            result["71" if balance > 0 else "72"] = float(abs(balance))
        return result
