"""Browser tools for Otto, built on Playwright (headless Chromium).

Tools: browser_open, browser_read, browser_click, browser_type,
browser_screenshot, browser_close — plus browser_submit, the ONLY way
to submit anything.

The brakes, mirroring the rest of Otto:
- Reading and navigating are free actions.
- browser_submit is approval-gated exactly like send_message and
  delete_file (it is in tools.APPROVAL_TOOLS; agent.py pauses at the
  gate, timeout = denial, background runs are denied by Pulse).
- browser_click REFUSES submit-style targets (submit buttons, and any
  control labelled send/buy/pay/delete/confirm/...). There is no way
  to submit through the free tools: no form fills press Enter, and
  browser_click will not touch a submit control. The only path to a
  submission runs through the approval gate.
- Out of scope by design: the user's own logged-in Chrome and any real
  account session. This drives a fresh, empty browser profile.

Playwright is an optional dependency: if it is not installed, the
tools are simply not registered (see register()).
"""
import os
import re
import threading
from web_safety import clean_url,page_problem,clean_error
from datetime import datetime

from runtime_paths import data_root
ROOT = str(data_root())
SHOTS_DIR = os.path.join(ROOT, "browser-shots")

# Labels that make a control a submission, whatever its markup says.
SUBMIT_WORDS = ("submit", "send", "buy", "pay", "purchase", "checkout",
                "delete", "remove", "confirm", "place order", "subscribe",
                "sign up", "log in", "sign in", "post")

_ELEMENT_INFO_JS = """el => ({
  tag: (el.tagName || '').toLowerCase(),
  type: (el.getAttribute && (el.getAttribute('type') || '')).toLowerCase(),
  text: ((el.innerText || '') + ' ' + (el.value || '')).trim(),
  hasForm: !!el.form
})"""


def classify_submit(tag, type_attr, text, has_form):
    """True if activating this element would submit something.
    Pure function — the gate logic the unit tests pin down."""
    kind = (type_attr or "").lower()
    if kind in ("submit", "image"):
        return True
    if (tag or "").lower() == "button" and kind in ("", "submit") and has_form:
        return True  # a <button> with no type submits its form by default
    label = (text or "").strip().lower()
    return any(word in label for word in SUBMIT_WORDS)


class BrowserSession:
    """One lazily-launched Chromium and its single page."""

    def __init__(self):
        self._pw = None
        self._browser = None
        self._page = None
        self._lock = threading.RLock()

    # -- plumbing --------------------------------------------------------------
    def _ensure_page(self):
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright
        try:
            self._pw = sync_playwright().start()
            headless = os.environ.get("OTTO_BROWSER_HEADLESS", "1") != "0"
            self._browser = self._pw.chromium.launch(
                headless=headless, args=["--no-sandbox"])
        except Exception as e:
            self.close()
            raise RuntimeError("browser unavailable: %s"
                               % str(e).split("\n")[0][:200])
        self._page = self._browser.new_page()
        return self._page

    def close(self):
        with self._lock:
            try:
                if self._browser is not None:
                    self._browser.close()
                if self._pw is not None:
                    self._pw.stop()
            finally:
                self._pw = self._browser = self._page = None
        return {"ok": True, "closed": True}

    # -- element helpers ---------------------------------------------------------
    def _locator(self, page, selector, text):
        if selector:
            return page.locator(selector).first
        if text:
            return page.get_by_text(text, exact=False).first
        return None

    def _element_info(self, locator):
        handle = locator.element_handle(timeout=5000)
        if handle is None:
            return None
        return handle.evaluate(_ELEMENT_INFO_JS)

    # -- tools -------------------------------------------------------------------
    def open(self, url):
        with self._lock:
            page = self._ensure_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            title=page.title()
            problem=page_problem(page.url,title)
            return problem or {"ok": True, "url": clean_url(page.url), "title": title,'browser_mode':'isolated background session; not the user’s visible browser'}

    def read(self, selector=None, start_offset=0, max_chars=4000):
        with self._lock:
            page = self._ensure_page()
            start=max(0,int(start_offset));limit=max(200,min(6000,int(max_chars)))
            target=selector or 'body'
            if not isinstance(target,str) or len(target)>300:return {'ok':False,'error':'Use a short CSS selector.'}
            text = page.inner_text(target)
            problem=page_problem(page.url,page.title(),text)
            if problem:return problem
            end=min(len(text),start+limit)
            return {'ok':True,'url':clean_url(page.url),'title':page.title(),
                    'selector':target,'start_offset':start,'total_chars':len(text),
                    'next_offset':end if end<len(text) else None,'truncated':end<len(text),
                    'content':text[start:end]}

    def click(self, selector=None, text=None):
        with self._lock:
            page = self._ensure_page()
            locator = self._locator(page, selector, text)
            if locator is None:
                return {"ok": False,
                        "error": "give a selector or visible text"}
            try:
                info = self._element_info(locator)
            except Exception as e:
                return {"ok": False, "error": "element not found: %s" % e}
            if info and classify_submit(info.get("tag"), info.get("type"),
                                         info.get("text"),
                                         info.get("hasForm")):
                return {"ok": False, "refused": True, "error":
                        "SUBMIT_GATED: that control submits something "
                        "(%s). browser_click will not activate it. If the "
                        "submission is intended, call browser_submit — it "
                        "pauses for Matthew's approval."
                        % (info.get("text") or info.get("type") or "submit")}
            locator.click(timeout=10000)
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            return {"ok": True, "url": clean_url(page.url), "title": page.title()}

    def type_text(self, selector=None, text=None, value=None):
        """Fill a field. Never presses Enter: filling cannot submit."""
        with self._lock:
            page = self._ensure_page()
            locator = self._locator(page, selector, text)
            if locator is None:
                return {"ok": False,
                        "error": "give a selector for the field"}
            locator.fill("" if value is None else str(value),
                         timeout=10000)
            return {"ok": True, "filled": selector or text}

    def submit(self, selector=None, text=None, description=None):
        """Activate a submit control or submit the first form. This is
        only ever reached after the approval gate said yes."""
        with self._lock:
            page = self._ensure_page()
            locator = self._locator(page, selector, text)
            if locator is not None:
                locator.click(timeout=10000)
            else:
                sent = page.evaluate(
                    "() => { const f = document.querySelector('form');"
                    " if (f) { f.requestSubmit(); return true; }"
                    " return false; }")
                if not sent:
                    return {"ok": False,
                            "error": "no form found on this page"}
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            return {"ok": True, "submitted": description or selector
                    or text or "form", "url": clean_url(page.url),
                    "title": page.title()}

    def screenshot(self):
        with self._lock:
            page = self._ensure_page()
            os.makedirs(SHOTS_DIR, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = os.path.join(SHOTS_DIR, "shot-%s.png" % stamp)
            page.screenshot(path=path)
            return {"ok": True, "path": path, "url": clean_url(page.url)}


_SESSION = BrowserSession()


def set_session_for_tests(session):
    """Swap the live session (unit tests inject a fake page here)."""
    global _SESSION
    _SESSION = session


def _defs():
    def fn(name, desc, props, required):
        return {"type": "function", "function": {
            "name": name, "description": desc,
            "parameters": {"type": "object", "properties": props,
                           "required": required}}}
    return [
        fn("browser_open", "Open a URL in Otto's isolated background browser for research/form automation, NOT the user's visible browser. Use open_url when the user asks to see a website. Never invent a URL or default to Google for an unresolved 'open it'. Report the page title. Reading and navigating are free "
           "actions.", {"url": {"type": "string"}}, ["url"]),
        fn("browser_read", "Read visible page text. Use a CSS selector for a section, or start_offset=next_offset to read the next page of text. Continue until next_offset is null before claiming a complete page check.", {"selector":{"type":"string"},"start_offset":{"type":"integer"},"max_chars":{"type":"integer"}}, []),
        fn("browser_click", "Click a link or non-submit control on the "
           "current page, by CSS selector or visible text. Submit-style "
           "controls are refused — use browser_submit for those.",
           {"selector": {"type": "string"}, "text": {"type": "string"}},
           []),
        fn("browser_type", "Type into a form field (by CSS selector). "
           "Filling never submits the form.",
           {"selector": {"type": "string"}, "value": {"type": "string"}},
           ["selector", "value"]),
        fn("browser_submit", "Submit the current form or click a "
           "submit-style control. This PAUSES for Matthew's approval "
           "before anything is submitted.",
           {"selector": {"type": "string"}, "text": {"type": "string"},
            "description": {"type": "string",
                            "description": "plain-words summary of what "
                                           "submitting will do"}}, []),
        fn("browser_screenshot", "Save a screenshot of the current "
           "browser page and return its file path.", {}, []),
        fn("browser_close", "Close the browser.", {}, []),
    ]


def browser_executable():
    """Path of the Chromium binary Playwright would launch, or None.
    The library can be installed without the browser binary (they are
    separate downloads); only a present binary makes the tools real."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            path = pw.chromium.executable_path
        return path if path and os.path.exists(path) else None
    except Exception:
        return None


def register():
    """Register the browser tools with tools.py if Playwright AND its
    Chromium binary exist. Returns a status string; absence is not an
    error."""
    try:
        import playwright  # noqa: F401
    except ImportError:
        return "unavailable: playwright is not installed"
    if browser_executable() is None:
        return ("unavailable: chromium binary is not installed "
                "(run: python3 -m playwright install chromium)")
    import tools as toolmod
    handlers = {
        "browser_open": lambda a: _SESSION.open(a["url"]),
        "browser_read": lambda a: _SESSION.read(**{k:a[k] for k in ("selector","start_offset","max_chars") if k in a}),
        "browser_click": lambda a: _SESSION.click(a.get("selector"),
                                                   a.get("text")),
        "browser_type": lambda a: _SESSION.type_text(a.get("selector"),
                                                      a.get("text"),
                                                      a.get("value")),
        "browser_submit": lambda a: _SESSION.submit(a.get("selector"),
                                                     a.get("text"),
                                                     a.get("description")),
        "browser_screenshot": lambda a: _SESSION.screenshot(),
        "browser_close": lambda a: _SESSION.close(),
    }
    for definition in _defs():
        name = definition["function"]["name"]
        handler=handlers[name]
        def safe_handler(args,handler=handler):
            try:return handler(args)
            except Exception as error:return {'ok':False,'error':clean_error(error)}
        toolmod.register_dynamic_tool(definition, safe_handler,
                                      approval=(name == "browser_submit"))
    return "registered (browser launches on first use)"
