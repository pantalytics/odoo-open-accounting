# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""XML Auditfile Financieel 4.0, the only version the Belastingdienst takes from
1 January 2027 on.

Source: "XML Auditfile Financieel (XAF) v4.0.3", Belastingdienst, 10 April 2025,
https://odb.belastingdienst.nl/documentatie/xml-auditfile-financieel-xaf-4-0-3/
The numbers in brackets are the consistency rules of its functional specification
(XMLAuditfileFinancieel_4.0_FunHie). A field that is optional there is filled when
Odoo has it, as paragraph 1.5 of its Toelichting asks."""

from collections import defaultdict
from decimal import Decimal
from xml.sax.saxutils import escape

from odoo import models

from .xaf_auditfile_export import NO_AMOUNT

NAMESPACE = (
    "http://www.odb.belastingdienst.nl/Belastingdienst/BCPP/1.1/structures/"
    "XmlauditfileXAF_4.0"
)
JOURNAL_TYPES = {
    "bank": "B",
    "credit": "B",
    "cash": "C",
    "sale": "S",
    "purchase": "P",
    "general": "M",
}
CENT = Decimal("0.01")


def tag(name, value, length=None):
    """One element. No value: an empty one, for what the schema requires."""
    text = "" if value is None or value is False else str(value)
    return f"<{name}>{escape(text[:length] if length else text)}</{name}>\n"


def some(name, value, length=None):
    """One element, or nothing when there is no value."""
    return tag(name, value, length) if value else ""


def cents(amount):
    return Decimal(str(amount or 0.0)).quantize(CENT)


def side(amount):
    return "C" if amount < 0 else "D"


class XafAuditfileExport(models.Model):
    _inherit = "xaf.auditfile.export"

    def _xaf4_iterator(self):
        """The file in pieces, so that a big one never is in memory as a whole"""
        self.ensure_one()
        yield f'\n<auditfile xmlns="{NAMESPACE}">\n'
        yield from self._xaf4_header()
        yield "<company>\n"
        yield from self._xaf4_company()
        yield from self._xaf4_partners()
        yield from self._xaf4_accounts()
        yield from self._xaf4_taxes()
        yield from self._xaf4_periods()
        yield from self._xaf4_opening_balance()
        yield from self._xaf4_transactions()
        yield "</company>\n</auditfile>\n"

    def _xaf4_header(self):
        yield "<header>\n"
        yield tag("fiscalYear", self.fiscalyear_name)
        yield tag("startDate", self.date_start)
        yield tag("endDate", self.date_end)
        yield tag("curCode", self.company_id.currency_id.name)
        yield tag("dateCreated", self.date_generated.date())
        yield tag("softwareDesc", "Odoo")
        yield tag("softwareVersion", self.get_odoo_version(), 20)
        yield "</header>\n"

    def _xaf4_address(self, partner):
        """Street and number are one field in Odoo: then the number stays empty"""
        yield "<streetAddress>\n"
        street = ", ".join(filter(None, (partner.street, partner.street2)))
        yield some("streetname", street, 100)
        yield "<number/>\n<numberExtension/>\n"
        yield some("city", partner.city, 50)
        yield some("postalCode", partner.zip, 10)
        yield some("country", self.get_country_code(partner.country_id))
        yield "</streetAddress>\n"

    def _xaf4_company(self):
        company = self.company_id
        yield some("Commercenr", company.company_registry, 100)
        yield tag("companyName", company.name, 255)
        yield tag("taxRegistrationCountry", self.get_country_code(company.country_id))
        yield tag("taxRegIdent", company.vat, 30)
        yield from self._xaf4_address(company.partner_id)

    def _xaf4_partners(self):
        opening, closing = self._get_partner_balances()
        yield "<customersSuppliers>\n"
        for partner in self.get_partners():
            customer = partner.customer_rank > 0
            supplier = partner.supplier_rank > 0
            yield "<customerSupplier>\n"
            yield tag("custSupID", partner.id)
            yield some("custSupName", partner.name, 50)
            yield some("eMail", partner.email)
            yield some("commerceNr", partner.company_registry, 100)
            yield some(
                "taxRegistrationCountry", self.get_country_code(partner.country_id)
            )
            yield some("taxRegIdent", partner.vat, 30)
            yield some(
                "custSupTp",
                "B" if customer and supplier else "C" if customer else supplier and "S",
            )
            for name, balances in (("opBal", opening), ("clBal", closing)):
                balance = balances.get(partner.id, Decimal(0))
                yield tag(f"{name}Desc", abs(balance).quantize(CENT))
                yield tag(f"{name}Tp", side(balance))
            yield from self._xaf4_address(partner)
            yield "</customerSupplier>\n"
        yield "</customersSuppliers>\n"

    def _get_partner_balances(self):
        """What each contact owes (+) or gets (-) at the start and at the end"""
        self.env.cr.execute(
            """
            SELECT l.partner_id,
                   SUM(l.balance) FILTER (WHERE l.date < %(date_start)s),
                   SUM(l.balance)
              FROM account_move_line l
              JOIN account_account a ON a.id = l.account_id
             WHERE l.company_id = %(company_id)s
               AND l.parent_state = 'posted'
               AND l.date <= %(date_end)s
               AND l.partner_id IS NOT NULL
               AND a.account_type IN ('asset_receivable', 'liability_payable')
          GROUP BY l.partner_id
            """,
            {
                "date_start": self.date_start,
                "date_end": self.date_end,
                "company_id": self.company_id.id,
            },
        )
        rows = self.env.cr.fetchall()
        return (
            {partner: cents(start) for partner, start, _end in rows},
            {partner: cents(end) for partner, _start, end in rows},
        )

    def _xaf4_accounts(self):
        accounts = self.get_accounts()
        if not accounts:
            return
        yield "<generalLedger>\n"
        for account in accounts:
            result = account.internal_group in ("income", "expense")
            yield "<ledgerAccount>\n"
            yield tag("accID", self.get_account_code(account), 35)
            yield tag("accDesc", account.name, 255)
            yield tag("accTp", "P" if result else "B")
            yield "</ledgerAccount>\n"
        yield "</generalLedger>\n"

    def _xaf4_taxes(self):
        yield "<vatCodes>\n"
        for tax in self.get_taxes():
            pay, claim = self._get_vat_accounts(tax)
            yield "<vatCode>\n"
            yield tag("vatID", tax.id)
            yield tag("vatDesc", tax.name, 100)
            yield some("vatToPayAccID", pay and self.get_account_code(pay), 35)
            yield some("vatToClaimAccID", claim and self.get_account_code(claim), 35)
            yield "</vatCode>\n"
        yield "</vatCodes>\n"

    def _get_vat_accounts(self, tax):
        """The accounts of the VAT to pay and to claim. A reverse charge has both."""
        lines = tax.invoice_repartition_line_ids.filtered(
            lambda line: line.repartition_type == "tax" and line.account_id
        )
        sale = tax.type_tax_use == "sale"
        pay = lines.filtered(lambda line: (line.factor_percent > 0) == sale)
        return pay[:1].account_id, (lines - pay)[:1].account_id

    def _xaf4_periods(self):
        yield "<periods>\n"
        for number, period in enumerate(self.get_periods(), self._xaf4_first_period()):
            yield "<period>\n"
            yield tag("periodNumber", number)
            yield tag("startDatePeriod", period.date_start)
            yield tag("endDatePeriod", period.date_end)
            yield "</period>\n"
        yield "</periods>\n"

    def _xaf4_first_period(self):
        """Months count from the start of the fiscal year: a file of the second quarter
        starts with period 4"""
        year = self._get_fiscal_year(self.date_start)["date_from"]
        return self._months(year, self.date_start) + 1

    @staticmethod
    def _months(start, day):
        return (day.year - start.year) * 12 + day.month - start.month

    def _xaf4_opening_balance(self):
        lines = list(self.get_ob_lines())
        totals = self.get_ob_totals()
        yield "<openingBalance>\n"
        yield tag("linesCount", len(lines))
        yield tag("totalDebit", cents(totals["debit"]))
        yield tag("totalCredit", cents(totals["credit"]))
        for number, line in enumerate(lines, 1):
            balance = cents(line["balance"])
            yield "<obLine>\n"
            yield tag("nr", number)
            yield tag("accID", line["account_code"], 35)
            yield tag("amnt", abs(balance))
            yield tag("amntTp", side(balance))
            yield "</obLine>\n"
        yield "</openingBalance>\n"

    def _xaf4_transactions(self):
        first = self._xaf4_first_period()
        yield "<transactions>\n"
        yield tag("linesCount", self.get_move_line_count())
        yield tag("totalDebit", cents(self.get_move_line_total_debit()))
        yield tag("totalCredit", cents(self.get_move_line_total_credit()))
        for journal in self.get_journals():
            yield "<journal>\n"
            yield tag("jrnID", journal.code, 35)
            yield tag("desc", journal.name)
            yield tag("jrnTp", JOURNAL_TYPES.get(journal.type, "Z"))
            offset = (
                journal.type in ("bank", "cash", "credit")
                and journal.default_account_id
            )
            yield some("offsetAccID", offset and self.get_account_code(offset), 35)
            for move in self.get_moves(journal):
                yield from self._xaf4_move(move, first)
            yield "</journal>\n"
        yield "</transactions>\n"

    def _xaf4_move(self, move, first):
        name = move.name or ""
        yield "<transaction>\n"
        # Odoo keeps the number unique in the journal
        yield tag("nr", name if 0 < len(name) <= 35 else move.id)
        yield some("desc", move.ref or name)
        yield tag("periodNumber", first + self._months(self.date_start, move.date))
        yield tag("trDt", move.date)
        yield some("User", move.sudo().create_uid.name, 999)
        lines = move.line_ids.filtered(lambda line: line.display_type not in NO_AMOUNT)
        vat = self._get_line_vat(lines)
        for number, line in enumerate(lines, 1):
            yield from self._xaf4_line(move, line, number, vat[line.id])
        yield "</transaction>\n"

    def _xaf4_line(self, move, line, number, vat):
        invoice = move.is_invoice(include_receipts=True)
        balance = cents(line.balance)
        yield "<trLine>\n"
        yield tag("nr", number)
        yield tag("accID", self.get_account_code(line.account_id), 35)
        doc_ref = move.name if invoice else line.ref or move.name
        yield tag("docRef", doc_ref, 35 if self.unit4 else 255)
        yield tag("effDate", invoice and move.invoice_date or line.date)
        if invoice:
            yield some("settDate", move.delivery_date)
        yield some("desc", line.name)
        yield tag("amnt", abs(balance))
        yield tag("amntTp", side(balance))
        yield some("custSupID", line.partner_id.id)
        if invoice:
            # On a bill the number of the vendor is the invoice number
            theirs = move.is_purchase_document(include_receipts=True) and move.ref
            yield some("invRef", theirs or move.name, 255)
        yield some("cost", self._get_cost_centers(line), 999)
        product = line.product_id
        yield some("product", product.default_code or product.name, 999)
        statement_line = move.statement_line_id
        if statement_line and line.account_id == move.journal_id.default_account_id:
            own = move.journal_id.bank_account_id.sanitized_acc_number
            other = (
                statement_line.partner_bank_id.sanitized_acc_number
                or statement_line.account_number
            )
            yield some("bankAccNr", own, 35)
            yield some("offsetBankAccNr", other, 35)
        for tax, amount in vat[:99]:
            percentage = tax.amount if tax.amount_type == "percent" else 0
            yield "<vat>\n"
            yield tag("vatID", tax.id)
            yield tag("vatPerc", f"{abs(percentage):.3f}")
            yield tag("vatAmnt", cents(abs(amount)))
            yield tag("vatAmntTp", side(amount or balance))
            yield "</vat>\n"
        currency = line.currency_id
        if currency != line.company_currency_id and line.amount_currency:
            yield "<currency>\n"
            yield tag("curCode", currency.name)
            yield tag("curAmnt", abs(cents(line.amount_currency)))
            yield "</currency>\n"
        yield "</trLine>\n"

    def _get_cost_centers(self, line):
        """The analytic accounts of a line, with their part when it is not the whole"""
        distribution = line.analytic_distribution or {}
        Account = self.env["account.analytic.account"]
        texts = []
        for ids, part in distribution.items():
            accounts = Account.browse(int(i) for i in ids.split(",")).exists().sudo()
            name = ", ".join(a.code or a.name for a in accounts)
            texts.append(name if part == 100 else f"{name} {part:g}%")
        return "; ".join(texts)

    def _get_line_vat(self, lines):
        """{id of a journal item: [(tax, VAT)]}

        The VAT that was booked, on the items it was calculated over, also when it is 0%
        or reversed to the customer. Of a reverse charge purchase the VAT to claim. VAT
        booked without a base stays on its own item."""
        bases, booked = defaultdict(list), defaultdict(list)
        for line in lines:
            for tax in line.tax_ids.flatten_taxes_hierarchy():
                bases[tax].append(line)
            repartition = line.tax_repartition_line_id
            if line.tax_line_id and repartition.factor_percent > 0:
                booked[line.tax_line_id].append(line)
        result = defaultdict(list)
        for tax, tax_lines in booked.items():
            if tax not in bases:
                for line in tax_lines:
                    result[line.id].append((tax, cents(line.balance)))
        for tax, base_lines in bases.items():
            rest = sum((cents(ln.balance) for ln in booked[tax]), Decimal(0))
            base = sum((cents(ln.balance) for ln in base_lines), Decimal(0))
            for line in base_lines:
                # Each its part of what is left, so nothing is lost in rounding
                balance = cents(line.balance)
                part = (rest * balance / base).quantize(CENT) if base else Decimal(0)
                if line == base_lines[-1]:
                    part = rest
                result[line.id].append((tax, part))
                rest, base = rest - part, base - balance
        return result
