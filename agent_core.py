"""JAMIL Web Agent core: a small browser agent for JAMIL AI.
Runs free on a Hugging Face Docker Space (CPU). A real headless Chromium (Playwright) is driven
step by step by a free AI model (Cloudflare Workers AI, backup Cohere). It can search, open pages,
click, type and read, then answer. It never pays, never enters passwords or card numbers."""
import os, json, re, time, base64, asyncio, urllib.request, urllib.parse
from playwright.async_api import async_playwright

APP_ORIGIN = os.environ.get("APP_ORIGIN", "https://jamilshirzad.pythonanywhere.com")
CF_ACCOUNT = os.environ.get("CF_ACCOUNT", "")
CF_TOKEN = os.environ.get("CF_TOKEN", "")
COHERE_KEY = os.environ.get("COHERE_KEY", "")
MAX_STEPS = int(os.environ.get("MAX_STEPS", "12"))
DAILY = int(os.environ.get("AGENT_DAILY", "5"))          # tasks per user per day (free AI quota is small)
LLMS = []
if CF_TOKEN and CF_ACCOUNT:
    for m in ["@cf/openai/gpt-oss-120b", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"]:
        LLMS.append((f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/v1/chat/completions", CF_TOKEN, m))
if COHERE_KEY:
    LLMS.append(("https://api.cohere.ai/compatibility/v1/chat/completions", COHERE_KEY, "command-a-03-2025"))

BLOCK_WORDS = ("password", "card number", "cvv", "credit card", "bank login", "پاسورډ", "رمز")

SYSTEM = """You are JAMIL Web Agent. You control a real web browser to finish the user's task.
Each turn you get the current page (URL, title, text, and numbered elements like [3] link "News").
Reply with exactly ONE JSON object for the NEXT single action only, then stop. You will see the result before choosing the following action. No other text:
{"thought": "short reason", "action": "search|goto|click|type|scroll|back|answer", "n": <element number>, "text": "...", "url": "..."}
- search: text = what to search on the web
- goto: url = full https address
- click: n = element number
- type: n = input number, text = what to type (it presses Enter after)
- scroll: scroll down to see more
- back: go back
- answer: text = the final answer for the user, with the facts you read and the page addresses you used.
Rules: Use only facts you read in the page TEXT; never invent or use memory for facts. If pages fail to load, say you could not find it. Never enter passwords, card numbers or personal data, never pay, buy, sign up or post anything; if the task needs that, answer and explain the user must do that step himself. Finish in as few steps as you can.
Write the final answer in this language: {lang}. If that is Pashto, write correct standard Afghan Pashto."""

def llm(messages):
    last = "no AI configured"
    for url, key, model in LLMS:
        req = urllib.request.Request(url, data=json.dumps({"model": model, "messages": messages, "max_tokens": 900, "temperature": 0.2}).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            out = json.loads(urllib.request.urlopen(req, timeout=90).read())
            t = (out["choices"][0]["message"].get("content") or "").strip()
            if t: return t
        except Exception as e:
            last = str(e)[:120]
    raise RuntimeError("AI unavailable: " + last)

def parse(t):
    """Take the FIRST JSON action only (some models write several)."""
    dec = json.JSONDecoder(); i = t.find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(t[i:])
            if isinstance(obj, dict) and obj.get("action"): return obj
        except Exception: pass
        i = t.find("{", i + 1)
    return None

def _unused_check_user(token):
    """The JAMIL AI app vouches for its signed-in users."""
    try:
        req = urllib.request.Request(APP_ORIGIN + "/api/me", data=b"{}", headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        me = json.loads(urllib.request.urlopen(req, timeout=20).read())
        return me.get("username")
    except Exception:
        return None

JS_ELEMENTS = """() => {
  const out = []; let i = 0;
  for (const el of document.querySelectorAll('a[href], button, input:not([type=hidden]), textarea, select, [role=button]')) {
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > innerHeight * 3) continue;
    const label = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || el.name || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
    if (!label && el.tagName != 'INPUT' && el.tagName != 'TEXTAREA') continue;
    el.setAttribute('data-jn', i); out.push(`[${i}] ${el.tagName.toLowerCase()}${el.type ? ':' + el.type : ''} "${label}"`); i++;
    if (i >= 60) break;
  } return out.join('\\n');
}"""

async def observe(page):
    try: text = (await page.inner_text("body"))[:3500]
    except Exception: text = ""
    try: els = await page.evaluate(JS_ELEMENTS)
    except Exception: els = ""
    text = re.sub(r"\n\s*\n+", "\n", text)
    title = await page.title()
    return "URL: " + page.url + "\nTITLE: " + title + "\nTEXT:\n" + text + "\nELEMENTS:\n" + els

async def run_task(task, lang):
    steps = []
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--no-sandbox"])
        page = await b.new_page(locale="en-US", viewport={"width": 1100, "height": 900})
        page.set_default_timeout(20000)
        msgs = [{"role": "system", "content": SYSTEM.replace("{lang}", lang)}, {"role": "user", "content": "TASK: " + task + "\nThe browser is empty. Start."}]
        answer = None
        for _ in range(MAX_STEPS):
            a = None
            for _try in range(3):
                raw = await asyncio.to_thread(llm, msgs)
                a = parse(raw)
                if a: break
                msgs = msgs + [{"role": "assistant", "content": raw[:300]}, {"role": "user", "content": 'Format error. Reply ONLY with one JSON object like {"thought":"...","action":"goto","url":"https://..."}'}]
            if not a: a = {"action": "answer", "text": raw}
            act = a.get("action"); steps.append({"action": act, "thought": a.get("thought", "")[:200], "n": a.get("n"), "text": (a.get("text") or a.get("url") or "")[:200]})
            msgs.append({"role": "assistant", "content": json.dumps(a, ensure_ascii=False)})
            if act == "answer": answer = a.get("text", ""); break
            try:
                if act == "search": await page.goto("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(a.get("text", "")), wait_until="domcontentloaded")
                elif act == "goto":
                    u = a.get("url", "")
                    if not u.startswith(("http://", "https://")): raise ValueError("bad url")
                    await page.goto(u, wait_until="domcontentloaded")
                elif act == "click": await page.click(f"[data-jn='{int(a.get('n'))}']"); await page.wait_for_load_state("domcontentloaded")
                elif act == "type":
                    t = a.get("text", "")
                    if any(w in t.lower() for w in BLOCK_WORDS): raise ValueError("refused: no private data")
                    sel = f"[data-jn='{int(a.get('n'))}']"; await page.fill(sel, t); await page.press(sel, "Enter"); await page.wait_for_load_state("domcontentloaded")
                elif act == "scroll": await page.mouse.wheel(0, 1600)
                elif act == "back": await page.go_back()
                await page.wait_for_timeout(800)
                obs = await observe(page)
            except Exception as e:
                obs = f"ERROR: {str(e)[:200]}\n" + await observe(page)
            if os.environ.get("AGENT_DEBUG"): print("OBS>>", obs[:600])
            msgs.append({"role": "user", "content": obs})
            if len(msgs) > 9: msgs = msgs[:2] + msgs[-7:]   # keep the prompt small
        if answer is None:
            msgs.append({"role": "user", "content": "Step limit reached. Reply now with action answer. Use ONLY facts you actually read in the page TEXT above. If the pages did not load or you did not read the fact, say clearly that you could not find it. Never guess numbers."})
            raw = await asyncio.to_thread(llm, msgs); answer = (parse(raw) or {"text": raw}).get("text", "")
        try: shot = "data:image/jpeg;base64," + base64.b64encode(await page.screenshot(type="jpeg", quality=55, timeout=10000)).decode()
        except Exception: shot = ""
        url = page.url
        await b.close()
    return {"answer": answer, "steps": steps, "screenshot": shot, "last_url": url}

