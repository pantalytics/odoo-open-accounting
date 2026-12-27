#!/usr/bin/env node
// The scenarios of docs/SCENARIOS.md that need a browser.
//
//     node tools/e2e/run.cjs http://127.0.0.1:8069 [id or pattern]
//
// A database with the modules of this repository, and Playwright. E2E_LOGIN and E2E_PASSWORD
// are of an administrator (admin/admin). E2E_SHOTS is a folder for a picture of each failure.
const fs = require("fs");
const lib = require("./lib.cjs");
const { DAY, camt, invoice, make, one, state, transfer } = require("./books.cjs");
const { URL, call, check, done, equal, file, message, on, open, scenario, settled, signIn } = lib;

(async () => {
    const admin = await signIn();
    const books = await make(admin);
    const as = (role, options) => signIn(books.users[role], books.users[role], options);
    const page = await as("bookkeeper");
    const action = async (xmlid) => {
        const [module, name] = xmlid.split(".");
        const domain = [["module", "=", module], ["name", "=", name]];
        return `action-${(await one(admin, "ir.model.data", domain, ["res_id"])).res_id}`;
    };
    const IMPORT = await action("account_statement_import_file.account_statement_import_action");
    const BANK = await action("pan_accounting.action_bank_transactions");
    const read = async (model, ids, fields) => call(admin, model, "read", [[].concat(ids), fields], { context: books.context });
    const count = (model, domain) => call(admin, model, "search_count", [domain], { context: books.context });
    const mine = ["company_id", "=", books.company];

    async function upload(where, start = "import_file_button") {
        await open(page, IMPORT);
        await page.setInputFiles(".modal input[type=file]", where);
        await page.waitForTimeout(400);
        await page.locator(`.modal button[name=${start}]`).first().click();
        await settled(page);
    }
    const line = (id, on = page) => open(on, `${BANK}/${id}`).then(() => on.waitForTimeout(600));
    const pick = async (move, on = page) => {
        await on.locator(".o_data_row", { hasText: move.name }).first().click();
        await settled(on);
    };
    const reconcile = (on = page) => on.locator("button[name=reconcile_bank_line]:visible").first();
    const answer = (test, text) => check(test.test(text), `the message says: ${text.slice(0, 200)}`);

    // Menus -----------------------------------------------------------------------------

    async function menus(user) {
        const list = await user.evaluate(async () => {
            const all = await (await fetch("/web/webclient/load_menus")).json();
            const out = [];
            const walk = (id, path) => {
                const menu = all[id];
                const name = [...path, menu.name];
                if (menu.actionID) out.push([name.join(" > "), menu.actionID]);
                (menu.children || []).forEach((child) => walk(child, name));
            };
            const app = all.root.children.find((id) => all[id].xmlid === "account.menu_finance");
            walk(app, []);
            return out;
        });
        check(list.length > 10, `only ${list.length} menus`);
        const bad = [];
        for (const [name, id] of list) {
            user.errors = [];
            await open(user, `action-${id}`);
            const row = user.locator(".o_data_row td.o_data_cell").first();
            if ((await row.count()) && !(await user.locator(".modal").count())) {
                await row.click().catch(() => {});
                await settled(user);
            }
            const wide = await user.evaluate(() => document.documentElement.scrollWidth - innerWidth);
            // Community shows this one to accountants, and lets only administrators read it
            if (/Online Payments > Payment Methods/.test(name)) continue;
            if (user.errors.length) bad.push(`${name}: ${user.errors[0]}`);
            if (wide > 2) bad.push(`${name}: ${wide}px too wide`);
        }
        user.errors = [];
        check(!bad.length, bad.join(" | "));
    }
    await scenario("M1", "bookkeeper opens every menu", on(page, menus));
    await scenario("M2", "who may only invoice opens every menu", async () => {
        const user = await as("invoicing");
        await on(user, menus)();
        await user.context().close();
    });
    await scenario("M7", "administrator opens every menu", async () => {
        const user = await as("administrator");
        await on(user, menus)();
        await user.context().close();
    });
    await scenario("M3", "every menu on a phone", async () => {
        const user = await as("bookkeeper", { viewport: { width: 390, height: 844 }, hasTouch: true });
        await on(user, menus)();
        await user.context().close();
    });

    // Bank files ------------------------------------------------------------------------

    let first;
    await scenario("F1", "import a CAMT file, the invoice in it is paid", on(page, async () => {
        first = await invoice(admin, books, 100);
        await upload(file("one.xml", camt("S1", 0, [[100, `Paid ${first.name}`], [-7.5, "Costs"]])));
        check(await page.locator(".o_data_row", { hasText: "S1" }).count(), "the statement is not shown");
        await state(admin, first, "paid");
    }));
    await scenario("F2", "the same file again", on(page, async () => {
        await upload(file("one.xml", camt("S1", 0, [[100, `Paid ${first.name}`], [-7.5, "Costs"]])));
        await message(page);
        equal(await count("account.bank.statement.line", [["journal_id", "=", books.bank]]), 2, "lines");
    }));
    await scenario("F3", "import twice in a hurry", on(page, async () => {
        await open(page, IMPORT);
        await page.setInputFiles(".modal input[type=file]", file("two.xml", camt("S2", 92.5, [[5, "Twice"]])));
        await page.waitForTimeout(400);
        await page.locator(".modal button[name=import_file_button]").first().dblclick({ delay: 10 });
        await settled(page);
        page.errors = page.errors.filter((e) => !/UserError/.test(e));
        equal(await count("account.bank.statement.line", [["payment_ref", "=", "Twice"], mine]), 1, "lines");
    }));
    await scenario("F4", "an empty file is refused as it is chosen", on(page, async () => {
        const before = await count("account.bank.statement.line", [mine]);
        await open(page, IMPORT);
        await page.setInputFiles(".modal input[type=file]", file("zero.xml", ""));
        await settled(page);
        answer(/file is empty.*CAMT\.053/s, await message(page));
        equal(await count("account.bank.statement.line", [mine]), before, "lines");
    }));
    for (const [id, name, content, words] of [
        ["F5", "half.xml", camt("S3", 0, [[1, "Half"]]).slice(0, 600), /./],
        ["F6", "photo.png", Buffer.from("89504e470d0a1a0a0000000d49484452", "hex"), /./],
        ["F7", "bank.csv", "Date;Amount;Name\n01-01-2026;1,00;A\n", /mapping/i],
        ["F8", "other.xml", camt("S4", 0, [[1, "Other"]], { iban: "DE89370400440532013000" }), /DE89/],
        ["F9", "dollar.xml", camt("S5", 0, [[1, "Dollar"]], { currency: "USD" }), /USD/],
        ["F10", "old.sta", ":20:START\n:25:NL91ABNA0417164300\n:28C:1\n:60F:C240901EUR0,00\n", /CAMT\.053/],
    ]) {
        await scenario(id, `import ${name}`, on(page, async () => {
            const before = await count("account.bank.statement.line", [mine]);
            await upload(file(name, content));
            answer(words, await message(page));
            equal(await count("account.bank.statement.line", [mine]), before, "lines");
        }));
    }
    await scenario("F11", "no file, and Esc", on(page, async () => {
        await open(page, IMPORT);
        await page.locator(".modal button[name=import_file_button]").first().click();
        await page.waitForTimeout(800);
        check(await page.locator(".modal").count(), "the dialog is gone");
        await page.keyboard.press("Escape");
        await page.waitForTimeout(500);
        equal(await page.locator(".modal").count(), 0, "dialogs");
    }));
    await scenario("F12", "300 lines in one file", on(page, async () => {
        const entries = [...Array(300)].map((_, i) => [i % 3 ? 1.01 : -0.5, `Line ${i}`]);
        const start = Date.now();
        await open(page, IMPORT);
        await page.setInputFiles(".modal input[type=file]", file("big.xml", camt("BIG", 97.5, entries)));
        await page.waitForTimeout(500);
        await page.locator(".modal button[name=import_file_button]").first().click();
        await page.waitForSelector(".o_data_row", { timeout: 120000 });
        check(Date.now() - start < 60000, `${Date.now() - start} ms`);
        equal(await count("account.bank.statement.line", [["payment_ref", "like", "Line "], mine]), 300, "lines");
        const ids = await call(admin, "account.bank.statement", "search", [[["name", "=", "BIG"], mine]]);
        const lines = await call(admin, "account.bank.statement.line", "search", [[["statement_id", "in", ids]]]);
        await call(admin, "account.bank.statement", "unlink", [ids], { context: books.context });
        await call(admin, "account.bank.statement.line", "unlink", [lines], { context: books.context });
    }));

    // Reconcile -------------------------------------------------------------------------

    await scenario("R1", "pick an invoice and reconcile", on(page, async () => {
        const move = await invoice(admin, books, 210);
        const id = await transfer(admin, books, 210, "Thanks");
        await line(id);
        await pick(move);
        await reconcile().click();
        await settled(page);
        await state(admin, move, "paid");
    }));
    await scenario("R2", "reconcile with a double click", on(page, async () => {
        const move = await invoice(admin, books, 211);
        const id = await transfer(admin, books, 211, "Double");
        await line(id);
        await pick(move);
        await reconcile().dblclick({ delay: 10 });
        await settled(page);
        await state(admin, move, "paid");
        page.errors = page.errors.filter((e) => !/UserError/.test(e));
    }));
    await scenario("R3", "pay a part, then undo", on(page, async () => {
        const move = await invoice(admin, books, 300);
        const id = await transfer(admin, books, 120, "A part");
        await line(id);
        await pick(move);
        await reconcile().click();
        await settled(page);
        await state(admin, move, "partial");
        equal((await read("account.move", move.id, ["amount_residual"]))[0].amount_residual, 180, "open");
        await line(id);
        await page.locator("button[name=unreconcile_bank_line]:visible").first().click();
        await settled(page);
        const ok = page.locator(".modal button.btn-primary");
        if (await ok.count()) await ok.first().click();
        await settled(page);
        await state(admin, move, "not_paid");
    }));
    await scenario("R4", "refresh half way loses nothing and books nothing", on(page, async () => {
        const move = await invoice(admin, books, 212);
        const id = await transfer(admin, books, 212, "Half way");
        await line(id);
        await pick(move);
        await page.reload();
        await settled(page);
        await state(admin, move, "not_paid");
        await line(id);
        if (await reconcile().isDisabled()) await pick(move);
        await reconcile().click();
        await settled(page);
        await state(admin, move, "paid");
    }));
    await scenario("R5", "two people, one bank line", on(page, async () => {
        const other = await as("bookkeeper");
        const [a, b] = [await invoice(admin, books, 213), await invoice(admin, books, 213)];
        const id = await transfer(admin, books, 213, "Two tabs");
        await line(id);
        await line(id, other);
        await pick(a);
        await reconcile().click();
        await settled(page);
        await pick(b, other).catch(() => {});
        await reconcile(other).click({ timeout: 3000 }).catch(() => {});
        await settled(other);
        await other.context().close();
        const paid = (await read("account.move", [a.id, b.id], ["amount_residual"])).map((m) => m.amount_residual);
        equal(paid.reduce((x, y) => x + y), 213, "open of the two together");
        const [{ move_id }] = await read("account.bank.statement.line", id, ["move_id"]);
        const items = await call(admin, "account.move.line", "search_read", [[["move_id", "=", move_id[0]]], ["balance"]], { context: books.context });
        equal(items.reduce((sum, item) => sum + Math.max(0, item.balance), 0), 213, "the bank");
    }));
    await scenario("R6", "offline at the moment of reconciling", on(page, async () => {
        const move = await invoice(admin, books, 214);
        const id = await transfer(admin, books, 214, "Offline");
        await line(id);
        await pick(move);
        await page.context().setOffline(true);
        await reconcile().click();
        await page.waitForTimeout(1500);
        await page.context().setOffline(false);
        await page.waitForTimeout(3000);
        page.errors = page.errors.filter((e) => !/Connection|fetch|network/i.test(e));
        await state(admin, move, "not_paid");
        await line(id);
        if (await reconcile().isDisabled()) await pick(move);
        await reconcile().click();
        await settled(page);
        await state(admin, move, "paid");
    }));

    // Payments --------------------------------------------------------------------------

    await scenario("P1", "a bill to a file for the bank", on(page, async () => {
        const bill = await invoice(admin, books, 88.8, { move_type: "in_invoice", ref: "V-1" });
        await open(page, `vendor-bills/${bill.id}`);
        const add = page.locator("button[name=create_account_payment_line]:visible");
        await add.first().click();
        await settled(page);
        for (const step of ["draft2open", "open2generated"]) {
            await page.locator(`button[name=${step}]:visible`).first().click();
            await settled(page);
        }
        const [order] = await call(admin, "account.payment.order", "search_read", [[mine], ["state", "payment_file_id"]], { context: books.context });
        equal(order.state, "generated", "the order");
        check(order.payment_file_id, "no file");
    }));
    await scenario("P14", "two bills on two bank accounts of one vendor", on(page, async () => {
        const context = { context: books.context };
        const make = async (model, values) => (await call(admin, model, "create", [[values]], context))[0];
        const vendor = await make("res.partner", { name: "Two Accounts", company_id: books.company });
        const accounts = [];
        for (const acc_number of ["NL20INGB0001234567", "NL39RABO0300065264"]) {
            accounts.push(await make("res.partner.bank", { acc_number, partner_id: vendor, allow_out_payment: true }));
        }
        const bills = [];
        for (const [i, partner_bank_id] of [...accounts].reverse().entries()) {
            const bill = await invoice(admin, books, 10 + i, { move_type: "in_invoice", ref: `T-${i}`, partner_id: vendor, partner_bank_id });
            bills.push(bill.id);
            await open(page, `vendor-bills/${bill.id}`);
            await page.locator("button[name=create_account_payment_line]:visible").first().click();
            await settled(page);
        }
        const lines = await call(admin, "account.payment.line", "search_read", [[["partner_id", "=", vendor]], ["partner_bank_id"]], { ...context, order: "id" });
        equal(lines.map((line) => line.partner_bank_id[0]), [...accounts].reverse(), "accounts on the order");
    }));
    await scenario("P2", "Pay with a double click pays once", on(page, async () => {
        const move = await invoice(admin, books, 77);
        await open(page, `customer-invoices/${move.id}`);
        await page.locator("button[name=action_register_payment]:visible").first().click();
        await page.waitForSelector(".modal button[name=action_create_payments]");
        await page.locator(".modal button[name=action_create_payments]").dblclick({ delay: 10 });
        await settled(page);
        equal(await count("account.payment", [["memo", "=", move.name], mine]), 1, "payments");
    }));

    // Reports ---------------------------------------------------------------------------

    for (const [id, name, xmlid] of [
        ["L1", "general ledger", "account_financial_report.action_general_ledger_wizard"],
        ["L2", "trial balance", "account_financial_report.action_trial_balance_wizard"],
        ["L3", "journal ledger", "account_financial_report.action_journal_ledger_wizard"],
        ["L4", "open items", "account_financial_report.action_open_items_wizard"],
        ["L5", "aged balance", "account_financial_report.action_aged_partner_balance_wizard"],
        ["L6", "VAT report", "account_financial_report.action_vat_report_wizard"],
    ]) {
        await scenario(id, `${name} on the screen and as a sheet`, on(page, async () => {
            await open(page, await action(xmlid));
            for (const field of ["receivable_accounts_only", "payable_accounts_only"]) {
                const box = page.locator(`.modal [name=${field}] input`);
                if (/L[45]/.test(id) && (await box.count())) await box.check();
            }
            const [sheet] = await Promise.all([
                page.waitForEvent("download", { timeout: 60000 }),
                page.locator(".modal button[name=button_export_xlsx]").click(),
            ]);
            check(fs.statSync(await sheet.path()).size > 3000, "an empty sheet");
            if (!(await page.locator(".modal").count())) await open(page, await action(xmlid));
            await page.locator(".modal button[name=button_export_html]").click();
            await page.waitForSelector(".modal", { state: "detached", timeout: 60000 });
            await page.getByText(/^E2E \w+ *· *EUR/).first().waitFor({ timeout: 60000 });
        }));
    }
    for (const [id, name, xmlid] of [
        ["L7", "balance sheet", "pan_accounting.action_balance_sheet"],
        ["L8", "profit and loss", "pan_accounting.action_profit_and_loss"],
    ]) {
        await scenario(id, `${name} on the screen`, on(page, async () => {
            await open(page, await action(xmlid));
            await page.waitForSelector(".mis_table, .oe_mis_builder_content table, table.mis_builder", { timeout: 30000 });
        }));
    }

    await scenario("P18", "a bill back in draft stops the payment order", on(page, async () => {
        const bill = await invoice(admin, books, 77.7, { move_type: "in_invoice", ref: "V-18" });
        await open(page, `vendor-bills/${bill.id}`);
        await page.locator("button[name=create_account_payment_line]:visible").first().click();
        await settled(page);
        await call(admin, "account.move", "button_draft", [[bill.id]]);
        await page.locator("button[name=draft2open]:visible").first().click();
        answer(/not posted/, await message(page));
        await page.locator(".modal button.btn-primary").first().click();
        await page.locator("button[name=action_cancel]:visible, button[name=cancel]:visible").first().click();
        await settled(page);
    }));

    // Assets ----------------------------------------------------------------------------

    for (const [id, width] of [["A7", 1440], ["A8", 390]]) {
        await scenario(id, `remove an asset and take it back, ${width} wide`, async () => {
            const user = await as("administrator", { viewport: { width, height: 844 } });
            await on(user, async () => {
                const context = { context: books.context };
                const find = async (type) =>
                    (await one(admin, "account.account", [["account_type", "=", type], ["company_ids", "in", [books.company]]], ["id"], books.context)).id;
                const journal = await one(admin, "account.journal", [["type", "=", "general"], mine], ["id"], books.context);
                const [profile] = await call(admin, "account.asset.profile", "create", [[{
                    name: `Machines ${id}`, company_id: books.company, journal_id: journal.id,
                    account_asset_id: await find("asset_fixed"), account_depreciation_id: await find("asset_current"),
                    account_expense_depreciation_id: await find("expense"),
                    account_plus_value_id: await find("income"), account_min_value_id: await find("expense"),
                    method_number: 5, method_period: "month", prorata: true,
                }]], context);
                const [asset] = await call(admin, "account.asset", "create", [[{
                    name: `Lathe ${id}`, profile_id: profile, purchase_value: 1200, salvage_value: 200, date_start: DAY,
                }]], context);
                await call(admin, "account.asset", "compute_depreciation_board", [[asset]], context);
                await call(admin, "account.asset", "validate", [[asset]], context);
                const form = `${await action("account_asset_management.account_asset_action")}/${asset}`;
                await open(user, form);
                if (width < 500) await user.locator(".o_statusbar_buttons .dropdown-toggle").click();
                await user.locator("button[name=remove]:visible").first().click();
                await settled(user);
                await user.locator(".modal button[name=remove]").click();
                await settled(user);
                const [removal] = await call(admin, "account.asset.line", "search_read", [
                    [["asset_id", "=", asset], ["type", "=", "remove"]], ["move_id"],
                ], context);
                await call(admin, "account.move", "action_post", [[removal.move_id[0]]], context);
                const bought = await call(admin, "account.move.line", "search_read", [
                    [["move_id", "=", removal.move_id[0]], ["credit", "=", 1200]], ["id"],
                ], context);
                equal(bought.length, 1, "the whole purchase value");
                await open(user, form);
                await user.locator(".o_notebook .nav-link", { hasText: "Depreciation Board" }).click();
                await user.locator("button[name=unlink_move]:visible").last().click();
                await user.locator(".modal button.btn-primary").first().click();
                await user.locator(".modal button[name=reverse_move]").click();
                await settled(user);
                equal((await read("account.asset", asset, ["state"]))[0].state, "open", "the asset");
                const next = [["asset_id", "=", asset], ["type", "=", "depreciate"], ["move_check", "=", false]];
                check(await count("account.asset.line", next), "nothing is depreciated any more");
            })();
            await user.context().close();
        });
    }

    // Dutch filing ----------------------------------------------------------------------

    await scenario("N1", "VAT return from new to done", on(page, async () => {
        const vat = await call(admin, "account.tax", "search_read", [[["type_tax_use", "=", "sale"], ["amount", "=", 21], mine], ["id"]], { limit: 1, context: books.context });
        // New opens on the last quarter that is over
        const [year, month] = DAY.split("-").map(Number);
        const quarter = new Date(Date.UTC(year, Math.floor((month - 1) / 3) * 3, 0)).toISOString().slice(0, 10);
        await invoice(admin, books, 1000, { taxes: [vat[0].id], invoice_date: quarter });
        await open(page, `${await action("l10n_nl_tax_statement.action_account_vat_statement_nl")}/new`);
        const name = page.locator("[name=name] input").first();
        if ((await name.count()) && !(await name.inputValue())) await name.fill("E2E");
        await page.locator("button[name=statement_update]:visible").first().click();
        await settled(page);
        const [found] = await call(admin, "l10n.nl.vat.statement", "search_read", [[mine], ["btw_total"]], { context: books.context });
        equal(found.btw_total, 210, "to pay");
    }));
    await scenario("N16", "Post asks first when something is left out", on(page, async () => {
        const [account] = await call(admin, "account.account", "search", [[["account_type", "=", "income"], ["company_ids", "in", [books.company]]]], { limit: 1, context: books.context });
        const [found] = await call(admin, "l10n.nl.vat.statement", "search_read", [[mine], ["to_date"]], { context: books.context });
        const [tag] = await call(admin, "account.account.tag", "search", [[["name", "=", "1a (BTW)"], ["country_id.code", "=", "NL"]]]);
        const items = [[0, 0, { account_id: account, balance: -300, tax_tag_ids: [[6, 0, [tag]]] }], [0, 0, { account_id: account, balance: 300 }]];
        const [entry] = [].concat(await call(admin, "account.move", "create", [[{ date: found.to_date, line_ids: items }]], { context: books.context }));
        await call(admin, "account.move", "action_post", [[entry]], { context: books.context });
        await open(page, `${await action("l10n_nl_tax_statement.action_account_vat_statement_nl")}/${found.id}`);
        const alert = await page.locator(".alert-warning:visible").first().innerText();
        check(/1a VAT: .*300\.00.*Add this yourself/.test(alert), alert);
        await page.locator("button[name=pan_confirm_post]:visible").first().click();
        await page.waitForSelector(".modal button[name=confirm]:visible");
        check(/300\.00/.test(await page.locator(".modal").innerText()), "no amount in the dialog");
        const stateOf = async () => (await read("l10n.nl.vat.statement", found.id, ["state"]))[0].state;
        equal(await stateOf(), "draft", "state");
        if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/confirm.png` });
        await page.locator(".modal button[name=confirm]:visible").click();
        await settled(page);
        equal(await stateOf(), "posted", "state");
        if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/posted.png` });
    }));
    await scenario("N2", "audit file from new to download", on(page, async () => {
        await open(page, `${await action("l10n_nl_xaf_auditfile_export.action_auditfiles")}/new`);
        const name = page.locator("[name=name] input").first();
        if (!(await name.inputValue())) await name.fill("E2E / file");
        await page.locator("button[name=button_generate]:visible").first().click();
        await settled(page);
        await page.waitForTimeout(1500);
        const [found] = await call(admin, "xaf.auditfile.export", "search_read", [[mine], ["auditfile_success", "version"]], { context: books.context });
        equal([found.auditfile_success, found.version], [true, "4.0"], "the file");
    }));

    // Lock dates ------------------------------------------------------------------------

    await scenario("C1", "a bank line in a closed month", on(page, async () => {
        const day = new Date(Date.UTC(new Date().getUTCFullYear(), new Date().getUTCMonth(), 0)).toISOString().slice(0, 10);
        await call(admin, "res.company", "write", [[books.company], { fiscalyear_lock_date: day }], { context: books.context });
        const before = await count("account.bank.statement.line", [mine]);
        await upload(file("late.xml", camt("LATE", 0, [[1, "Late"]]).replaceAll(DAY, day)));
        const text = await message(page).catch(() => "");
        const late = await call(admin, "account.bank.statement.line", "search_read", [[["payment_ref", "=", "Late"], mine], ["date"]], { context: books.context });
        check(text || late.every((l) => l.date > day), "booked in the closed month");
        check((await count("account.bank.statement.line", [mine])) - before <= 1, "lines");
        await call(admin, "res.company", "write", [[books.company], { fiscalyear_lock_date: false }], { context: books.context });
    }));

    // Other languages -------------------------------------------------------------------

    await scenario("T1", "the form on a phone", async () => {
        const user = await as("bookkeeper", { viewport: { width: 390, height: 844 }, hasTouch: true });
        await on(user, async () => {
            const move = await invoice(admin, books, 215);
            const id = await transfer(admin, books, 215, "On a phone");
            await line(id, user);
            await pick(move, user);
            await reconcile(user).click();
            await settled(user);
            await state(admin, move, "paid");
        })();
        await user.context().close();
    });
    await done();
})().catch((error) => {
    console.error(error);
    process.exit(1);
});
