# this one must be first, as others inherit from it
from . import vat_declaration_mixin

# isort: split
from . import (
    l10n_be_vat_intra,
    l10n_be_vat_intra_client,
    partner_vat_list,
    partner_vat_list_client,
)
