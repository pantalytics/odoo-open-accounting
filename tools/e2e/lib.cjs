// What every scenario needs: a browser that watches for errors, calls to the server to
// prepare and to look at the books, and a pass or a fail per scenario.
const { chromium } = require("playwright");
const fs = require("fs");
const os = require("os");
const path = require("path");

const URL = process.argv[2] || "http://127.0.0.1:8069";
const ONLY = process.argv[3];
const LOGIN = process.env.E2E_LOGIN || "admin";
const PASSWORD = process.env.E2E_PASSWORD || "admin";
const files = fs.mkdtempSync(path.join(os.tmpdir(), "acc-e2e-"));
const shots = process.env.E2E_SHOTS;
let browser;
const results = [];

function check(ok, message) {
    if (!ok) throw new Error(message);
}

function equal(found, expected, message) {
    check(
        JSON.stringify(found) === JSON.stringify(expected),
        `${message}: ${JSON.stringify(found)} instead of ${JSON.stringify(expected)}`
    );
}

// A page of a user that signed in. page.errors has what went wrong and was not expected.
async function signIn(login = LOGIN, password = PASSWORD, options = {}) {
    browser ??= await chromium.launch();
    const context = await browser.newContext({
        viewport: { width: 1440, height: 900 },
        acceptDownloads: true,
        ...options,
    });
    const page = await context.newPage();
    watch(page);
    await page.goto(`${URL}/web/login`);
    await page.fill("#login", login);
    await page.fill("#password", password);
    await page.click("button[type=submit]");
    await page.waitForSelector(".o_navbar", { timeout: 60000 });
    return page;
}

function watch(page) {
    page.errors = [];
    page.on("pageerror", (error) => page.errors.push(`script: ${error}`.slice(0, 300)));
    page.on("response", async (response) => {
        if (response.status() >= 500) page.errors.push(`${response.status()} ${response.url()}`);
        if (!/json/.test(response.headers()["content-type"] || "")) return;
        const answer = await response.json().catch(() => null);
        if (answer?.error) {
            const { name, message } = answer.error.data || {};
            page.errors.push(`${name}: ${message}`.slice(0, 400));
        }
    });
}

// Call a method as the user of the page.
async function call(page, model, method, args = [], kwargs = {}) {
    const response = await page.request.post(`${URL}/web/dataset/call_kw/${model}/${method}`, {
        data: { jsonrpc: "2.0", method: "call", params: { model, method, args, kwargs } },
        timeout: 180000,
    });
    const { result, error } = await response.json();
    if (error) throw new Error(`${model}.${method}: ${error.data.message}`);
    return result;
}

async function settled(page) {
    await page.waitForLoadState("networkidle", { timeout: 2000 }).catch(() => {});
    await page.waitForTimeout(250);
}

async function open(page, url) {
    await page.goto(`${URL}/odoo/${url}`);
    await page.waitForSelector(".o_action_manager > *, .modal", { timeout: 30000 });
    await settled(page);
}

function file(name, content) {
    const where = path.join(files, name);
    fs.writeFileSync(where, content);
    return where;
}

// The text of the message on the screen, that is closed again. An error that is shown in
// words is an answer, not a defect.
async function message(page) {
    const dialog = page.locator(".modal:has(.o_error_dialog), .o_error_dialog, .modal.o_technical_modal").last();
    await dialog.waitFor({ timeout: 15000 });
    const text = await dialog.innerText();
    check(!/Traceback|RPC_ERROR|Odoo Server Error|Oops/.test(text), `not in words: ${text.slice(0, 300)}`);
    page.errors = page.errors.filter((e) => !/UserError|ValidationError|RedirectWarning|AccessError/.test(e));
    return text;
}

async function scenario(id, name, run) {
    if (ONLY && !new RegExp(ONLY).test(id)) return;
    const start = Date.now();
    let error;
    try {
        await run();
    } catch (e) {
        error = String(e.message || e).split("\n").slice(0, 4).join(" ").slice(0, 500);
    }
    results.push({ id, error });
    const seconds = ((Date.now() - start) / 1000).toFixed(1);
    console.log(`${error ? "FAIL" : "PASS"} ${id} ${name} (${seconds}s)${error ? `\n     ${error}` : ""}`);
}

// Runs on a page of its own user or the given one, that may end without errors only.
function on(page, run) {
    return async () => {
        page.errors = [];
        try {
            await run(page);
            check(!page.errors.length, `errors: ${[...new Set(page.errors)].join(" | ")}`);
        } catch (e) {
            if (shots) await page.screenshot({ path: path.join(shots, `fail_${results.length}.png`) });
            throw e;
        }
    };
}

async function done() {
    await browser?.close();
    fs.rmSync(files, { recursive: true, force: true });
    const failed = results.filter((r) => r.error);
    console.log(`${results.length - failed.length} passed, ${failed.length} failed`);
    process.exit(failed.length || !results.length ? 1 : 0);
}

module.exports = { URL, call, check, done, equal, file, message, on, open, scenario, settled, signIn };
