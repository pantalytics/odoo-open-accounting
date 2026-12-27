# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""i18n_extra has the words that Odoo and the OCA miss or have wrong, and the names we gave
to their menus. Odoo loads such a file, but keeps what is there, and never reads messages in
the code of one module from the file of another. This does both."""

import re

import polib

from odoo import api, models
from odoo.tools import file_open
from odoo.tools.translate import (
    CodeTranslations,
    TranslationImporter,
    code_translations,
    get_po_paths,
)

OURS = "pan_accounting"


def _words(lang):
    """(path, entries) of each i18n_extra file for this language"""
    for path in get_po_paths(OURS, lang):
        if "i18n_extra" in path:
            with file_open(path, "rb") as file:
                yield path, polib.pofile(file.read().decode())


def _modules(entries):
    return {
        module
        for entry in entries
        for module in re.findall(r"\w+", entry.comment.split("\n")[0])[1:]
    }


_their_code_translations = CodeTranslations._get_code_translations


def _get_code_translations(module_name, lang, filter_func):
    translations = _their_code_translations(module_name, lang, filter_func)
    code = f"code:addons/{module_name}/"
    for _path, entries in _words(lang):
        for entry in entries:
            row = {"value": entry.msgstr, "comments": entry.comment}
            if filter_func(row) and any(
                name.startswith(code) for name, _line in entry.occurrences
            ):
                translations[entry.msgid] = entry.msgstr
    return translations


CodeTranslations._get_code_translations = staticmethod(_get_code_translations)
code_translations.python_translations.clear()
code_translations.web_translations.clear()


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _load_module_terms(self, modules, langs, overwrite=False):
        """Last, also for a module or a language that is installed later"""
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        for lang in langs:
            for path, entries in _words(lang):
                named = _modules(entries)
                if named.union([OURS]).intersection(modules):
                    self._pan_load_words(path, lang, entries, named)
        return res

    @api.model
    def _pan_load_words(self, path, lang, entries, modules):
        """Over what the module itself says, and not over what a user made of it"""
        sources = {
            name.split(":", 1)[1]: entry.msgid
            for entry in entries
            for name, _line in entry.occurrences
            if name.startswith("model:")
        }
        ours = TranslationImporter(self.env.cr, verbose=False)
        ours.load_file(path, lang)
        theirs = TranslationImporter(self.env.cr, verbose=False)
        for module in modules.intersection(self._installed()):
            for their_path in get_po_paths(module, lang):
                theirs.load_file(their_path, lang)
        for words, known in (
            (ours.model_translations, theirs.model_translations),
            (ours.model_terms_translations, theirs.model_terms_translations),
        ):
            for model, fields in words.items():
                for name, by_xmlid in fields.items():
                    english = {
                        xmlid: sources.get(f"{model},{name}:{xmlid}")
                        for xmlid in by_xmlid
                    }
                    self._pan_drop_changed(
                        model, name, by_xmlid, known[model][name], lang, english
                    )
        ours.save(force_overwrite=True)

    @api.model
    def _pan_drop_changed(self, model, name, words, known, lang, english):
        modules = {xmlid.split(".")[0] for xmlid in words}
        data = self.env["ir.model.data"].search(
            [("model", "=", model), ("module", "in", list(modules))]
        )
        ids = {row.complete_name: row.res_id for row in data}
        Model = self.env[model].with_context(active_test=False)
        records = Model.browse({ids[xmlid] for xmlid in words if xmlid in ids}).exists()
        field = Model._fields[name]
        for xmlid in list(words):
            record = records.browse(ids.get(xmlid)).with_prefetch(records.ids)
            if record not in records:
                del words[xmlid]
                continue
            source = record.with_context(lang="en_US")[name] or ""
            value = record.with_context(lang=lang)[name] or ""
            if field.translate is True:
                if source != english[xmlid] or value not in (
                    source,
                    known[xmlid].get(lang),
                    words[xmlid].get(lang),
                ):
                    del words[xmlid]
                continue
            terms = field.get_translation_dictionary(source, {lang: value})
            for term in list(words[xmlid]):
                # a view keeps no spaces at the ends
                if term in terms and terms[term][lang].strip() not in (
                    term.strip(),
                    (known[xmlid][term].get(lang) or "").strip(),
                    words[xmlid][term].get(lang).strip(),
                ):
                    del words[xmlid][term]
