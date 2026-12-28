# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import polib

from odoo import api, models
from odoo.tools import file_open
from odoo.tools.translate import CodeTranslations, code_translations, get_po_paths

OURS = "pan_l10n_nl_books"
THEIRS = "l10n_nl_tax_statement"

_their_code_translations = CodeTranslations._get_code_translations


def _get_code_translations(module_name, lang, filter_func):
    """Odoo reads messages in code from the files of that module alone"""
    translations = _their_code_translations(module_name, lang, filter_func)
    if module_name != THEIRS:
        return translations
    for path in get_po_paths(OURS, lang):
        if "i18n_extra" not in path:
            continue
        with file_open(path, "rb") as file:
            for entry in polib.pofile(file.read().decode()):
                if filter_func({"value": entry.msgstr, "comments": entry.comment}):
                    translations[entry.msgid] = entry.msgstr
    return translations


CodeTranslations._get_code_translations = staticmethod(_get_code_translations)
code_translations.python_translations.clear()
code_translations.web_translations.clear()


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _load_module_terms(self, modules, langs, overwrite=False):
        """The OCA has "Posted" as "Ingezonden", while nothing was sent then. A translation
        that is there stays, so ours go last."""
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        if OURS in modules or THEIRS in modules:
            super()._load_module_terms([OURS], langs, overwrite=True)
        return res
