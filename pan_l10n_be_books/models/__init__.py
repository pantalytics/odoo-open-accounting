from . import account_move, intra_listing, ir_ui_menu, res_company, vat_return

# isort: split
# The parts of a return, each in its own file: they need the model to be there
from . import checks, closing, intervat, vat_return_line
