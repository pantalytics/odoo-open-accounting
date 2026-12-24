// The scenarios' own books: a new Dutch company with a bank, a bookkeeper and somebody who
// may only invoice. Nothing of what is in the database already is touched.
const { URL, call, equal } = require("./lib.cjs");

const IBAN = "NL91ABNA0417164300";
const DAY = new Date().toISOString().slice(0, 10);

async function one(page, model, domain, fields = ["id"], context = {}) {
    const found = await call(page, model, "search_read", [domain, fields], { limit: 1, context });
    if (!found.length) throw new Error(`no ${model} for ${JSON.stringify(domain)}`);
    return found[0];
}

async function group(page, xmlid) {
    const [module, name] = xmlid.split(".");
    return (await one(page, "ir.model.data", [["module", "=", module], ["name", "=", name]], ["res_id"])).res_id;
}

async function make(page) {
    const stamp = Date.now().toString(36);
    const country = await one(page, "res.country", [["code", "=", "NL"]]);
    const eur = await one(page, "res.currency", [["name", "=", "EUR"], ["active", "in", [true, false]]]);
    await call(page, "res.currency", "write", [[eur.id], { active: true }]);
    const [company] = await call(page, "res.company", "create", [
        [{ name: `E2E ${stamp}`, country_id: country.id, currency_id: eur.id, vat: "NL123456782B90" }],
    ]);
    const context = { allowed_company_ids: [company] };
    const { result } = await (
        await page.request.post(`${URL}/web/session/get_session_info`, { data: { jsonrpc: "2.0", params: {} } })
    ).json();
    await call(page, "res.users", "write", [[result.uid], { company_ids: [[4, company]] }]);
    await call(page, "account.chart.template", "try_loading", [[], "nl", company], { context });
    const books = { stamp, company, context };
    books.bank = (await one(page, "account.journal", [["type", "=", "bank"], ["company_id", "=", company]], ["id"], context)).id;
    const [account] = await call(
        page,
        "res.partner.bank",
        "create",
        [[{ acc_number: IBAN, partner_id: (await one(page, "res.company", [["id", "=", company]], ["partner_id"])).partner_id[0], allow_out_payment: true, company_id: company }]],
        { context }
    );
    await call(page, "account.journal", "write", [[books.bank], { bank_account_id: account }], { context });
    books.users = {};
    for (const [role, groups] of Object.entries({
        bookkeeper: ["account.group_account_user"],
        administrator: ["account.group_account_manager"],
        invoicing: ["account.group_account_invoice"],
    })) {
        const login = `e2e-${role}-${stamp}`;
        const ids = [await group(page, "base.group_user")];
        for (const name of groups) ids.push(await group(page, name));
        await call(page, "res.users", "create", [
            [{ name: `E2E ${role}`, odoobot_state: "disabled", login, password: login, company_id: company, company_ids: [[6, 0, [company]]], group_ids: [[6, 0, ids]] }],
        ]);
        books.users[role] = login;
    }
    [books.customer, books.vendor] = await call(page, "res.partner", "create", [
        [
            { name: `Customer <b>${stamp}</b> 🚜`, is_company: true, company_id: company, email: "customer@example.com" },
            { name: `مورد ${stamp}`, is_company: true, company_id: company, bank_ids: [[0, 0, { acc_number: "NL20INGB0001234567", allow_out_payment: true }]] },
        ],
    ]);
    return books;
}

async function invoice(page, books, amount, values = {}) {
    const type = values.move_type || "out_invoice";
    const [id] = await call(
        page,
        "account.move",
        "create",
        [[{
            move_type: type,
            partner_id: type.startsWith("out") ? books.customer : books.vendor,
            invoice_date: DAY,
            invoice_line_ids: [[0, 0, { name: "Work", price_unit: amount, tax_ids: [[6, 0, values.taxes || []]] }]],
            ...values,
            taxes: undefined,
        }]],
        { context: books.context }
    );
    await call(page, "account.move", "action_post", [[id]], { context: books.context });
    const [move] = await call(page, "account.move", "read", [[id], ["name", "amount_total"]]);
    return move;
}

async function transfer(page, books, amount, text, values = {}) {
    const [id] = await call(
        page,
        "account.bank.statement.line",
        "create",
        [[{ journal_id: books.bank, date: DAY, payment_ref: text, amount, ...values }]],
        { context: books.context }
    );
    return id;
}

async function state(page, move, expected, message = "payment state") {
    const [found] = await call(page, "account.move", "read", [[move.id], ["payment_state"]]);
    equal(found.payment_state, expected, message);
}

// A CAMT.053 statement, with entries [amount, text].
function camt(number, opening, entries, { iban = IBAN, currency = "EUR" } = {}) {
    const amount = (value) =>
        `<Amt Ccy="${currency}">${Math.abs(value).toFixed(2)}</Amt><CdtDbtInd>${value < 0 ? "DBIT" : "CRDT"}</CdtDbtInd>`;
    const balance = (code, value) =>
        `<Bal><Tp><CdOrPrtry><Cd>${code}</Cd></CdOrPrtry></Tp>${amount(value)}<Dt><Dt>${DAY}</Dt></Dt></Bal>`;
    const closing = entries.reduce((sum, [value]) => sum + value, opening);
    const lines = entries.map(
        ([value, text], index) =>
            `<Ntry>${amount(value)}<Sts>BOOK</Sts><BookgDt><Dt>${DAY}</Dt></BookgDt><ValDt><Dt>${DAY}</Dt></ValDt>` +
            `<AcctSvcrRef>${number}-${index}</AcctSvcrRef><NtryDtls><TxDtls><RmtInf><Ustrd>${text}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>`
    );
    return (
        `<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>` +
        `<GrpHdr><MsgId>${number}</MsgId><CreDtTm>${DAY}T10:00:00</CreDtTm></GrpHdr><Stmt><Id>${number}</Id>` +
        `<CreDtTm>${DAY}T10:00:00</CreDtTm><Acct><Id><IBAN>${iban}</IBAN></Id><Ccy>${currency}</Ccy></Acct>` +
        `${balance("OPBD", opening)}${balance("CLBD", closing)}${lines.join("")}</Stmt></BkToCstmrStmt></Document>`
    );
}

module.exports = { DAY, IBAN, camt, invoice, make, one, state, transfer };
