## 19.0.1.0.0 (2026-12-27)

Port to 19.0 by Pantalytics. Changed on the way:

### Both listings

- `fix_eu_vat_number` and the action target `inline` are gone from Odoo.
- One line for each VAT number, however it is written and whichever contact,
  archived or not, is on the invoice. It was one line for each partner.
- A listing keeps its company. It took the company that was active at the time
  of each click. Branches with the VAT number of their company are included, and
  a foreign company uses its VAT registration in Belgium.
- Customers that Intervat does not take are shown with the reason, and the file
  waits until they are corrected or removed from the list.
- No empty elements in the file, an error instead when the address of the company
  is incomplete, sequence numbers without gaps after a customer is removed, and
  the name of the company instead of that of its contact for invoices.
- The reference of the declarant no longer changes each time that it is read.
- For accountants and accounting administrators only, instead of all employees.
- The file is checked against the schemas in `reports/` when these are complete.
- Dutch and French.

### Intra-Community listing

- Invoices and credit notes of a customer are one line for each code.
- Greece is EL, and Croatia is a member state. The tab with countries is gone: it
  did nothing.
- The period is chosen from a list and sets the dates. They could contradict the
  period code in the file.
- The total is compared with grids 44 + 46 - 48 of the VAT return.

### Annual client listing

- Turnover of more than 250 euro, no longer 250 euro and more: "un montant total
  hors TVA de plus de 250 euros" (FPS Finance, "Liste annuelle des clients
  assujettis").
- Customers with a negative turnover, because of credit notes on invoices of an
  earlier year, are listed with the minus sign.
- Credit notes on exports and other sales of grid 47 no longer lower the turnover.
- VAT of cash basis taxes counts once, when it is paid.
- One wrong VAT number no longer stops the whole listing, and companies without a
  VAT number are named.
