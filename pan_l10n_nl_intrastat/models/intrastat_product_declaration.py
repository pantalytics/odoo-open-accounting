# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The file for IDEP+, the web application of the CBS (Statistics Netherlands).

Built only from what the CBS publishes, read on 27 December 2026:
[IDEP]   "Gegevens inlezen in IDEP+": the page with the Excel templates
         https://www.cbs.nl/nl-nl/deelnemers-enquetes/bedrijven/overzicht-bedrijven/internationale-handel-in-goederen/gegevens-inlezen-in-idep-
[ICL]    the template for dispatches, https://www.cbs.nl/-/media/cbsvooruwbedrijf/internationale-handel-in-goederen/intrahandel-icl-voorbeeldsjabloon.xlsx
[ICV]    the template for arrivals, .../intrahandel-icv-voorbeeldsjabloon.xlsx
[manual] "Handleiding statistiekopgave Internationale Handel in Goederen 2027",
         .../handleiding_statistiekopgave_ihg_2027_nl_idep.pdf
[lands]  the country codes, .../landcode.pdf
"""

import io

import xlsxwriter

from odoo import fields, models

from odoo.addons.pan_accounting_intrastat.models.intrastat_product_line import whole

# [ICV] sheet "Velden", row 1, to the letter (one has a space at the end). [ICL] is the
# same with the partner in front.
SHEET = "Velden"
ARRIVALS = (
    "Land van herkomst/ bestemming",
    "Land van oorsprong",
    "Transactie",
    "Vervoerswijze",
    "Leveringsvoorwaarden",
    "Goederencode",
    "Nettogewicht ",
    "Bijzondere maatstaf",
    "Factuurwaarde",
    "Factuurvaluta",
    "Factuurwaarde vreemde valuta",
    "Eigen administratienummer",
)
DISPATCHES = ("Partner ID", *ARRIVALS)
# [manual] 4.3: the partner is a private person, or its number is not known
NO_PARTNER = "QV999999999999"
# [lands] where the CBS has another code than Odoo or the OCA
COUNTRIES = {
    "EL": "GR",
    "RS": "XS",
    "GB": "XU",
    "GG": "XU",
    "JE": "XU",
    "AX": "FI",
    "GF": "FR",
    "GP": "FR",
    "MC": "FR",
    "MQ": "FR",
    "RE": "FR",
    "YT": "FR",
    "PR": "US",
    "SJ": "NO",
}
# [manual] 2.7: "Mutaties tot € 25.000,- hoeft u echter niet door te geven"
SMALL_CHANGE = 25000


class IntrastatProductDeclaration(models.Model):
    _inherit = "intrastat.product.declaration"

    pan_l10n_nl = fields.Boolean(compute="_compute_pan_l10n_nl")

    def _compute_pan_l10n_nl(self):
        for declaration in self:
            country = declaration.company_id.country_id
            declaration.pan_l10n_nl = country.code == "NL"

    def draft2confirmed(self):
        """The file is there to send before the declaration is marked as done"""
        result = super().draft2confirmed()
        for declaration in self.filtered("pan_l10n_nl"):
            declaration.generate_xml()
        return result

    def generate_xml(self):
        self.ensure_one()
        if self.pan_l10n_nl and self.xml_attachment_id:
            return None
        return super().generate_xml()

    def confirmed2done(self):
        result = super().confirmed2done()
        if len(self) == 1 and self.pan_l10n_nl:
            return True
        return result

    def _attach_xml_file(self, xml_bytes, declaration_name):
        attachment = super()._attach_xml_file(xml_bytes, declaration_name)
        if self.pan_l10n_nl:
            record = self.env["ir.attachment"].browse(attachment)
            record.name = f"{record.name.removesuffix('.xml')}.xlsx"
        return attachment

    def _generate_xml(self):
        """Nothing to send as a file for an empty month: [manual] 2.6, one opens the
        declaration in IDEP+ and sends it"""
        if not self.pan_l10n_nl:
            return super()._generate_xml()
        if not self.declaration_line_ids:
            return False
        return self._pan_l10n_nl_file()

    def _pan_l10n_nl_file(self):
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {"in_memory": True})
        sheet = workbook.add_worksheet(SHEET)
        head = DISPATCHES if self.declaration_type == "dispatches" else ARRIVALS
        sheet.write_row(0, 0, head)
        for number, line in enumerate(self.declaration_line_ids, start=1):
            values = self._pan_l10n_nl_values(line)
            for column, name in enumerate(head):
                value = values.get(name)
                if isinstance(value, int):
                    sheet.write_number(number, column, value)
                elif value:
                    # Codes are text: one that starts with a zero keeps it
                    sheet.write_string(number, column, value)
        sheet.set_column(0, len(head) - 1, 18)
        workbook.close()
        return output.getvalue()

    def _pan_l10n_nl_values(self, line):
        def country(code):
            return COUNTRIES.get(code, code) or ""

        unit = line.intrastat_unit_id
        return {
            "Partner ID": line.vat or NO_PARTNER,
            "Land van herkomst/ bestemming": country(line.src_dest_country_code),
            "Land van oorsprong": country(line.product_origin_country_code),
            "Transactie": line.transaction_id.code,
            "Vervoerswijze": line.transport_id.code,
            "Leveringsvoorwaarden": line.incoterm_id.code or "",
            "Goederencode": line.hs_code_id.local_code,
            # [manual] 4.15: whole numbers, less than a kilo is one; next to a
            # supplementary unit the weight may stay away
            "Nettogewicht ": whole(line.weight) or (None if unit else 0),
            "Bijzondere maatstaf": whole(line.suppl_unit_qty) if unit else None,
            # [manual] 4.16: in whole euros. The two columns for another currency stay
            # empty: the books have the value in euros.
            "Factuurwaarde": whole(line.amount_company_currency),
        }

    def _pan_correction_from(self):
        if self.pan_l10n_nl:
            return SMALL_CHANGE
        return super()._pan_correction_from()

    def _pan_problems(self):
        yield from super()._pan_problems()
        if self.pan_l10n_nl and self.currency_id.name != "EUR":
            message = self.env._(
                "The CBS wants euros, the company has another currency"
            )
            yield True, message, self, self.env["account.move"]

    def action_pan_l10n_nl_vat(self):
        """Next to the VAT return, of one month or of a quarter"""
        comparison = self.env["pan.l10n.nl.intrastat.vat"].create(
            {"declaration_ids": [fields.Command.set(self.ids)]}
        )
        comparison._pan_compare()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Intrastat and VAT Return"),
            "res_model": comparison._name,
            "res_id": comparison.id,
            "views": [(False, "form")],
        }
