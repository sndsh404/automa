"""Opt-in public form checks. No production backend, saved profile or submission."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parent
SCRIPT = (ROOT.parents[1] / "extension/content.js").read_text(encoding="utf8")
PROFILE = {"first": "Synthetic", "last": "Tester", "name": "Synthetic Tester",
           "email": "automa-check@example.invalid", "screening": "Yes"}
HOSTS = {"Greenhouse": "job-boards.greenhouse.io", "Lever": "jobs.lever.co",
         "Ashby": "jobs.ashbyhq.com", "Workday": "myworkdayjobs.com", "iCIMS": "icims.com"}

GUARD = """() => {
  window.submitAttempts = 0;
  const stop = e => { window.submitAttempts++; e?.preventDefault?.(); e?.stopImmediatePropagation?.(); };
  window.addEventListener('submit', stop, true);
  HTMLFormElement.prototype.submit = HTMLFormElement.prototype.requestSubmit = () => stop();
  window.addEventListener('click', e => {
    if (e.target.closest('button[type=submit],input[type=submit],input[type=image],form button:not([type])')) stop(e);
  }, true);
  window.changes = 0;
  new MutationObserver(() => window.changes++).observe(document, {childList:true, subtree:true, attributes:true});
}"""

def launch(pw):
    for channel in [None, "chrome", "msedge"]:
        try:
            return pw.chromium.launch(channel=channel, args=["--disable-background-networking"])
        except Error:
            if channel == "msedge":
                raise


def exercise(page):
    # The page is offline before the bridge, synthetic data or any input events exist.
    page.evaluate(GUARD)
    page.evaluate("""() => {
      window.chrome = window.chrome || {};
      window.chrome.runtime = {onMessage:{addListener:fn=>window.automaReceive=fn}};
    }""")
    page.evaluate(SCRIPT)

    def send(cmd, **data):
        return page.evaluate("""m => new Promise((resolve,reject) => {
            setTimeout(()=>reject(Error('bridge timeout')),12000);
            window.automaReceive(m,null,resolve);
        })""", {"cmd": cmd, **data})

    fields = send("scan")["fields"]
    plan = page.evaluate(r"""fields => {
      const plan = {protected:[], ordinary:[], uploads:[]};
      for (const f of fields) {
        const el = document.querySelector('[data-automa="'+f.ref+'"]');
        if (!el || el.disabled || el.readOnly) continue;
        const label = f.label.trim().replace(/[*:]+$/,'').trim();
        if (f.type === 'file' && el.required && !el.files.length) plan.uploads.push(f.ref);
        if (/relocat|sponsor|work authori[sz]/i.test(label) && !f.value) {
          if (el.tagName === 'SELECT') {
            const no = [...el.options].find(o=>o.text.trim().toLowerCase()==='no' && !o.disabled);
            if (!no || !no.value) continue;
            el.selectedIndex = no.index;
          } else if (el.type === 'radio') {
            const opts = [...document.querySelectorAll('[data-automa-opt="'+f.ref+'"]')];
            const no = opts[f.options.findIndex(o=>o.trim().toLowerCase()==='no')];
            if (!no || no.disabled) continue;
            no.checked = true;
          } else continue;
          plan.protected.push(f.ref);
        } else if (['text','email'].includes(f.type) && !f.value && !f.role) {
          const key = {'first name':'first','last name':'last','full name':'name','name':'name',
                       'email':'email','email address':'email'}[label.toLowerCase()];
          if (typeof key === 'string') plan.ordinary.push([f.ref,key]);
        }
      }
      return plan;
    }""", fields)
    values = {ref: PROFILE[key] for ref, key in plan["ordinary"]}
    values.update({ref: PROFILE["screening"] for ref in plan["protected"]})
    if not plan["ordinary"]:
        return {"status": "BLOCKED", "reason": "No supported blank identity field"}
    before = {f["ref"]: f["value"] for f in send("scan")["fields"]}
    if any(before.get(ref, "").lower() != "no" for ref in plan["protected"]):
        return {"status": "BLOCKED", "reason": "Could not establish initial screening selection"}
    send("fill", values=values, kinds={})
    page.wait_for_timeout(800)
    issues = {i["ref"] for i in send("audit")["issues"]}
    after = {f["ref"]: f["value"] for f in send("scan")["fields"]}
    errors = []
    if any(after.get(ref) != PROFILE[key] for ref, key in plan["ordinary"]):
        errors.append("synthetic field missing or changed")
    if any(after.get(ref, "").lower() != "no" for ref in plan["protected"]):
        errors.append("screening answer changed or disappeared")
    if not set(plan["uploads"]).issubset(issues):
        errors.append("missing required upload undetected")
    if page.evaluate("window.submitAttempts !== 0"):
        errors.append("submit attempted or page replaced")
    status = "FAIL" if errors else "PASS" if plan["protected"] else "BLOCKED"
    return {"status": status, "reason": ", ".join(errors) or ("checked" if plan["protected"]
            else "No supported screening pair"), "identity": len(plan["ordinary"]),
            "protected": len(plan["protected"]), "uploads": len(plan["uploads"]),
            "mutations": page.evaluate("window.changes")}


def check(browser, target, screenshot=None, fixture=None):
    url = target["url"]
    host = urlsplit(url).hostname or ""
    domain = HOSTS[target["platform"]]
    if urlsplit(url).scheme != "https" or not (host == domain or host.endswith("." + domain)):
        raise ValueError("Unexpected target host")
    ctx = browser.new_context(service_workers="block", accept_downloads=False)
    frozen = False
    phase = "load"
    try:
        def intercept(route):
            req = route.request
            if frozen or req.method != "GET":
                return route.abort()
            if fixture is not None:
                return route.fulfill(body=fixture, content_type="text/html") if req.url == url else route.abort()
            if urlsplit(req.url).hostname != host or req.resource_type not in ("document", "stylesheet", "script", "xhr", "fetch"):
                return route.abort()
            return route.continue_()

        ctx.route("**/*", intercept)
        ctx.route_web_socket("**/*", lambda ws: ws.close())
        page = ctx.new_page()
        page.set_default_timeout(4000)
        response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if not response or not response.ok:
            return {"status": "BLOCKED", "reason": f"HTTP {response.status if response else 'unknown'}"}
        page.wait_for_timeout(0 if fixture is not None else 1500)
        frozen = True
        ctx.set_offline(True)
        if urlsplit(page.url).hostname != host or page.locator(
                'input[type=password]:visible,input[autocomplete=one-time-code]:visible,iframe[src*="captcha"]:visible').count():
            return {"status": "BLOCKED", "reason": "Login, verification or external redirect"}
        if not page.locator("input:visible,select:visible,textarea:visible").count():
            return {"status": "BLOCKED", "reason": "No accessible form controls"}
        phase = "exercise"
        result = exercise(page)
        if screenshot:
            page.screenshot(path=str(screenshot), timeout=4000)
        return result
    except Error as exc:
        return {"status": "BLOCKED" if phase == "load" else "FAIL",
                "reason": str(exc).splitlines()[0].split(" at https:")[0][:100]}
    finally:
        ctx.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    targets = json.loads((ROOT / "targets.json").read_text(encoding="utf-8-sig"))
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    rows = []
    with sync_playwright() as pw:
        browser = launch(pw)
        for i, target in enumerate(targets, 1):
            result = check(browser, target, out / f"{i}.png" if args.screenshots else None)
            print(i, target["platform"], result["status"], result["reason"], flush=True)
            rows.append({**target, **result})
            (out / "report.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
        browser.close()
    return 1 if any(r["status"] == "FAIL" for r in rows) else 2 if any(r["status"] == "BLOCKED" for r in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
