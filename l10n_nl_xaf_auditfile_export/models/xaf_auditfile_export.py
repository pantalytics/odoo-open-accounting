# Copyright 2015 Therp BV <https://therp.nl>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import calendar
import collections
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta
from tempfile import mkdtemp

import psutil
from dateutil.relativedelta import relativedelta
from lxml import etree

from odoo import _, api, exceptions, fields, models, release
from odoo.tools import SQL, file_path
from odoo.tools.constants import PREFETCH_MAX


def chunks(items, n=None):
    """Yield successive n-sized chunks from items."""
    if n is None:
        n = PREFETCH_MAX
    for i in range(0, len(items), n):
        yield items[i : i + n]


def memory_info():
    """Modified from odoo/server/service.py"""
    process = psutil.Process(os.getpid())
    pmem = (getattr(process, "memory_info", None) or process.get_memory_info)()
    return pmem.vms


# http://stackoverflow.com/questions/1707890
# /fast-way-to-filter-illegal-xml-unicode-chars-in-python
ILLEGAL_RANGES = [
    (0x00, 0x08),
    (0x0B, 0x1F),
    (0x7F, 0x84),
    (0x86, 0x9F),
    (0xD800, 0xDFFF),
    (0xFDD0, 0xFDDF),
    (0xFFFE, 0xFFFF),
    (0x1FFFE, 0x1FFFF),
    (0x2FFFE, 0x2FFFF),
    (0x3FFFE, 0x3FFFF),
    (0x4FFFE, 0x4FFFF),
    (0x5FFFE, 0x5FFFF),
    (0x6FFFE, 0x6FFFF),
    (0x7FFFE, 0x7FFFF),
    (0x8FFFE, 0x8FFFF),
    (0x9FFFE, 0x9FFFF),
    (0xAFFFE, 0xAFFFF),
    (0xBFFFE, 0xBFFFF),
    (0xCFFFE, 0xCFFFF),
    (0xDFFFE, 0xDFFFF),
    (0xEFFFE, 0xEFFFF),
    (0xFFFFE, 0xFFFFF),
    (0x10FFFE, 0x10FFFF),
]
UNICODE_SANITIZE_TRANSLATION = {}
for low, high in ILLEGAL_RANGES:
    if low > sys.maxunicode:  # pragma: no cover
        continue
    for c in range(low, high + 1):
        UNICODE_SANITIZE_TRANSLATION[c] = ord(" ")


# Journal items that are only text on an invoice
NO_AMOUNT = ("line_section", "line_subsection", "line_note")

SCHEMAS = {
    "4.0": "l10n_nl_xaf_auditfile_export/data/XmlAuditfileFinancieel4.0.xsd",
    "3.2": "l10n_nl_xaf_auditfile_export/data/XmlAuditfileFinancieel3.2.xsd",
}


class XafAuditfileExport(models.Model):
    _name = "xaf.auditfile.export"
    _description = "XAF auditfile export"
    _inherit = ["mail.thread"]
    _order = "date_start desc"

    @api.depends("name", "auditfile")
    def _compute_auditfile_name(self):
        for item in self:
            item.auditfile_name = f"{item.name}.xaf"
            if item.auditfile:
                attachment = item._get_auditfile_attachment(create=False)
                if (attachment.mimetype or "").endswith("zip"):
                    item.auditfile_name += ".zip"

    @api.depends("date_start", "date_end", "company_id")
    def _compute_fiscalyear_name(self):
        """2026, or 2026-2027 for a fiscal year in two calendar years"""
        for auditfile in self:
            start, end = auditfile.date_start, auditfile.date_end
            if start and end:
                year = auditfile._get_fiscal_year(start)
                if year["date_from"] <= start and end <= year["date_to"]:
                    start, end = year["date_from"], year["date_to"]
                years = dict.fromkeys((start.year, end.year))
                auditfile.fiscalyear_name = "-".join(str(y) for y in years)
            else:
                auditfile.fiscalyear_name = False

    def _get_fiscal_year(self, day):
        return (self.company_id or self.env.company).compute_fiscalyear_dates(day)

    name = fields.Char(required=True)
    version = fields.Selection(
        [("4.0", "XAF 4.0"), ("3.2", "XAF 3.2")],
        required=True,
        default="4.0",
        help="From 1 January 2027 the Belastingdienst only accepts XAF 4.0.",
    )
    date_start = fields.Date("Start date", required=True)
    date_end = fields.Date("End date", required=True)
    fiscalyear_name = fields.Char(compute="_compute_fiscalyear_name")
    auditfile = fields.Binary(readonly=True, copy=False)
    auditfile_name = fields.Char(
        "Auditfile filename", compute="_compute_auditfile_name"
    )
    company_id = fields.Many2one("res.company", required=True)
    company_vat = fields.Char(related="company_id.vat", string="Company Tax ID")

    unit4 = fields.Boolean(
        help="The Unit4 system expects a value for "
        '`<xsd:element name="docRef" ..>` of maximum 35 characters, '
        "infringing the official standard. In case the value exceeds 35 "
        "characters, an error is raised by Unit4 while importing the "
        "audit file. By setting this flag to true, the `docRef` value "
        "is simply truncated to 35 characters so that the auditfile can "
        "be successfully imported into Unit4.\n"
        "If you want to export an auditfile with the official standard "
        "(missing the Unit4 compatibility) just set this flag to False."
    )
    auditfile_success = fields.Boolean(copy=False, readonly=True)
    date_generated = fields.Datetime("Date generated", readonly=True, copy=False)

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        company = self.env.company
        fy_dates = company.compute_fiscalyear_dates(datetime.now())
        defaults.setdefault("date_start", fy_dates["date_from"])
        defaults.setdefault("date_end", fy_dates["date_to"])
        if "company_id" in fields_list:
            defaults.setdefault("company_id", company.id)
        if "name" in fields_list:
            defaults.setdefault(
                "name",
                _("Auditfile %(company_name)s %(current_datetime)s")
                % {
                    "company_name": company.name,
                    "current_datetime": datetime.now().strftime("%Y"),
                },
            )
        return defaults

    @api.constrains("date_start", "date_end")
    def check_dates(self):
        for auditfile in self:
            if auditfile.date_start >= auditfile.date_end:
                raise exceptions.ValidationError(
                    _("Starting date must be anterior ending date!")
                )

    @staticmethod
    def _get_auditfile_template():
        """return the qweb template to be rendered"""
        return "l10n_nl_xaf_auditfile_export.auditfile_template"

    def _get_xml_iterator(self):
        if self.version == "4.0":
            return self._xaf4_iterator()
        return self._render_qweb_iterator(
            self._get_auditfile_template(), {"self": self}, minimal_qcontext=True
        )

    @api.model
    def _render_qweb_iterator(self, template, values=None, **options):
        """
        This is a near-copy of ir.qweb#_render up until joining the generated fragments
        to one big string, so the auditfile can be streamed to disk.
        19.0: ir.qweb renders through _render_iterall instead of _compile.
        """
        values = dict(values or {})
        irQweb = (
            self.env["ir.qweb"].with_context(**options)._prepare_environment(values)
        )
        irQweb = irQweb.with_context(
            __qweb_loaded_functions={},
            __qweb_loaded_codes={},
            __qweb_loaded_options={},
            _qweb_error_path_xml=[None, None, None],
        )
        root_values = values.copy()
        values["__qweb_root_values"] = root_values["__qweb_root_values"] = root_values
        return irQweb._render_iterall(template, None, values)

    def _get_auditfile_attachment(self, create=True):
        self.ensure_one()
        IrAttachment = self.env["ir.attachment"]
        return IrAttachment.search(
            [
                ("res_model", "=", self._name),
                ("res_id", "=", self.id),
                ("res_field", "=", "auditfile"),
            ]
        ) or (
            create
            and IrAttachment.create(
                {
                    "name": "auditfile",
                    "res_model": self._name,
                    "res_id": self.id,
                    "res_field": "auditfile",
                }
            )
            or IrAttachment
        )

    def button_generate(self):
        self = self.with_company(self.company_id)
        t0 = time.time()
        m0 = memory_info()
        self.date_generated = fields.Datetime.now()
        # The totals are read with SQL
        self.env.flush_all()
        xml_iterator = self._get_xml_iterator()
        # Any name makes a file, also one of 500 characters or with a colon in it
        filename = re.sub(r'[\\/:*?"<>|\s]+', " ", self.name).strip(" .")[:60]
        filename = (filename or "auditfile") + ".xaf"
        tmpdir = mkdtemp()
        auditfile = os.path.join(tmpdir, filename)
        archivedir = mkdtemp()
        archive = os.path.join(archivedir, filename)
        self.auditfile_success = False
        try:
            with open(auditfile, "w+", encoding="utf-8") as tmphandle:
                # prepend XML encoding declaration
                tmphandle.write('<?xml version="1.0" encoding="UTF-8"?>')
                # remove invalid characters from xml if not asked not to
                sanitize = not self.env.context.get("dont_sanitize_xml")
                for fragment in xml_iterator:
                    tmphandle.write(
                        fragment.translate(UNICODE_SANITIZE_TRANSLATION)
                        if sanitize
                        else fragment
                    )

            logging.getLogger(__name__).debug(
                "Created an auditfile in %ss, using %sk memory",
                int(time.time() - t0),
                (memory_info() - m0) / 1024,
            )

            # Store in compressed format on the auditfile record
            zip_path = shutil.make_archive(archive, "zip", tmpdir, verbose=True)
            attachment = self._get_auditfile_attachment()
            attachment.write(
                {
                    "raw": open(zip_path, "rb").read(),
                    "mimetype": "application/zip",
                }
            )
            self.invalidate_recordset(["auditfile"])
            logging.getLogger(__name__).debug(
                "Created an auditfile archive in %ss, using %sk memory",
                int(time.time() - t0),
                (memory_info() - m0) / 1024,
            )

            # Validate the generated XML
            schema_file = file_path(SCHEMAS[self.version])
            xmllint = shutil.which("xmllint")
            if xmllint:
                subprocess.run(
                    [
                        xmllint,
                        "--noout",
                        "--stream",
                        "--schema",
                        schema_file,
                        auditfile,
                    ],
                    capture_output=True,
                    check=True,
                )
                logging.getLogger(__name__).debug(
                    "schema validation done with %sk memory",
                    (memory_info() - m0) / 1024,
                )
            else:
                logging.getLogger(__name__).info(
                    "using built in xml schema validation. "
                    "if you run into out of memory issues, install xmllint"
                )
                xsd = etree.XMLSchema(etree.parse(open(schema_file)))
                for event, element in etree.iterparse(
                    open(auditfile, "rb"), schema=xsd
                ):
                    del event
                    del element
                logging.getLogger(__name__).debug(
                    "schema validation (iter) done with %sk memory",
                    (memory_info() - m0) / 1024,
                )

            self.auditfile_success = True

        except (
            etree.XMLSyntaxError,
            etree.DocumentInvalid,
            subprocess.CalledProcessError,
        ) as e:
            logging.getLogger(__name__).error(e)
            logging.getLogger(__name__).info(traceback.format_exc())
            self.message_post(body=self._get_error_text(e, auditfile))
            self.auditfile_success = False

        finally:
            shutil.rmtree(tmpdir)
            shutil.rmtree(archivedir)

    def _note_old_version(self):
        for item in self:
            item.message_post(
                body=_(
                    "This file is %s. From 1 January 2027 the Belastingdienst only "
                    "accepts XAF 4.0. Create a new auditfile for the same period."
                )
                % dict(self._fields["version"].selection)[item.version]
            )

    @staticmethod
    def _get_error_text(error, auditfile):
        """What the schema refuses, instead of the command that found it"""
        output = (getattr(error, "stderr", None) or b"").decode(errors="replace")
        lines = [line for line in output.splitlines() if "error" in line]
        lines = lines[:5] or [getattr(error, "msg", None) or str(error)]
        return _("The file does not follow the standard: %s") % "\n".join(
            re.sub(r"\{[^}]*\}", "", line.replace(auditfile, "")) for line in lines
        )

    @staticmethod
    def get_odoo_version():
        """return odoo version"""
        return release.version

    def get_partners(self):
        """return a generator over partners"""
        partner_ids = set(
            self.env["res.partner"]
            .with_context(active_test=False)
            .search(
                [
                    "|",
                    ("customer_rank", ">", 0),
                    ("supplier_rank", ">", 0),
                    "|",
                    ("company_id", "=", False),
                    ("company_id", "in", self._get_company_and_parents().ids),
                ]
            )
            .ids
        )
        # An employee or a bank with entries has no rank, but the entries refer to it
        partner_ids.update(self._get_used_ids("partner_id"))
        self.env["res.partner"].invalidate_model()
        for chunk in chunks(sorted(partner_ids)):
            yield from self.env["res.partner"].sudo().browse(chunk)
            self.env["res.partner"].invalidate_model()

    def _get_used_ids(self, column):
        """The contacts, accounts or taxes that the entries up to the end refer to"""
        self.env.cr.execute(
            SQL(
                "SELECT DISTINCT %(column)s FROM account_move_line "
                "WHERE company_id = %(company)s AND parent_state = 'posted' "
                "AND date <= %(end)s AND %(column)s IS NOT NULL",
                column=SQL.identifier(column),
                company=self.company_id.id,
                end=self.date_end,
            )
        )
        return [row[0] for row in self.env.cr.fetchall()]

    def get_accounts(self):
        """return recordset of accounts, archived ones too: they can have entries"""
        accounts = (
            self.env["account.account"]
            .with_context(active_test=False)
            .search([("company_ids", "in", self._get_company_and_parents().ids)])
        )
        used = [line["account_id"] for line in self.get_ob_lines()]
        used += self._get_used_ids("account_id")
        # One that left the company is not for the user to read, but it has entries
        return (accounts | accounts.browse(used)).sudo()

    @api.model
    def get_country_code(self, country):
        """Odoo has a country Northern Ireland (XI), for the VAT. ISO 3166 has not."""
        return "GB" if country.code == "XI" else country.code

    def _get_company_and_parents(self):
        """A branch books on the accounts, taxes and journals of its parents"""
        return self.company_id.sudo().parent_ids

    def get_account_code(self, account):
        """The code is kept in the root company"""
        root = self.company_id.sudo().root_id
        return account.sudo().with_company(root).code

    @api.model
    def get_period_number(self, date):
        year = date.strftime("%Y")[-1:]
        month = date.strftime("%m")
        return year + month

    def get_periods(self):
        """The calendar months of the file, the first and the last as far as they go"""
        self.ensure_one()
        Period = collections.namedtuple("Period", "number name date_start date_end")
        periods = []
        day = self.date_start
        while day <= self.date_end:
            month_end = day + relativedelta(day=31)
            periods.append(
                Period(
                    number=self.get_period_number(day),
                    name=f"{calendar.month_name[day.month]} {day.year}",
                    date_start=day,
                    date_end=min(month_end, self.date_end),
                )
            )
            day = month_end + timedelta(days=1)
        return periods

    def get_taxes(self):
        """return taxes, archived ones too"""
        return (
            self.env["account.tax"]
            .with_context(active_test=False)
            .search([("company_id", "in", self._get_company_and_parents().ids)])
        )

    def get_ob_totals(self):
        """return totals of opening balance"""
        result = dict(credit=0.0, debit=0.0, count=0)
        for line in self.get_ob_lines():
            balance = line["balance"]
            if balance > 0:
                result["debit"] += balance
            else:
                result["credit"] -= balance
            result["count"] += 1
        return result

    def get_ob_lines(self):
        """return opening balance entries

        Odoo books no entry to close a year. So the result of the years before is added
        to the account that shows it on the balance sheet, or debit and credit would not
        be equal. Revenue and costs since the start of the fiscal year, in a file that
        starts later, stay on their own accounts."""
        year_start = self._get_fiscal_year(self.date_start)["date_from"]
        self.env.cr.execute(
            "select l.account_id, "
            "split_part(a.account_type, '_', 1) in ('income', 'expense') "
            "and l.date < %(year_start)s as closed, "
            "sum(l.balance) "
            "from account_move_line l, account_account a "
            "where a.id = l.account_id and l.date < %(date_start)s "
            "and l.company_id=%(company_id)s "
            "and l.parent_state = 'posted' "
            "and l.display_type NOT IN %(no_amount)s "
            "group by 1, 2 order by 1",
            {
                "date_start": self.date_start,
                "year_start": year_start,
                "company_id": self.company_id.id,
                "no_amount": NO_AMOUNT,
            },
        )
        balances, result = {}, 0.0
        for account_id, closed, balance in self.env.cr.fetchall():
            if closed:
                result += float(balance)
            else:
                balances[account_id] = balances.get(account_id, 0.0) + float(balance)
        if round(result, 2):
            root = self.company_id.sudo().root_id
            unaffected = root.get_unaffected_earnings_account().id
            balances[unaffected] = balances.get(unaffected, 0.0) + result
        for account in self.env["account.account"].browse(balances):
            balance = round(balances[account.id], 2)
            if balance:
                yield dict(
                    account_id=account.id,
                    account_code=self.get_account_code(account),
                    balance=balance,
                )

    def get_move_line_count(self):
        """return amount of move lines"""
        self.env.cr.execute(
            "select count(*) from account_move_line "
            "where date >= %s "
            "and date <= %s "
            "and parent_state = 'posted' "
            "and display_type NOT IN ('line_section', 'line_subsection', 'line_note') "
            "and company_id=%s",
            (self.date_start, self.date_end, self.company_id.id),
        )
        return self.env.cr.fetchall()[0][0]

    def get_move_line_total_debit(self):
        """return total debit of move lines, by the sign of the balance: in storno
        accounting a debit can be negative, and that line is a credit in the file"""
        self.env.cr.execute(
            "select sum(balance) filter (where balance > 0) from account_move_line "
            "where date >= %s "
            "and date <= %s "
            "and parent_state = 'posted' "
            "and display_type NOT IN ('line_section', 'line_subsection', 'line_note') "
            "and company_id=%s",
            (self.date_start, self.date_end, self.company_id.id),
        )
        return round(self.env.cr.fetchall()[0][0] or 0.0, 2)

    def get_move_line_total_credit(self):
        """return total credit of move lines"""
        self.env.cr.execute(
            "select -sum(balance) filter (where balance < 0) from account_move_line "
            "where date >= %s "
            "and date <= %s "
            "and parent_state = 'posted' "
            "and display_type NOT IN ('line_section', 'line_subsection', 'line_note') "
            "and company_id=%s",
            (self.date_start, self.date_end, self.company_id.id),
        )
        return round(self.env.cr.fetchall()[0][0] or 0.0, 2)

    def get_journals(self):
        """return journals"""
        return (
            self.env["account.journal"]
            .with_context(active_test=False)
            .search([("company_id", "in", self._get_company_and_parents().ids)])
        )

    def get_moves(self, journal):
        """return moves for a journal, generator style"""
        move_ids = (
            self.env["account.move"]
            .search(
                [
                    ("date", ">=", self.date_start),
                    ("date", "<=", self.date_end),
                    ("journal_id", "=", journal.id),
                    ("company_id", "=", self.company_id.id),
                    ("state", "=", "posted"),
                ]
            )
            .ids
        )
        self.env["account.move"].invalidate_model()
        # the template accesses account.move#line_ids so it's crucial to reset those too
        self.env["account.move.line"].invalidate_model()
        for chunk in chunks(move_ids):
            yield from self.env["account.move"].browse(chunk)
            self.env["account.move"].invalidate_model()
            self.env["account.move.line"].invalidate_model()

    @api.model
    def get_move_period_number(self, move):
        return self.get_period_number(move.date)
