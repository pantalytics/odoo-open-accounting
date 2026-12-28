#!/usr/bin/env node
// The scenarios of docs/SCENARIOS.md for the modules that are installed apart: loans,
// transfers, deferrals, fiscal categories, statements, bank connections.
//
//     node tools/e2e/apart.cjs http://127.0.0.1:8069 [id or pattern]
//
// E2E_PICTURES is a folder for a picture of every screen, at 1440 and at 390 wide.
const path = require("path");
const lib = require("./lib.cjs");
const { invoice, make, one } = require("./books.cjs");
const { call, check, done, equal, message, on, open, scenario, settled, signIn } = lib;
const pictures = process.env.E2E_PICTURES;

const iso = (date) => date.toISOString().slice(0, 10);
const now = new Date();
const month = (offset, day = 1) => iso(new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + offset, day)));

(async () => {
    const admin = await signIn();
    const books = await make(admin);
    const page = await signIn(books.users.bookkeeper, books.users.bookkeeper);
    const phone = await signIn(books.users.bookkeeper, books.users.bookkeeper, {
        viewport: { width: 390, height: 844 },
        isMobile: true,
        hasTouch: true,
        deviceScaleFactor: 2,
    });
    const manager = await signIn(books.users.administrator, books.users.administrator);
    const context = { context: books.context };
    const action = async (xmlid) => {
        const [module, name] = xmlid.split(".");
        const domain = [["module", "=", module], ["name", "=", name]];
        return `action-${(await one(admin, "ir.model.data", domain, ["res_id"])).res_id}`;
    };
    const account = async (name, code, account_type) => {
        const [id] = await call(admin, "account.account", "create", [[{ name, code, account_type }]], context);
        return { id, name, code };
    };
    const long = await account("Bank loan", "070900", "liability_non_current");
    const short = await account("Bank loan, within a year", "130900", "liability_current");
    const interest = await account("Interest paid", "490900", "expense");
    const rent = await account("Rent", "400900", "expense");
    const sales = await account("Rent of the shop", "400910", "expense");
    const factory = await account("Rent of the factory", "400920", "expense");
    const meals = await account("Meals", "440900", "expense");
    const ahead = await account("Paid ahead", "120900", "asset_prepayments");
    const received = await account("Received ahead", "120910", "liability_current");
    const cash = await account("Till", "100900", "asset_current");

    async function look(url, name, before = async () => {}) {
        for (const [user, width] of [[page, 1440], [phone, 390]]) {
            await open(user, url);
            await before(user);
            await settled(user);
            const wide = await user.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
            check(wide <= 1, `${name} is ${wide} pixels wider than a screen of ${width}`);
            if (pictures) await user.screenshot({ path: path.join(pictures, `${name}_${width}.png`) });
            const broken = [...new Set(user.errors)].join(" | ");
            check(!broken, `${name} at ${width}: ${broken}`);
        }
    }
    async function choose(on, field, text) {
        const input = on.locator(`.o_field_widget[name=${field}] input:visible`).first();
        await input.fill(text);
        await on.locator(".o-autocomplete--dropdown-item", { hasText: text }).first().click();
    }
    const fill = (on, field, text) => on.locator(`.o_field_widget[name=${field}] input:visible`).first().fill(text);
    const press = async (on, name) => {
        await on.locator(`button[name="${name}"]:visible`).first().click();
        await settled(on);
    };
    const yes = async (on) => {
        await on.locator(".modal-footer .btn-primary").last().click();
        await settled(on);
    };
    const save = async (on) => {
        await on.locator(".o_form_button_save:visible").first().click();
        await settled(on);
    };
    const book = (day, items) =>
        call(admin, "account.move", "create", [[{
            date: day,
            line_ids: items.map(([one, balance]) => [0, 0, { account_id: one.id, balance }]),
        }]], context).then(([id]) => call(admin, "account.move", "action_post", [[id]], context).then(() => id));

    await scenario("L1", "a loan from the screen", on(page, async () => {
        await open(page, `${await action("pan_accounting_loan.pan_loan_action")}/new`);
        await fill(page, "name", "Bank loan for the van");
        await fill(page, "amount", "12000");
        await choose(page, "long_term_account_id", long.code);
        await choose(page, "short_term_account_id", short.code);
        await choose(page, "interest_account_id", interest.code);
        await save(page);
        await page.getByRole("button", { name: "Compute Schedule" }).click();
        await page.waitForSelector(".modal");
        await fill(page, "interest_rate", "6");
        await fill(page, "count", "24");
        await press(page, "action_compute");
        await press(page, "action_confirm");
        const loan = await one(page, "pan.loan", [["company_id", "=", books.company]], ["state", "line_ids", "move_count"]);
        equal([loan.state, loan.line_ids.length], ["running", 24], "the loan");
        const lines = await call(page, "pan.loan.line", "read", [loan.line_ids, ["payment", "principal"]]);
        equal(lines[0].payment, 531.85, "the payment of 12000 at 6% in 24 months");
        equal(Math.round(lines.reduce((sum, l) => sum + l.principal, 0) * 100), 1200000, "repaid");
        books.loan = loan.id;
    }));
    await scenario("L2", "the loan, the list and the analysis", async () => {
        await look(`${await action("pan_accounting_loan.pan_loan_action")}/${books.loan}`, "loan");
        await look(await action("pan_accounting_loan.pan_loan_action"), "loans");
        await look(await action("pan_accounting_loan.pan_loan_line_action"), "loans_analysis");
    });
    await scenario("L3", "repay early", on(page, async () => {
        await open(page, `${await action("pan_accounting_loan.pan_loan_action")}/${books.loan}`);
        await page.getByRole("button", { name: "Repay Early" }).click();
        await page.waitForSelector(".modal");
        if (pictures) await page.screenshot({ path: path.join(pictures, "loan_repay_1440.png") });
        await press(page, "action_repay");
        const [loan] = await call(page, "pan.loan", "read", [[books.loan], ["line_ids"]]);
        equal(loan.line_ids.length, 1, "payments left");
    }));
    await scenario("T1", "a transfer from the screen", on(page, async () => {
        await book(month(-2, 5), [[rent, 1000], [cash, -1000]]);
        await book(month(-1, 5), [[rent, 500], [cash, -500]]);
        await open(page, `${await action("pan_accounting_transfer.pan_transfer_action")}/new`);
        await fill(page, "name", "Rent to departments");
        await choose(page, "account_ids", rent.code);
        for (const [to, percent] of [[sales, "60"], [factory, "40"]]) {
            await page.locator(".o_field_x2many_list_row_add a").first().click();
            await choose(page, "account_id", to.code);
            await page.locator(".o_selected_row .o_field_widget[name=percent] input").fill(percent);
        }
        await save(page);
        const mine = [["company_id", "=", books.company]];
        const transfer = await one(page, "pan.transfer", mine);
        await call(page, "pan.transfer", "write", [[transfer.id], { date_start: month(-2) }]);
        await open(page, `${await action("pan_accounting_transfer.pan_transfer_action")}/${transfer.id}`);
        await press(page, "action_start");
        const [found] = await call(page, "pan.transfer", "read", [[transfer.id], ["state", "move_count"]]);
        equal([found.state, found.move_count], ["running", 2], "the transfer");
        const items = await call(page, "account.move.line", "search_read", [[["account_id", "=", sales.id]], ["balance"]], context);
        equal(items.map((item) => item.balance).sort(), [300, 600], "what the shop pays");
        books.transfer = transfer.id;
    }));
    await scenario("T2", "the transfer and the list", async () => {
        await look(`${await action("pan_accounting_transfer.pan_transfer_action")}/${books.transfer}`, "transfer");
        await look(await action("pan_accounting_transfer.pan_transfer_action"), "transfers");
    });
    await scenario("D1", "a bill of a year is spread", on(page, async () => {
        await call(admin, "res.company", "write", [[books.company], {
            pan_deferred_expense_account_id: ahead.id,
            pan_deferred_revenue_account_id: received.id,
        }]);
        const line = { name: "Insurance", price_unit: 1200, account_id: rent.id, tax_ids: [[6, 0, []]], start_date: month(0), end_date: month(12, 0) };
        const bill = await invoice(admin, books, 0, { move_type: "in_invoice", invoice_line_ids: [[0, 0, line]] });
        await open(page, `${await action("account.action_move_in_invoice")}/${bill.id}`);
        await press(page, "action_pan_deferral_entries");
        check((await page.locator(".o_data_row").count()) >= 12, "fewer than 12 entries");
        books.bill = bill.id;
    }));
    await scenario("D2", "the bill and the report", async () => {
        await look(`${await action("account.action_move_in_invoice")}/${books.bill}`, "deferral_bill");
        await look(await action("pan_accounting_deferral.pan_deferral_line_action"), "deferral_report");
    });
    await scenario("F1", "what is not deductible", on(page, async () => {
        await open(page, `${await action("pan_accounting_fiscal_category.pan_fiscal_category_action")}/new`);
        await fill(page, "name", "Meals and drinks");
        await choose(page, "account_ids", meals.code);
        await page.locator(".o_field_x2many_list_row_add a").first().click();
        await page.locator(".o_selected_row .o_field_widget[name=date_from] input").fill("01/01/2020");
        await page.keyboard.press("Tab");
        await page.locator(".o_selected_row .o_field_widget[name=rate] input").fill("20");
        await save(page);
        await book(month(0), [[meals, 250], [cash, -250]]);
        const row = await one(page, "pan.fiscal.report", [["account_id", "=", meals.id]], ["disallowed", "allowed"]);
        equal([row.disallowed, row.allowed], [50, 200], "20% of 250");
        await look(`${await action("pan_accounting_fiscal_category.pan_fiscal_category_action")}`, "fiscal_categories");
        await look(await action("pan_accounting_fiscal_category.pan_fiscal_report_action"), "fiscal_report");
    }));
    await scenario("R1", "cash flow statement and executive summary", async () => {
        const bank = await one(admin, "account.account", [["account_type", "=", "asset_cash"]], ["id"], books.context);
        const income = await one(admin, "account.account", [["account_type", "=", "income"]], ["id"], books.context);
        await book(month(0), [[bank, 2500], [income, -2500]]);
        for (const key of ["cash_flow", "summary"]) {
            await look(await action(`pan_accounting_statements.action_${key}`), key, async (user) => {
                await user.waitForSelector(".mis_table tr, .oe_mis_builder_content table tr, table.mis_builder tr", { timeout: 20000 });
                const text = await user.locator(".mis_table, .oe_mis_builder_content, table.mis_builder").first().innerText();
                check(!/#(ERR|DIV|NAME)/.test(text), `${key}: ${text.slice(0, 300)}`);
            });
        }
    });
    await scenario("B1", "connect a bank, without a way out to the service", on(manager, async () => {
        await open(manager, await action("account.open_account_journal_dashboard_kanban"));
        if (pictures) await manager.screenshot({ path: path.join(pictures, "dashboard_1440.png") });
        await press(manager, "action_pan_connect");
        await manager.waitForSelector(".modal");
        await fill(manager, "client", "nobody");
        await fill(manager, "secret", "nothing");
        if (pictures) await manager.screenshot({ path: path.join(pictures, "connect_1440.png") });
        await press(manager, "action_connect");
        const text = await message(manager);
        check(/reached|accept|Ponto/.test(text), text);
        const left = await call(admin, "online.bank.statement.provider", "search_count", [[["company_id", "=", books.company]]], context);
        equal(left, 0, "connections left behind");
    }));
    await done();
})().catch((error) => {
    console.error(error);
    process.exit(1);
});
