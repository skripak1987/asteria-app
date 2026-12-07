# -*- coding: utf-8 -*-
"""
ASTERIA MEDIA MOBILE v1.0 — новини -> AI-вижимка -> пост у Telegram-канал, на Android (Kivy).
Один файл. Без торгівлі, без студії монети, без радіо. Розклад вижимок: кілька разів на добу (за замовчуванням 15:00 і 20:00).
Режим «з підтвердженням»: у вказаний час готується чернетка, публікуєш ти кнопкою «ОПУБЛІКУВАТИ».
Режим «самій»: публікується автоматично. Телефон має бути ввімкнений, застосунок відкритий (екран не гасне,
wake lock увімкнено; для надійності додай застосунок у виняток з оптимізації батареї).
Той самий конфіг-формат і та сама логіка, що в десктопній ASTERIA MEDIA v2.5.
"""
import os, io, re, sys, json, time, threading, random, html as _html
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

try:
    import requests
except Exception:
    requests = None

IS_ANDROID = "ANDROID_ARGUMENT" in os.environ or hasattr(sys, "getandroidapilevel")

def make_banner(*a, **k):                 # картинок-банерів на телефоні немає (потрібен Pillow)
    raise RuntimeError("банер недоступний на телефоні")

VERSION = "1.0"
BASE_DIR = os.getcwd()
CFG_FILE = os.path.join(BASE_DIR, "asteria_media.cfg")
STATE_FILE = os.path.join(BASE_DIR, "asteria_media_state.json")
DRAFT_DIR = os.path.join(BASE_DIR, "asteria_media_drafts")
CACHE_DIR = os.path.join(BASE_DIR, "asteria_media_cache")

APP_VERSION = "1.6"

DEFAULT_CFG = {
    "provider": "anthropic", "ai_key": "", "ai_model": "",
    "tg_token": "", "tg_chat": "",
    "channel_link": "", "channel_label": "📊 Щоденна аналітика та сигнали — приєднуйся",
    "post_time": "15:00, 20:00", "mode": "confirm",          # confirm = чекати твого «Опублікувати»; auto = самі
    "max_news": 80, "hours": 48, "min_chars": 1024, "max_chars": 3000,
    "tone": "тепло, спокійно, з легким оптимізмом, без перебільшень",
    "footer": "Це огляд новин для знайомства з ринком, а не фінансова порада.",
    "with_image": True, "news_image": True,
    "app_link": "https://t.me/Asteriamediaget_bot/asteria", "banner_text": "🌟 Asteria — бектест і розбір монети прямо в Telegram.\n\nПеревір свою стратегію на історії та подивись, як поводиться монета. Тисни кнопку нижче 👇", "banner_btn": "Відкрити Asteria", "banner_image": "https://skripak1987.github.io/asteria-app/asteria_640x360.png",
    "saver_min": 5, "srv_on": True, "srv_port": 8080,                                  # екран спокою (AMOLED): хвилин бездіяльності, 0 = вимкнено
    "fm_idx": 0, "fm_vol": 40, "fm_custom": [],     # радіо: остання станція, гучність, свої станції [[назва, url], …]
}


PROVIDER_DEFAULTS = {
    "anthropic":  {"url": "https://api.anthropic.com/v1/messages", "model": "claude-haiku-4-5-20251001",
                   "label": "Anthropic (Claude Haiku)"},
    "openai":     {"url": "https://api.openai.com/v1/chat/completions", "model": "gpt-4o-mini",
                   "label": "OpenAI (GPT-4o mini)"},
    "gemini":     {"url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                   "model": "gemini-flash-latest", "label": "Google Gemini Flash"},
    "openrouter": {"url": "https://openrouter.ai/api/v1/chat/completions", "model": "google/gemini-flash-1.5",
                   "label": "OpenRouter (будь-яка модель)"},
}

RSS_SOURCES = [
    ("Incrypted", "https://incrypted.com/feed/", "ru"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/?outputType=xml", "en"),
    ("Cointelegraph", "https://cointelegraph.com/rss", "en"),
    ("Bitcoin.com", "https://news.bitcoin.com/feed/", "en"),
    ("CryptoSlate", "https://cryptoslate.com/feed/", "en"),
    ("The Block", "https://www.theblock.co/rss.xml", "en"),
]

def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def _write_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False

def load_cfg():
    c = dict(DEFAULT_CFG)
    c.update(_read_json(CFG_FILE, {}))
    if str(c.get("post_time", "")).strip() == "19:00":      # старе значення за замовчуванням -> нове (15:00 і 20:00)
        c["post_time"] = DEFAULT_CFG["post_time"]
    return c

def save_cfg(c):
    return _write_json(CFG_FILE, c)

def load_state():
    return _read_json(STATE_FILE, {})

def save_state(s):
    return _write_json(STATE_FILE, s)

# ══════════════════════════════════════════════════════════
#  AI (один канал для всього)
# ══════════════════════════════════════════════════════════
def _ai_once(cfg, prompt, max_tokens, system, model):
    """Один запит до AI. Повертає (текст, помилка, http-код)."""
    key, provider = cfg.get("ai_key", ""), cfg.get("provider", "anthropic")
    pd = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["anthropic"])
    if not key:
        return "", "не заданий API-ключ AI (вкладка «Налаштування»)", 0
    try:
        if provider == "anthropic":
            body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
            if system:
                body["system"] = system
            r = requests.post(pd["url"], headers={"Content-Type": "application/json", "x-api-key": key,
                                                   "anthropic-version": "2023-06-01"}, json=body, timeout=90)
            if r.status_code == 200:
                return r.json()["content"][0]["text"].strip(), "", 200
        elif provider == "gemini":
            body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": min(max(max_tokens * 3, 2048), 8192)}}
            if system:
                body["systemInstruction"] = {"parts": [{"text": system}]}
            r = requests.post(pd["url"].format(model=model), params={"key": key},
                              headers={"Content-Type": "application/json"}, json=body, timeout=90)
            if r.status_code == 200:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip(), "", 200
        else:   # openai / openrouter
            msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://asteria-media"
            r = requests.post(pd["url"], headers=headers,
                              json={"model": model, "max_tokens": max_tokens, "messages": msgs}, timeout=90)
            if r.status_code == 200:
                return r.json()["choices"][0]["message"]["content"].strip(), "", 200
        return "", "%s HTTP %s: %s" % (provider, r.status_code, r.text[:260]), r.status_code
    except Exception as ex:
        return "", str(ex)[:160], -1

FALLBACK_MODELS = {
    "gemini": [],      # для Gemini запасні моделі беруться з ListModels (нижче)
    "anthropic": ["claude-haiku-4-5-20251001"],
    "openai": ["gpt-4o-mini"],
    "openrouter": ["google/gemini-flash-1.5"],
}
_MODEL_CACHE = {}

def gemini_flash_models(key):
    """Список доступних текстових flash-моделей Gemini, найновіші першими."""
    c = _MODEL_CACHE.get("g")
    if c and time.time() - c[0] < 3600:
        return c[1]
    out = []
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         params={"key": key, "pageSize": 200}, timeout=20)
        if r.status_code == 200:
            for m in r.json().get("models", []):
                n = m.get("name", "").replace("models/", "")
                if ("flash" not in n or "generateContent" not in m.get("supportedGenerationMethods", [])
                        or re.search(r"image|tts|audio|live|embed|thinking|exp|robotics|computer|vision", n)):
                    continue
                v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
                ver = float(v.group(1)) if v else 0.0
                out.append((ver, 0 if "lite" in n else 1, "preview" in n, n))
            out.sort(key=lambda t: (t[1] != 0, t[2], -t[0]))       # спершу lite (найбільші безкоштовні ліміти), далі найновіші
            out = [t[3] for t in out]
    except Exception:
        out = []
    if out:
        _MODEL_CACHE["g"] = (time.time(), out)
    return out

def ai_complete(cfg, prompt, max_tokens=900, system=""):
    """Повертає (текст, помилка). При перевантаженні (503/429/5xx, обрив мережі)
    чекає й повторює, потім пробує запасні моделі того ж провайдера."""
    provider = cfg.get("provider", "anthropic")
    pd = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["anthropic"])
    main_model = cfg.get("ai_model") or pd["model"]
    errs = []                                    # (код, текст) усіх невдач
    def best_err():
        for code, e in errs:                     # найінформативніша — не «модель не знайдена»
            if code not in (404, 400):
                return e
        return errs[-1][1] if errs else "AI не відповів"
    tried = []
    def run(model, attempts):
        for attempt in range(attempts):
            txt, err, code = _ai_once(cfg, prompt, max_tokens, system, model)
            if txt:
                return txt, "", code
            errs.append((code, err))
            if code in (401, 403, 0):            # ключ — повтор не допоможе
                return "", err, -9
            if code in (400, 404):               # хибна/зникла модель — далі
                return "", err, code
            if attempt + 1 < attempts:
                time.sleep(4)
        return "", "", code
    txt, err, code = run(main_model, 2); tried.append(main_model)
    if txt: return txt, ""
    if code == -9: return "", err
    if provider == "gemini":
        extra = gemini_flash_models(cfg.get("ai_key", ""))
    else:
        extra = FALLBACK_MODELS.get(provider, [])
    for m in [x for x in extra if x not in tried][:3]:
        tried.append(m)
        txt, err, code = run(m, 1)
        if txt: return txt, ""
        if code == -9: return "", err
    return "", best_err() + "  [пробував: %s]" % ", ".join(tried)

# ══════════════════════════════════════════════════════════
#  НОВИНИ (RSS)
# ══════════════════════════════════════════════════════════
def _http_get(url, timeout=10):
    """GET з одним повтором при 429/5xx (ліміти запитів на стороні сайту)."""
    r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
    if r.status_code in (429, 500, 502, 503, 504):
        time.sleep(2.5)
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
    return r

def _rss_image(it, raw_desc=""):
    """Адреса головного фото новини з RSS (media:content / thumbnail / enclosure / <img> в описі)."""
    try:
        for ch in it:
            tag = str(ch.tag).lower()
            u = (ch.get("url") or "").strip()
            if not u.startswith("http"):
                continue
            if tag.endswith("}content") or tag.endswith("}thumbnail"):
                if (ch.get("medium") or "image") == "image" and not (ch.get("type") or "").startswith("video"):
                    return u
            if tag == "enclosure" and (ch.get("type") or "").startswith("image"):
                return u
        m = re.search(r"""<img[^>]+src=["']([^"']+)["']""", raw_desc or "", re.I)
        if m and m.group(1).startswith("http"):
            return _html.unescape(m.group(1))
    except Exception:
        pass
    return ""

def og_image(page_url):
    """Головне фото зі сторінки статті (og:image / twitter:image)."""
    try:
        r = requests.get(page_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return ""
        head = r.text[:200000]
        for pat in (r"""<meta[^>]+(?:property|name)=["']og:image(?::secure_url)?["'][^>]*content=["']([^"']+)["']""",
                    r"""<meta[^>]+content=["']([^"']+)["'][^>]*(?:property|name)=["']og:image["']""",
                    r"""<meta[^>]+(?:property|name)=["']twitter:image["'][^>]*content=["']([^"']+)["']"""):
            m = re.search(pat, head, re.I)
            if m and m.group(1).startswith("http"):
                return _html.unescape(m.group(1))
    except Exception:
        pass
    return ""

def _download_image(url, dest):
    """Завантажує картинку (5 КБ … 6 МБ, лише image/*). Повертає True/False."""
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"}, stream=True)
        ct = (r.headers.get("Content-Type") or "").lower()
        if r.status_code != 200 or not ct.startswith("image/") or "svg" in ct or "gif" in ct:
            return False
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > 6 * 1024 * 1024:
                return False
        if len(data) < 5000:
            return False
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        return True
    except Exception:
        return False

def _src_name(it):
    try:
        host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", it.get("url", "")).split("/")[0])
        return host or it.get("source", "")
    except Exception:
        return it.get("source", "")

def pick_news_image(items, digest_text, used, skip=(), tries=8):
    """Обирає фото до вижимки з новин, схожих на її зміст; не повторює вже використані.
    Повертає dict(path, url, credit) або None."""
    try:                                           # прибираємо старі завантажені фото (> 2 діб)
        for fn in os.listdir(CACHE_DIR):
            fp = os.path.join(CACHE_DIR, fn)
            if fn.startswith("news_") and time.time() - os.path.getmtime(fp) > 172800:
                os.remove(fp)
    except Exception:
        pass
    words = set(w for w in re.findall(r"[\w']{5,}", (digest_text or "").lower()))
    def score(it):
        return sum(1 for w in re.findall(r"[\w']{5,}", (it.get("title_ua") or it.get("title", "")).lower()) if w in words)
    cand = sorted(items[:40], key=lambda it: -score(it))       # стабільне сортування: за рівності — свіжіші першими
    n = 0
    for it in cand:
        if n >= tries:
            break
        url = it.get("img") or ""
        if not url:
            n += 1
            url = og_image(it.get("url", ""))
        if not url or url in used or url in skip:
            continue
        n += 1
        dest = os.path.join(CACHE_DIR, "news_%d.jpg" % int(time.time() * 1000))
        if _download_image(url, dest):
            return {"path": dest, "url": url, "credit": _src_name(it)}
    return None

def fetch_news(cfg, max_items=None):
    """Збирає заголовки з RSS. Свіжі першими, джерела перемішані по черзі. Повертає (items, помилки)."""
    hours = int(cfg.get("hours", 48))
    cap = int(max_items or cfg.get("max_news", 80))
    now = datetime.now(timezone.utc)
    per_source, errors, seen = [], [], set()
    for name, url, lang in RSS_SOURCES:
        got = []
        try:
            r = _http_get(url)
            if r.status_code != 200:
                errors.append("%s: HTTP %s" % (name, r.status_code))
                per_source.append(got)
                continue
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                title = re.sub(r"\s+", " ", (it.findtext("title") or "")).strip()
                if not title:
                    continue
                key = title.lower()
                if key in seen:
                    continue
                ts = None
                try:
                    ts = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(timezone.utc)
                    if (now - ts).total_seconds() > hours * 3600:
                        continue
                except Exception:
                    ts = None
                seen.add(key)
                raw_desc = it.findtext("description") or ""
                img = _rss_image(it, raw_desc)
                desc = re.sub(r"<[^>]+>", "", raw_desc)
                is_ua = lang == "ua" and not re.search(r"[ыэъё]", title.lower())
                got.append({"title": title, "title_ua": title if is_ua else "", "source": name,
                            "lang": lang, "url": (it.findtext("link") or "").strip(), "ts": ts,
                            "desc": _html.unescape(desc).strip()[:200], "img": img})
        except Exception as ex:
            errors.append("%s: %s" % (name, str(ex)[:60]))
        got.sort(key=lambda x: x["ts"] or datetime(1970, 1, 1, tzinfo=timezone.utc), reverse=True)
        per_source.append(got)
    items, i = [], 0
    while len(items) < cap and any(i < len(g) for g in per_source):
        for g in per_source:
            if i < len(g) and len(items) < cap:
                items.append(g[i])
        i += 1
    items.sort(key=lambda x: x["ts"] or datetime(1970, 1, 1, tzinfo=timezone.utc), reverse=True)
    return items, errors

def fetch_article_text(url, limit=6000):
    try:
        r = _http_get(url, timeout=12)
        if r.status_code != 200:
            return ""
        t = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", r.text)
        ps = re.findall(r"(?is)<p[^>]*>(.*?)</p>", t)
        txt = " ".join(_html.unescape(re.sub(r"<[^>]+>", "", p)).strip() for p in ps)
        return re.sub(r"\s+", " ", txt)[:limit]
    except Exception:
        return ""

def summarize_news(cfg, item):
    """Переказ однієї новини простою українською (для панелі читання). Повертає (текст, помилка)."""
    raw = fetch_article_text(item.get("url", ""))
    title = item.get("title_ua") or item["title"]
    if raw:
        prompt = ("Ось текст крипто-новини:\n\n" + raw + "\n\nПерекажи суть простою українською для початківця: 3–6 коротких речень, "
                  "складні слова поясни в дужках. Нічого не вигадуй. Лише текст.")
    else:
        prompt = ("Статтю відкрити не вдалося, є лише заголовок: «" + title + "». Поясни простою українською, про що може йти мова "
                  "(2–3 речення), чесно зазнач, що це здогад за заголовком. Лише текст.")
    t, err = ai_complete(cfg, prompt, max_tokens=700)
    return clean_ai_text(t) if t else "", err

def translate_titles(cfg, items):
    """Переклад англомовних заголовків ОДНИМ запитом (по 40 штук). Змінює items на місці. Повертає помилку або ''."""
    need = [it for it in items if not it.get("title_ua")]
    err_all = ""
    for k in range(0, len(need), 40):
        chunk = need[k:k + 40]
        listing = "\n".join("%d. %s" % (n + 1, it["title"]) for n, it in enumerate(chunk))
        txt, err = ai_complete(cfg, "Переклади заголовки українською, збережи нумерацію, один заголовок на рядок, "
                                    "без пояснень:\n" + listing, max_tokens=2500)
        if err:
            err_all = err
            continue
        for line in txt.splitlines():
            m = re.match(r"\s*(\d+)[.)]\s*(.+)", line)
            if m and 1 <= int(m.group(1)) <= len(chunk):
                chunk[int(m.group(1)) - 1]["title_ua"] = m.group(2).strip()
    return err_all

# ══════════════════════════════════════════════════════════
#  ВИЖИМКА: промпт, перевірка довжини, чистка тексту
# ══════════════════════════════════════════════════════════
def digest_system(cfg):
    return ("Ти — ведуча крипто-каналу «Crypto Asteria Media Hub». Пишеш щоденну вижимку новин для ПОЧАТКІВЦІВ, "
            "які вперше знайомляться з криптою. Правила:\n"
            "1) Пиши простою українською, короткими реченнями, без жаргону. Якщо без терміна не обійтись — "
            "поясни його в дужках одним простим реченням.\n"
            "2) Використовуй ЛИШЕ факти з наданих заголовків. Нічого не вигадуй: ні цифр, ні цитат, ні причин, "
            "яких там немає. Якщо новина лише натякає на щось — так і скажи.\n"
            "3) Ніяких порад купувати чи продавати, жодних обіцянок прибутку, жодних гарантованих прогнозів ціни.\n"
            "4) Тон: " + cfg.get("tone", "") + ".\n"
            "5) Формат: перший рядок — короткий заголовок вижимки (до 80 символів, без слів «Radio» чи «радіо») з 1–2 доречними емодзі на початку; "
            "далі 5–8 пунктів, кожен починається з тематичного емодзі та **жирної назви теми**, потім 1–2 прості "
            "речення, у яких ще 1–2 доречні емодзі за змістом (📈 📉 🪙 🏦 ⚡ 🔥 🌍 🔒 🚀 💬 тощо, без повторів підряд); "
            "наприкінці блок «💡 Простими словами» на 2–3 речення: що з цього варто запам'ятати новачку.\n"
            "5а) Емодзі щедро, але зі смаком: живий дружній вигляд, без стін із однакових значків; "
            "не став емодзі після кожного слова.\n"
            "6) Без markdown-заголовків (#), без списків із дефісами, жирний шрифт лише у вигляді **текст**.\n"
            "Відповідай лише текстом вижимки.")

def digest_prompt(items, lo, hi, today=None):
    d = today or datetime.now().strftime("%d.%m.%Y")
    lines = ["%d. [%s] %s" % (n + 1, it["source"], it.get("title_ua") or it["title"]) for n, it in enumerate(items)]
    return ("Дата: %s. Ось %d заголовків крипто-новин за останню добу:\n\n%s\n\n"
            "Склади вижимку. Довжина вижимки — від %d до %d символів, цілься приблизно в %d."
            % (d, len(items), "\n".join(lines), lo, hi, int(lo + (hi - lo) * 0.45)))

def clean_ai_text(t):
    t = re.sub(r"^```[a-zA-Z]*\s*|```\s*$", "", t.strip())
    t = re.sub(r"(?m)^#{1,6}\s*", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()

def compose_post(body, cfg):
    """Додає підпис (дисклеймер і посилання на канал), якщо задані."""
    parts = [body.strip()]
    if cfg.get("footer", "").strip():
        parts.append(cfg["footer"].strip())
    if cfg.get("channel_link", "").strip():
        parts.append((cfg.get("channel_label", "").strip() + " " + cfg["channel_link"].strip()).strip())
    return "\n\n".join(parts)

def trim_to(text, limit):
    """Обрізає по межі абзацу/речення, не посеред слова."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("\n\n", "\n", ". ", "! ", "? "):
        i = cut.rfind(sep)
        if i > limit * 0.6:
            return cut[:i + (0 if sep.startswith("\n") else 1)].rstrip()
    return cut.rsplit(" ", 1)[0].rstrip()

def build_digest(cfg, items):
    """Вижимка з заголовків. Повертає (текст_поста, попередження, помилка). Текст = вижимка + підпис, у межах min..max."""
    lo, hi = int(cfg["min_chars"]), int(cfg["max_chars"])
    if not items:
        return "", "", "немає новин для вижимки"
    items = items[:int(cfg.get("max_news", 80))]
    foot = len(compose_post("", cfg)) + 2
    body_lo, body_hi = max(200, lo - foot), hi - foot
    txt, err = ai_complete(cfg, digest_prompt(items, body_lo, body_hi), max_tokens=3500, system=digest_system(cfg))
    if err:
        return "", "", err
    body, warn = clean_ai_text(txt), ""
    for attempt in range(2):
        n = len(body)
        if body_lo <= n <= body_hi:
            break
        fix = ("Скороти вижимку до %d символів, збережи структуру і простоту." % int(body_hi * 0.92) if n > body_hi
               else "Розшир вижимку до %d символів: додай пояснень простими словами, нових фактів не вигадуй."
                    % int(body_lo * 1.15))
        t2, e2 = ai_complete(cfg, "Ось твоя вижимка:\n\n" + body + "\n\n" + fix + " Відповідай лише текстом.",
                             max_tokens=3500, system=digest_system(cfg))
        if e2 or not t2.strip():
            break
        body = clean_ai_text(t2)
    if len(body) > body_hi:
        body = trim_to(body, body_hi)
        warn = "текст довелося обрізати по межі абзацу, перевір кінець"
    elif len(body) < body_lo:
        warn = "вижимка коротша за %d символів — можна дописати вручну" % lo
    return compose_post(body, cfg), warn, ""

def own_post_ai(cfg, idea):
    """«AI, допоможи»: з твоєї ідеї робить короткий пост простою мовою."""
    sysm = ("Ти пишеш пости для Telegram-каналу про крипту для початківців. Проста українська, короткі речення, "
            "терміни пояснюй у дужках. Тон: " + cfg.get("tone", "") + ". Не вигадуй фактів, яких нема в ідеї. "
            "Без порад купувати чи продавати. Жирний шрифт лише як **текст**. 400–900 символів. Лише текст поста.")
    txt, err = ai_complete(cfg, "Ідея поста: " + idea, max_tokens=1200, system=sysm)
    return (clean_ai_text(txt) if txt else ""), err

# ══════════════════════════════════════════════════════════
#  TELEGRAM
# ══════════════════════════════════════════════════════════
def to_tg_html(text):
    """Екранує спецсимволи (інакше Telegram дає помилку 400) і перетворює **жирне** в <b>."""
    t = _html.escape(text, quote=False)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t, flags=re.S)

def plain_len(text):
    return len(re.sub(r"\*\*", "", text))

def first_line(text):
    for ln in text.splitlines():
        ln = re.sub(r"\*\*", "", ln).strip()
        if ln:
            return ln
    return ""

def banner_title(text, limit=90):
    ln = re.sub(r"[^\w\s.,:;!?()\-–—%$€'\"«»/+№]", "", first_line(text), flags=re.U).strip()
    ln = re.sub(r"\s+", " ", ln)
    return ln if len(ln) <= limit else trim_to(ln, limit)

def check_bot(token):
    try:
        r = requests.get("https://api.telegram.org/bot%s/getMe" % token, timeout=10).json()
        return (True, "@" + r["result"]["username"]) if r.get("ok") else (False, r.get("description", "помилка"))
    except Exception as ex:
        return False, str(ex)[:80]

LAST_MID = {"id": None}

def _mid(j):
    try:
        return j["result"]["message_id"]
    except Exception:
        return None

def send_post(cfg, text, image_path=None, credit="", image_url=""):
    """Публікує в канал ОДНИМ постом із картинкою:
    1) текст ≤ 1024 → фото з підписом-текстом;
    2) довший → одне повідомлення, де картинка стоїть над текстом (попередній перегляд посилання на фото);
    3) якщо Telegram це не прийняв → фото окремо, потім текст. Без картинки → просто текст.
    Повертає (ok, повідомлення)."""
    token, chat = cfg.get("tg_token", ""), cfg.get("tg_chat", "")
    if not token or not chat:
        return False, "потрібні токен бота та ID каналу (вкладка «Налаштування»)"
    text = text.strip()
    if not text:
        return False, "порожній текст"
    base = "https://api.telegram.org/bot%s/" % token
    cr_plain = ("📷 Фото: " + credit) if credit else ""
    full = text + ("\n\n" + cr_plain if cr_plain else "")
    html = to_tg_html(full)
    note = ""
    def fatal(d):
        return any(x in d for x in ("not a member", "chat not found", "Forbidden", "Unauthorized", "kicked"))
    try:
        has_img = bool(image_path) and os.path.exists(image_path)
        if has_img and plain_len(full) <= 1024:                       # 1) фото + текст у підписі
            with open(image_path, "rb") as f:
                r = requests.post(base + "sendPhoto", data={"chat_id": chat, "caption": html, "parse_mode": "HTML"},
                                  files={"photo": f}, timeout=40)
            j = r.json()
            if j.get("ok"):
                LAST_MID["id"] = _mid(j)
                return True, "опубліковано"
            if fatal(j.get("description", "")):
                return False, j.get("description", "")[:90]
            note = " (без фото: %s)" % j.get("description", "")[:50]
        elif image_url:                                              # 2) один пост: фото над текстом
            r = requests.post(base + "sendMessage", json={
                "chat_id": chat, "text": html[:4096], "parse_mode": "HTML",
                "link_preview_options": {"url": image_url, "show_above_text": True, "prefer_large_media": True}},
                timeout=25)
            j = r.json()
            if j.get("ok"):
                LAST_MID["id"] = _mid(j)
                return True, "опубліковано (фото над текстом)"
            if fatal(j.get("description", "")):
                return False, j.get("description", "")[:90]
        if has_img and not note:                                      # 3) запасний варіант: фото окремо
            with open(image_path, "rb") as f:
                r0 = requests.post(base + "sendPhoto", data={"chat_id": chat, "caption": to_tg_html(cr_plain), "parse_mode": "HTML"},
                                   files={"photo": f}, timeout=40)
            j0 = r0.json()
            if not j0.get("ok"):
                d0 = j0.get("description", "помилка фото")
                if fatal(d0):
                    return False, d0[:90]
                note = " (без фото: %s)" % d0[:50]
            else:
                note = " (фото окремим повідомленням)"
        r = requests.post(base + "sendMessage", json={"chat_id": chat, "text": to_tg_html(text if has_img or image_url else full)[:4096],
                                                       "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=20)
        j = r.json()
        if j.get("ok"):
            LAST_MID["id"] = _mid(j)
        return (True, "опубліковано" + note) if j.get("ok") else (False, j.get("description", "помилка")[:90])
    except Exception as ex:
        return False, str(ex)[:90]

def pin_message(cfg, mid, silent=True):
    """Закріплює повідомлення в каналі (тихо, без сповіщень). Повертає (ok, повідомлення)."""
    token, chat = cfg.get("tg_token", ""), cfg.get("tg_chat", "")
    if not (token and chat and mid):
        return False, "немає токена, каналу або повідомлення"
    try:
        r = requests.post("https://api.telegram.org/bot%s/pinChatMessage" % token,
                          json={"chat_id": chat, "message_id": int(mid), "disable_notification": bool(silent)}, timeout=20).json()
        if r.get("ok"):
            return True, "закріплено"
        d = r.get("description", "помилка")
        if "not enough rights" in d or "CHAT_ADMIN_REQUIRED" in d or "rights" in d:
            d += " — у правах адміністратора бота увімкни «Редагувати повідомлення»"
        return False, d[:140]
    except Exception as ex:
        return False, str(ex)[:90]

def post_banner(cfg, pin=True):
    """Банер Mini App: текст + кнопка-посилання; за потреби тихо закріплюється. Повертає (ok, повідомлення, message_id)."""
    token, chat = cfg.get("tg_token", ""), cfg.get("tg_chat", "")
    link = (cfg.get("app_link") or "").strip()
    if not (token and chat):
        return False, "потрібні токен бота та ID каналу", None
    if not link.startswith("http"):
        return False, "впиши посилання на Mini App (https://t.me/…) у «Налаштуваннях»", None
    txt = (cfg.get("banner_text") or "").strip() or "Asteria"
    kb = {"inline_keyboard": [[{"text": (cfg.get("banner_btn") or "Відкрити Asteria")[:40], "url": link}]]}
    img = (cfg.get("banner_image") or "").strip()
    try:
        r = None
        if img.startswith("http") and len(txt) <= 1024:
            r = requests.post("https://api.telegram.org/bot%s/sendPhoto" % token, json={
                "chat_id": chat, "photo": img, "caption": to_tg_html(txt), "parse_mode": "HTML", "reply_markup": kb},
                timeout=40).json()
            if not r.get("ok"):
                d = r.get("description", "")
                if "not a member" in d or "Forbidden" in d:
                    return False, d[:100], None
                r = None  # картинка недоступна — публікуємо без неї
        if r is None:
            r = requests.post("https://api.telegram.org/bot%s/sendMessage" % token, json={
                "chat_id": chat, "text": to_tg_html(txt), "parse_mode": "HTML", "disable_web_page_preview": True,
                "reply_markup": kb}, timeout=25).json()
        if not r.get("ok"):
            return False, r.get("description", "помилка")[:100], None
        mid = _mid(r)
        if pin and mid:
            ok, msg = pin_message(cfg, mid, True)
            return True, ("банер опубліковано і закріплено" if ok else "банер опубліковано, але не закріплено: " + msg), mid
        return True, "банер опубліковано", mid
    except Exception as ex:
        return False, str(ex)[:90], None

# ══════════════════════════════════════════════════════════
#  АРХІВ ВИЖИМОК І ПОСТІВ
# ══════════════════════════════════════════════════════════
def _arch_file():
    return os.path.join(BASE_DIR, "asteria_media_archive.json")

def archive_load():
    d = _read_json(_arch_file(), [])
    return d if isinstance(d, list) else []

def archive_save(lst):
    return _write_json(_arch_file(), lst[:300])

def archive_title(text):
    t = re.sub(r"\*\*", "", first_line(text))
    return t if len(t) <= 70 else t[:67].rstrip() + "…"

def archive_put(text, kind="digest", pub=False, aid=None, img="", mid=None):
    """Додає запис (або оновлює за aid). Повертає id запису."""
    lst = archive_load()
    aid = aid or datetime.now().strftime("%Y%m%d%H%M%S%f")
    rec = next((r for r in lst if r.get("id") == aid), None)
    if rec is None:
        rec = {"id": aid, "t": datetime.now().strftime("%Y-%m-%d %H:%M"), "kind": kind}
        lst.insert(0, rec)
    rec.update({"text": text, "title": archive_title(text), "pub": bool(pub) or bool(rec.get("pub"))})
    if pub:
        rec["pub_t"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    if img:
        rec["img"] = img
    if mid:
        rec["mid"] = mid
    archive_save(lst)
    return aid

def archive_delete(aid):
    archive_save([r for r in archive_load() if r.get("id") != aid])

# ══════════════════════════════════════════════════════════
#  РОЗКЛАД (щодня о заданій годині)
# ══════════════════════════════════════════════════════════
def parse_times(text):
    """«15:00, 20:00» -> ['15:00','20:00'] (відсортовано, без дублів, лише коректні)."""
    out = set()
    for p in re.split(r"[,;\s]+", str(text or "")):
        m = re.match(r"^(\d{1,2}):(\d{2})$", p)
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            out.add("%02d:%02d" % (int(m.group(1)), int(m.group(2))))
    return sorted(out)

def due_slot(now, post_time, done_today, grace_min=120):
    """Повертає час слоту («15:00»), який настав і ще не виконаний сьогодні (не старший за grace_min хвилин), або None."""
    for t in parse_times(post_time):
        hh, mm = int(t[:2]), int(t[3:])
        due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if t not in done_today and due <= now <= due + timedelta(minutes=grace_min):
            return t
    return None

def should_run(now, post_time, last_date, grace_min=120):    # лишено для сумісності
    return due_slot(now, post_time, [] if last_date != now.strftime("%Y-%m-%d") else parse_times(post_time), grace_min) is not None

def item_key(it):
    return (it.get("url") or it.get("title") or "").strip()

def run_pipeline(cfg, log=lambda s: None):
    """Новини -> вижимка -> банер. Повертає dict(text, warn, image, count) або dict(error)."""
    log("Збираю новини…")
    items, errs = fetch_news(cfg)
    if not items:
        return {"error": "новин не отримано" + ("; " + "; ".join(errs) if errs else "")}
    seen = set(cfg.get("_seen") or [])
    if seen:
        fresh = [it for it in items if item_key(it) not in seen]
        if fresh:
            log("Вже було в минулих вижимках: %d — пропускаю." % (len(items) - len(fresh))); items = fresh
        else:
            return {"error": "нових новин від минулої вижимки немає"}
    log("Новин: %d. Перекладаю англомовні…" % len(items))
    translate_titles(cfg, items)
    log("Пишу вижимку…")
    text, warn, err = build_digest(cfg, items)
    if err:
        return {"error": err}
    img = None
    news_img = None
    if cfg.get("news_image", True):
        try:
            log("Шукаю фото до вижимки…")
            os.makedirs(CACHE_DIR, exist_ok=True)
            news_img = pick_news_image(items, text, set(cfg.get("_imgs") or []))
            if not news_img:
                log("Підходящого фото не знайшов — вижимка піде без нього.")
        except Exception as ex:
            warn = (warn + "; " if warn else "") + "фото не знайдено: " + str(ex)[:50]
            news_img = None
    if cfg.get("with_image", True):
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            img = os.path.join(CACHE_DIR, "banner_%s.png" % datetime.now().strftime("%Y%m%d"))
            make_banner(banner_title(text), datetime.now().strftime("%d.%m.%Y · вижимка новин"),
                        cfg.get("channel_link", ""), img)
        except Exception as ex:
            warn = (warn + "; " if warn else "") + "картинку не створено: " + str(ex)[:50]
            img = None
    try:
        os.makedirs(DRAFT_DIR, exist_ok=True)
        with open(os.path.join(DRAFT_DIR, datetime.now().strftime("%Y-%m-%d") + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    if news_img:
        img = news_img["path"]
    return {"text": text, "warn": warn, "image": img, "count": len(items), "items": items,
            "image_url": (news_img or {}).get("url", ""), "image_credit": (news_img or {}).get("credit", "")}


def init_paths(d):
    """Файли конфігу/стану лежать у приватній теці застосунку (на Android — user_data_dir)."""
    global BASE_DIR, CFG_FILE, STATE_FILE, DRAFT_DIR, CACHE_DIR
    BASE_DIR = d
    CFG_FILE = os.path.join(d, "asteria_media.cfg")
    STATE_FILE = os.path.join(d, "asteria_media_state.json")
    DRAFT_DIR = os.path.join(d, "asteria_media_drafts")
    CACHE_DIR = os.path.join(d, "asteria_media_cache")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass


# ════════════════════════════════════════════════════════
#  ANDROID: екран не гасне, wake lock, виняток з оптимізації батареї, вібрація
# ════════════════════════════════════════════════════════
def android_keep_awake():
    if not IS_ANDROID:
        return
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        Context = autoclass("android.content.Context")
        pm = activity.getSystemService(Context.POWER_SERVICE)
        PowerManager = autoclass("android.os.PowerManager")
        wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "asteria:media")
        wl.acquire()
        LayoutParams = autoclass("android.view.WindowManager$LayoutParams")
        activity.runOnUiThread(lambda: activity.getWindow().addFlags(LayoutParams.FLAG_KEEP_SCREEN_ON))
    except Exception as e:
        print("[ANDROID] wake lock:", e)


def android_battery_exemption():
    if not IS_ANDROID:
        return
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        Intent = autoclass("android.content.Intent")
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
        intent.setData(Uri.parse("package:" + activity.getPackageName()))
        activity.startActivity(intent)
    except Exception as e:
        print("[ANDROID] battery:", e)


def android_vibrate(ms=400):
    if not IS_ANDROID:
        return
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        Context = autoclass("android.content.Context")
        activity.getSystemService(Context.VIBRATOR_SERVICE).vibrate(ms)
    except Exception:
        pass



# ════════════════════════════════════════════════════════
#  МІНІСЕРВЕР: телефон роздає міні-застосунок (index.html) на 127.0.0.1:PORT і приймає анонімні стратегії
#  (/collect). До інтернету його виводить тунель (Termux + cloudflared) — див. вкладку «Сервер».
# ════════════════════════════════════════════════════════
import http.server, socketserver


class MiniServer:
    def __init__(self, base_dir, data_dir, port=8080):
        self.base_dir, self.data_dir, self.port = base_dir, data_dir, int(port)
        self.httpd, self.thread = None, None
        self.hits = 0
        self.collected = 0
        self.last_err = ""
        self.collect_file = os.path.join(data_dir, "collected.jsonl")
        self.app_link = ""
        self.tun_key = ""
        self.tunnel_url, self.tunnel_t = "", ""
        self.tun_file = os.path.join(data_dir, "tunnel.txt")
        try:
            with open(self.tun_file, "r", encoding="utf-8") as f:
                a = f.read().strip().split("|")
                self.tunnel_url, self.tunnel_t = a[0], (a[1] if len(a) > 1 else "")
        except Exception:
            pass
        try:
            with open(self.collect_file, "r", encoding="utf-8") as f:
                self.collected = sum(1 for _ in f)
        except Exception:
            pass

    def page(self):
        for d in (self.base_dir, os.getcwd()):
            p = os.path.join(d, "index.html")
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as f:
                    html = f.read()
                # сторінка, роздана з цього сервера, шле стратегії на цей же сервер (відносний шлях)
                html = html.replace('const COLLECT_URL="";', 'const COLLECT_URL="/collect";', 1)
                if self.app_link.startswith("http"):       # кнопка «Поділитись» веде на посилання Mini App з налаштувань
                    html = re.sub(r'const APP_LINK="[^"]*";', lambda m: 'const APP_LINK="%s";' % self.app_link.replace('"', ""), html, count=1)
                return html.encode("utf-8")
        return "<h1>index.html не знайдено</h1>".encode("utf-8")

    def start(self):
        if self.httpd:
            return True
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="text/plain; charset=utf-8"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/", "/index.html"):
                    outer.hits += 1
                    self._send(200, outer.page(), "text/html; charset=utf-8")
                elif path == "/health":
                    self._send(200, b"ok")
                else:
                    self._send(404, b"not found")

            def do_POST(self):
                if self.path.split("?")[0] == "/tunnel":
                    # адресу тунелю приймаємо ТІЛЬКИ від власного скрипта: потрібен ключ, і запит не має йти через Cloudflare
                    try:
                        pub = any(h.lower() in ("cf-connecting-ip", "cf-ray", "x-forwarded-for") for h in self.headers.keys())
                        if pub or not outer.tun_key or self.headers.get("X-Asteria-Key", "") != outer.tun_key:
                            self._send(403, b"forbidden"); return
                        n = int(self.headers.get("Content-Length") or 0)
                        url = self.rfile.read(min(max(n, 0), 300)).decode("utf-8", "replace").strip()
                        if not re.match(r"^https://[a-z0-9-]{3,80}\.trycloudflare\.com$", url):
                            self._send(400, b"bad url"); return
                        outer.tunnel_url, outer.tunnel_t = url, datetime.now().strftime("%d.%m %H:%M")
                        try:
                            with open(outer.tun_file, "w", encoding="utf-8") as f:
                                f.write(url + "|" + outer.tunnel_t)
                        except Exception:
                            pass
                        self._send(200, b"ok")
                    except Exception:
                        self._send(400, b"bad")
                    return
                if self.path.split("?")[0] != "/collect":
                    self._send(404, b"not found"); return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > 20000:
                        self._send(413, b"too big"); return
                    raw = self.rfile.read(n).decode("utf-8", "replace")
                    obj = json.loads(raw)
                    if not isinstance(obj, dict) or "strat" not in obj:
                        self._send(400, b"bad"); return
                    rec = {"t": int(time.time()), "strat": obj.get("strat"), "res": obj.get("res")}   # без IP та інших даних про людину
                    with open(outer.collect_file, "a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    outer.collected += 1
                    self._send(200, b"ok")
                except Exception:
                    self._send(400, b"bad")

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        try:
            self.httpd = S(("127.0.0.1", self.port), H)
        except Exception as e:
            self.last_err = str(e)[:80]; self.httpd = None
            return False
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return True

    def stop(self):
        try:
            if self.httpd:
                self.httpd.shutdown(); self.httpd.server_close()
        except Exception:
            pass
        self.httpd = None

    @property
    def running(self):
        return self.httpd is not None

# ════════════════════════════════════════════════════════
#  ІНТЕРФЕЙС (Kivy)
# ════════════════════════════════════════════════════════
def run_app():
    from kivy.app import App
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.metrics import dp, sp
    from kivy.graphics import Color, RoundedRectangle
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.label import Label
    from kivy.uix.modalview import ModalView
    from kivy.uix.screenmanager import ScreenManager, Screen, NoTransition
    from kivy.uix.scrollview import ScrollView
    from kivy.uix.spinner import Spinner
    from kivy.uix.textinput import TextInput

    # палітра міні-застосунку для Telegram (#0a1210 / #2fe0a8)
    BG = (0.039, 0.071, 0.063, 1); PANEL = (0.075, 0.125, 0.11, 1); LINE = (0.11, 0.17, 0.153, 1)
    GREEN = (0.184, 0.878, 0.659, 1); CYAN = GREEN; WHITE = (0.9, 0.93, 0.95, 1); DIM = (0.62, 0.69, 0.75, 1)
    RED = (1, 0.48, 0.48, 1); DARKTXT = (0.024, 0.137, 0.11, 1); CARD = PANEL
    Window.clearcolor = BG
    try:
        Window.softinput_mode = "below_target"      # клавіатура не перекриває поле вводу
    except Exception:
        pass
    _EMOJI = re.compile("[\u2190-\u2BFF\uFE0F\U0001F000-\U0001FFFF]")

    def clean(t):
        """Roboto не має емодзі (виходить «▯»), тому прибираємо їх з рядків інтерфейсу."""
        return re.sub(r"\s{2,}", " ", _EMOJI.sub("", str(t))).strip()

    class RBtn(Button):
        """Закруглена кнопка: заливка + необов'язкова рамка."""
        def __init__(self, fill, fg, outline=None, **kw):
            super().__init__(background_normal="", background_down="", background_color=(0, 0, 0, 0), color=fg, **kw)
            with self.canvas.before:
                self._c1 = Color(*(outline or fill)); self._r1 = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(12)])
                self._c2 = Color(*fill); self._r2 = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(11)])
            self._has_outline = outline is not None
            self.bind(pos=self._u, size=self._u)

        def _u(self, *_):
            self._r1.pos, self._r1.size = self.pos, self.size
            d = dp(1) if self._has_outline else 0
            self._r2.pos = (self.x + d, self.y + d); self._r2.size = (self.width - 2 * d, self.height - 2 * d)

        def style(self, fill, fg, outline=None):
            self._c1.rgba = outline or fill; self._c2.rgba = fill; self.color = fg
            self._has_outline = outline is not None; self._u()

    def mk_label(text="", size=14, color=WHITE, bold=False, halign="left", **kw):
        lb = Label(text=text, font_size=sp(size), color=color, bold=bold, halign=halign, valign="top",
                   size_hint_y=None, **kw)
        lb.bind(width=lambda w, v: setattr(w, "text_size", (v, None)))
        lb.bind(texture_size=lambda w, v: setattr(w, "height", v[1] + dp(4)))
        lb.height = dp(4) if not text else dp(24)      # порожній напис не повинен займати 100 px за замовчуванням
        return lb

    def mk_btn(text, cb, kind="card", h=48):
        fill, fg, ol = {"primary": (GREEN, DARKTXT, None), "cyan": (PANEL, GREEN, GREEN),
                        "card": (PANEL, WHITE, LINE)}[kind]
        return RBtn(fill, fg, ol, text=text, on_release=lambda *_: cb(), font_size=sp(14), size_hint_y=None,
                    height=dp(h), bold=True)

    def mk_input(text="", hint="", password=False, multiline=False, h=44):
        return TextInput(text=str(text), hint_text=hint, password=password, multiline=multiline, size_hint_y=None,
                         height=dp(h), font_size=sp(14), background_color=PANEL,
                         foreground_color=WHITE, cursor_color=GREEN, hint_text_color=DIM, padding=[dp(10), dp(11)])

    def column():
        sv = ScrollView(do_scroll_x=False)
        col = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(8), padding=dp(10))
        col.bind(minimum_height=col.setter("height"))
        sv.add_widget(col)
        return sv, col

    class Saver(ModalView):
        """Екран спокою AMOLED: чорний фон, малий приглушений годинник, що зрідка зсувається. Дотик — прокинутись."""
        def __init__(self, app, **kw):
            super().__init__(size_hint=(1, 1), background_color=(0, 0, 0, 1), background="", auto_dismiss=False,
                             overlay_color=(0, 0, 0, 1), **kw)
            self.app = app
            self.root_box = BoxLayout(orientation="vertical")
            self.clock_lbl = Label(text="", font_size=sp(54), color=(0.05, 0.48, 0.33, 1), size_hint=(None, None), size=(dp(220), dp(70)))
            self.info_lbl = Label(text="", font_size=sp(12), color=(0.04, 0.29, 0.21, 1), size_hint=(None, None), size=(dp(300), dp(24)))
            self.add_widget(self.root_box)
            self.root_box.add_widget(self.clock_lbl); self.root_box.add_widget(self.info_lbl)
            self._ev = []

        def on_open(self):
            self._tick(); self._move()
            self._ev = [Clock.schedule_interval(self._tick, 5), Clock.schedule_interval(self._move, 45)]

        def on_dismiss(self):
            for e in self._ev:
                e.cancel()
            self._ev = []
            self.app.last_act = time.monotonic()

        def _tick(self, *_):
            self.clock_lbl.text = time.strftime("%H:%M")
            self.info_lbl.text = "наступна вижимка: %s · працюю у фоні" % self.app.next_slot()

        def _move(self, *_):
            w, h = Window.size
            x = random.randint(int(w * 0.05), max(int(w * 0.05) + 1, int(w - dp(300))))
            y = random.randint(int(h * 0.1), max(int(h * 0.1) + 1, int(h * 0.85)))
            self.clock_lbl.pos = (x, y); self.info_lbl.pos = (x - dp(40), y - dp(26))

        def on_touch_down(self, touch):
            self.dismiss(); return True

    class MediaApp(App):
        title = "ASTERIA MEDIA"

        def build(self):
            init_paths(self.user_data_dir)
            self.cfg, self.state = load_cfg(), load_state()
            self.cfg["with_image"] = False
            self.items, self.busy, self.last_act = [], set(), time.monotonic()
            self.sm = ScreenManager(transition=NoTransition())
            root = BoxLayout(orientation="vertical")
            head = BoxLayout(size_hint_y=None, height=dp(64), padding=[dp(12), dp(8)], spacing=dp(10))
            try:
                from kivy.uix.image import Image as KvImage
                ap = os.path.join(os.path.dirname(os.path.abspath(__file__)), "avatar.png")
                if os.path.exists(ap):
                    av = KvImage(source=ap, size_hint=(None, None), size=(dp(48), dp(48)), allow_stretch=True,
                                 keep_ratio=True, nocache=True)
                    av.texture and setattr(av.texture, "min_filter", "nearest")
                    head.add_widget(av)
            except Exception as e:
                print("avatar:", e)
            head.add_widget(Label(text="Asteria Media", font_size=sp(20), bold=True, color=WHITE, halign="left",
                                  size_hint_x=0.5))
            self.sched_lbl = Label(text="", font_size=sp(11), color=DIM, halign="right")
            head.add_widget(self.sched_lbl)
            root.add_widget(head)
            tabs = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8), padding=[dp(10), 0, dp(10), dp(4)])
            self.tab_btns = {}
            for name, title in (("digest", "Вижимка"), ("own", "Пост"), ("arch", "Архів"), ("srv", "Сервер"), ("set", "Налашт.")):
                b = RBtn(PANEL, DIM, LINE, text=title, on_release=lambda *_, n=name: self.go(n),
                         font_size=sp(12), bold=True)
                self.tab_btns[name] = b; tabs.add_widget(b)
            root.add_widget(tabs)
            root.add_widget(self.sm)
            self.status = mk_label("готово", 12, DIM); self.status.size_hint_y = None
            root.add_widget(self.status)
            self.srv = MiniServer(os.path.dirname(os.path.abspath(__file__)), self.user_data_dir, self.cfg.get("srv_port", 8080))
            self.srv.app_link = (self.cfg.get("app_link") or "").strip()
            self.tun_key()
            self._build_digest(); self._build_own(); self._build_archive(); self._build_server(); self._build_settings()
            if self.cfg.get("srv_on", True):
                self.srv.start()
            Clock.schedule_interval(lambda dt: self.refresh_server(), 3)
            self.saver = Saver(self)
            Window.bind(on_touch_down=lambda *a: setattr(self, "last_act", time.monotonic()),
                        on_key_down=lambda *a: setattr(self, "last_act", time.monotonic()))
            Clock.schedule_interval(self._sched_tick, 20)
            Clock.schedule_interval(self._idle_tick, 5)
            self.refresh_label(); self.go("digest")
            return root

        def on_start(self):
            android_keep_awake()
            if IS_ANDROID:
                try:
                    from android.permissions import request_permissions, Permission   # noqa
                    try:
                        request_permissions(["com.termux.permission.RUN_COMMAND"])
                    except Exception:
                        pass
                except Exception:
                    pass

        # ── загальне
        def go(self, name):
            if name == "arch":
                self.arch_refresh()
            self.sm.current = name
            for n, b in self.tab_btns.items():
                if n == name:
                    b.style(GREEN, DARKTXT)
                else:
                    b.style(PANEL, DIM, LINE)

        def say(self, msg, color=DIM):
            self.status.text = clean(msg); self.status.color = color

        def ui(self, fn, *a):
            Clock.schedule_once(lambda dt: fn(*a), 0)

        def bg(self, fn):
            threading.Thread(target=fn, daemon=True).start()

        def next_slot(self):
            now = datetime.now(); today = now.strftime("%Y-%m-%d")
            rs = self.state.get("run_slots") or {}
            done = rs.get("s", []) if rs.get("d") == today else []
            ts = parse_times(self.cfg.get("post_time", ""))
            nxt = [t for t in ts if t not in done and now.replace(hour=int(t[:2]), minute=int(t[3:]), second=0) >= now - timedelta(minutes=120)]
            return nxt[0] if nxt else (ts[0] + " (завтра)" if ts else "—")

        def refresh_label(self):
            mode = "з підтвердженням" if self.cfg.get("mode") == "confirm" else "автоматично"
            self.sched_lbl.text = "%s · %s\nостанній пост: %s · v%s" % (" і ".join(parse_times(self.cfg.get("post_time", ""))) or "—",
                                                                mode, self.state.get("last_post_date", "—"), APP_VERSION)

        # ── вкладка ВИЖИМКА
        def _build_digest(self):
            sc = Screen(name="digest"); sv, col = column()
            col.add_widget(mk_btn("ПІДГОТУВАТИ ВИЖИМКУ ЗАРАЗ", self.make_digest, "primary"))
            self.d_warn = mk_label("", 12, DIM); col.add_widget(self.d_warn)
            self.d_img = {}; self.d_aid = None
            from kivy.uix.image import Image as KvImage2
            self.d_img_w = KvImage2(size_hint_y=None, height=0, allow_stretch=True, keep_ratio=True, opacity=0)
            col.add_widget(self.d_img_w)
            self.d_img_lbl = mk_label("", 12, DIM); col.add_widget(self.d_img_lbl)
            row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
            row.add_widget(RBtn(PANEL, GREEN, GREEN, text="ІНША КАРТИНКА", on_release=lambda *_: self.other_image(),
                                font_size=sp(12), bold=True))
            row.add_widget(RBtn(PANEL, WHITE, LINE, text="БЕЗ КАРТИНКИ", on_release=lambda *_: self.set_image(None),
                                font_size=sp(12), bold=True))
            col.add_widget(row)
            self.d_text = mk_input("", "Тут з'явиться вижимка. Її можна правити пальцем.", multiline=True, h=420)
            col.add_widget(self.d_text)
            col.add_widget(mk_btn("ОПУБЛІКУВАТИ В КАНАЛ", lambda: self.publish(self.d_text, True), "cyan"))
            sc.add_widget(sv); self.sm.add_widget(sc)

        def make_digest(self, slot=""):
            if "digest" in self.busy:
                return
            self.busy.add("digest"); self.say("готую вижимку…", CYAN)
            cfg = dict(self.cfg); cfg["with_image"] = False; cfg["_seen"] = list(self.state.get("seen", [])); cfg["_imgs"] = list(self.state.get("imgs", []))

            def work():
                res = run_pipeline(cfg, lambda s: self.ui(self.say, s, CYAN))
                if "error" in res:
                    self.ui(self._digest_fail, res["error"]); return
                if cfg.get("mode") == "auto" and cfg.get("tg_token") and cfg.get("tg_chat") and slot:
                    ok, msg = send_post(cfg, res["text"], res.get("image"), res.get("image_credit", ""), res.get("image_url", ""))
                    self.ui(self._auto_done, ok, msg, res)
                else:
                    self.ui(self._digest_ready, res, bool(slot))
            self.bg(work)

        def _digest_fail(self, err):
            self.busy.discard("digest"); self.say("⚠ " + err, RED)

        def _digest_ready(self, res, scheduled):
            self.busy.discard("digest")
            self.items = res.get("items", self.items)
            self.d_text.text = res["text"]; self.d_warn.text = clean("Увага: " + res["warn"]) if res.get("warn") else ""
            self.set_image({"path": res["image"], "url": res.get("image_url", ""), "credit": res.get("image_credit", "")}
                           if res.get("image") else None)
            try:
                self.d_aid = archive_put(res["text"], "digest", False)
            except Exception:
                self.d_aid = None
            self.say("вижимка готова (%d новин). Перевір і натисни «ОПУБЛІКУВАТИ»" % res.get("count", 0), GREEN)
            if scheduled:
                self.go("digest"); android_vibrate()

        def _auto_done(self, ok, msg, res):
            self.busy.discard("digest")
            self.items = res.get("items", self.items)
            if ok:
                try:
                    archive_put(res["text"], "digest", True, mid=LAST_MID.get("id"))
                except Exception:
                    pass
                self.remember_image(res.get("image_url", ""))
                self.mark_posted(); self.say("автопост опубліковано", GREEN)
            else:
                self.d_text.text = res["text"]
                self.set_image({"path": res["image"], "url": res.get("image_url", ""), "credit": res.get("image_credit", "")}
                               if res.get("image") else None)
                try:
                    self.d_aid = archive_put(res["text"], "digest", False)
                except Exception:
                    pass
                self.go("digest"); self.say("Автопублікація не вдалася: " + msg, RED)

        def publish(self, box, is_digest):
            text = box.text.strip()
            if not text:
                self.say("порожній текст", RED); return
            self.say("публікую…", CYAN)
            cfg = dict(self.cfg)
            im = dict(self.d_img) if (is_digest and self.d_img) else {}

            def work():
                ok, msg = send_post(cfg, text, im.get("path"), im.get("credit", ""), im.get("url", ""))
                self.ui(self._published, ok, msg, box, is_digest, im)
            self.bg(work)

        def _published(self, ok, msg, box, is_digest, im=None):
            if ok:
                self.say("✅ " + msg, GREEN)
                try:
                    archive_put(box.text.strip(), "digest" if is_digest else "own", True,
                                self.d_aid if is_digest else None, mid=LAST_MID.get("id"))
                except Exception:
                    pass
                if is_digest:
                    self.remember_image((im or {}).get("url", ""))
                    self.mark_posted(); self.d_aid = None; self.set_image(None)
                box.text = ""
            else:
                self.say("⚠ " + msg, RED)

        def mark_posted(self):
            self.state["last_post_date"] = datetime.now().strftime("%Y-%m-%d")
            try:
                keys = [item_key(it) for it in self.items[:int(self.cfg.get("max_news", 80))]]
                self.state["seen"] = (keys + [k for k in self.state.get("seen", []) if k not in keys])[:400]
            except Exception:
                pass
            save_state(self.state); self.refresh_label()

        # ── картинка до вижимки
        def set_image(self, im):
            self.d_img = im or {}
            w = self.d_img_w
            if im and im.get("path") and os.path.exists(im["path"]):
                w.source = im["path"]; w.reload(); w.height = dp(190); w.opacity = 1
                self.d_img_lbl.text = clean("Фото: " + im.get("credit", "") + " · буде в тому ж пості, над текстом")
            else:
                self.d_img = {}; w.source = ""; w.height = 0; w.opacity = 0
                self.d_img_lbl.text = "Без картинки." if self.cfg.get("news_image", True) else ""

        def other_image(self):
            if not self.items:
                self.say("спершу підготуй вижимку", RED); return
            self.say("шукаю іншу картинку…", CYAN)
            used = set(self.state.get("imgs", [])); skip = set([self.d_img.get("url")] if self.d_img else [])
            text, items = self.d_text.text, list(self.items)

            def work():
                self._skip_imgs = getattr(self, "_skip_imgs", set()) | skip
                im = pick_news_image(items, text, used, self._skip_imgs)
                self.ui(self._other_image_done, im)
            self.bg(work)

        def _other_image_done(self, im):
            if im:
                self._skip_imgs.add(im["url"]); self.set_image(im); self.say("нова картинка", GREEN)
            else:
                self.say("інших картинок не знайшов", DIM)

        def remember_image(self, url):
            if url:
                self.state["imgs"] = ([url] + [u for u in self.state.get("imgs", []) if u != url])[:200]
                save_state(self.state)

        # ── вкладка АРХІВ
        def _build_archive(self):
            sc = Screen(name="arch"); self.arch_sv, self.arch_col = column()
            sc.add_widget(self.arch_sv); self.sm.add_widget(sc)
            dsc = Screen(name="arch_view"); sv, col = column()
            self.a_id = None
            self.a_head = mk_label("", 12, DIM); col.add_widget(self.a_head)
            self.a_text = mk_input("", "", multiline=True, h=480); col.add_widget(self.a_text)
            col.add_widget(mk_btn("ОПУБЛІКУВАТИ ЗНОВУ", self.arch_republish, "primary"))
            col.add_widget(mk_btn("ВІДКРИТИ У РЕДАКТОРІ (вкладка Вижимка)", self.arch_to_editor, "cyan"))
            col.add_widget(mk_btn("ЗАКРІПИТИ В КАНАЛІ (тихо)", self.arch_pin, "card"))
            col.add_widget(mk_btn("СКОПІЮВАТИ ТЕКСТ", self.arch_copy, "card"))
            col.add_widget(mk_btn("ВИДАЛИТИ З АРХІВУ", self.arch_del, "card"))
            col.add_widget(mk_btn("НАЗАД ДО СПИСКУ", lambda: self.go("arch"), "card"))
            dsc.add_widget(sv); self.sm.add_widget(dsc)

        def arch_refresh(self):
            col = self.arch_col; col.clear_widgets()
            lst = archive_load()
            col.add_widget(mk_label("Усі підготовлені й опубліковані вижимки та пости. Натисни на запис, щоб прочитати, "
                                    "виправити або опублікувати знову. Зберігається останні 300.", 12, DIM))
            if not lst:
                col.add_widget(mk_label("Поки порожньо. Підготуй вижимку, і вона з'явиться тут.", 13, WHITE))
            for r in lst[:120]:
                mark = "опубліковано" if r.get("pub") else "чернетка"
                kind = "вижимка" if r.get("kind") == "digest" else "пост"
                b = RBtn(PANEL, WHITE, GREEN if r.get("pub") else LINE,
                         text="%s · %s · %s\n%s" % (r.get("t", ""), kind, mark, clean(r.get("title", ""))[:70]),
                         on_release=lambda *_, rid=r["id"]: self.arch_open(rid), font_size=sp(12),
                         size_hint_y=None, height=dp(58), halign="left", valign="middle")
                b.bind(size=lambda w, v: setattr(w, "text_size", (v[0] - dp(16), v[1])))
                col.add_widget(b)

        def arch_open(self, rid):
            r = next((x for x in archive_load() if x.get("id") == rid), None)
            if not r:
                return
            self.a_id = rid
            self.a_head.text = clean("%s · %s" % (r.get("t", ""), "опубліковано " + r.get("pub_t", "") if r.get("pub") else "чернетка"))
            self.a_text.text = r.get("text", ""); self.sm.current = "arch_view"

        def arch_republish(self):
            text = self.a_text.text.strip()
            if not text:
                return
            self.say("публікую…", CYAN); cfg = dict(self.cfg); rid = self.a_id

            def work():
                ok, msg = send_post(cfg, text, None)
                self.ui(self._arch_pub_done, ok, msg, text, rid)
            self.bg(work)

        def _arch_pub_done(self, ok, msg, text, rid):
            if ok:
                try:
                    archive_put(text, "digest", True, rid, mid=LAST_MID.get("id"))
                except Exception:
                    pass
                self.say("✅ " + msg, GREEN)
            else:
                self.say("⚠ " + msg, RED)

        def arch_to_editor(self):
            self.d_text.text = self.a_text.text; self.d_aid = self.a_id; self.set_image(None); self.go("digest")
            self.say("текст перенесено у вкладку «Вижимка»", GREEN)

        def arch_pin(self):
            r = next((x for x in archive_load() if x.get("id") == self.a_id), None)
            if not r or not r.get("mid"):
                self.say("для цього запису немає номера повідомлення (закріпити можна лише пости, опубліковані з v1.1)", RED); return
            cfg = dict(self.cfg); mid = r["mid"]; self.say("закріплюю…", CYAN)
            self.bg(lambda: self.ui(lambda ok, m: self.say(("✅ " if ok else "⚠ ") + m, GREEN if ok else RED), *pin_message(cfg, mid)))

        def arch_copy(self):
            try:
                from kivy.core.clipboard import Clipboard
                Clipboard.copy(self.a_text.text); self.say("скопійовано", GREEN)
            except Exception as e:
                self.say("не вдалося скопіювати: " + str(e)[:50], RED)

        def arch_del(self):
            if self.a_id:
                archive_delete(self.a_id)
            self.go("arch"); self.say("видалено з архіву", DIM)

        # ── вкладка МІЙ ПОСТ
        def _build_own(self):
            sc = Screen(name="own"); sv, col = column()
            col.add_widget(mk_label("Напиши пост сам або дай ідею й натисни «AI ДОПОМОЖЕ»", 13, DIM))
            self.o_text = mk_input("", "Текст або ідея поста", multiline=True, h=360)
            col.add_widget(self.o_text)
            col.add_widget(mk_btn("AI ДОПОМОЖЕ (з ідеї зробить пост)", self.own_ai, "cyan"))
            col.add_widget(mk_btn("ДОДАТИ ПІДПИС І ПОСИЛАННЯ", self.own_sign, "card"))
            col.add_widget(mk_btn("ОПУБЛІКУВАТИ В КАНАЛ", lambda: self.publish(self.o_text, False), "primary"))
            sc.add_widget(sv); self.sm.add_widget(sc)

        def own_ai(self):
            idea = self.o_text.text.strip()
            if not idea:
                self.say("спершу напиши ідею", RED); return
            self.say("AI пише…", CYAN); cfg = dict(self.cfg)
            self.bg(lambda: self.ui(self._own_ready, *own_post_ai(cfg, idea)))

        def _own_ready(self, text, err):
            if err or not text:
                self.say("⚠ " + (err or "порожня відповідь"), RED)
            else:
                self.o_text.text = text; self.say("готово, перевір текст", GREEN)

        def own_sign(self):
            if self.o_text.text.strip():
                self.o_text.text = compose_post(self.o_text.text, self.cfg)

        # ── вкладка СЕРВЕР
        def _build_server(self):
            sc = Screen(name="srv"); sv, col = column()
            col.add_widget(mk_label("Телефон роздає міні-застосунок (бектест і монета) зі своєї пам'яті. "
                                    "Щоб підписники відкривали його з Telegram, потрібен тунель у публічний інтернет (Termux).", 13, DIM))
            self.srv_lbl = mk_label("", 14, WHITE); col.add_widget(self.srv_lbl)
            col.add_widget(mk_btn("ВІДКРИТИ МІНІ-ЗАСТОСУНОК НА ТЕЛЕФОНІ", self.srv_open, "primary"))
            col.add_widget(mk_btn("УВІМКНУТИ / ЗУПИНИТИ СЕРВЕР", self.srv_toggle, "card"))
            col.add_widget(mk_label("ТУНЕЛЬ (Termux)", 13, GREEN, True))
            col.add_widget(mk_label("Одноразово: 1) встанови Termux (F-Droid); 2) натисни «Скопіювати налаштування для Termux» і встав їх у Termux "
                                    "(затисни екран, Paste, Enter); 3) у Termux дозволь «Запуск команд» для Asteria Media. "
                                    "Далі тунель запускається кнопкою нижче, а адреса сама з'являється тут.", 12, DIM))
            self.tun_lbl = mk_label("", 13, WHITE); col.add_widget(self.tun_lbl)
            col.add_widget(mk_btn("ЗАПУСТИТИ ТУНЕЛЬ", self.tun_start, "primary"))
            col.add_widget(mk_btn("СКОПІЮВАТИ АДРЕСУ MINI APP", self.tun_copy_url, "cyan"))
            col.add_widget(mk_btn("СКОПІЮВАТИ НАЛАШТУВАННЯ ДЛЯ TERMUX (один раз)", self.srv_copy, "card"))
            col.add_widget(mk_label("Адреса тимчасового тунелю змінюється при кожному його запуску: тоді вставляй нову в BotFather (/editapp). "
                                    "Посилання t.me/…/asteria і закріплений банер лишаються тими самими.", 12, DIM))
            col.add_widget(mk_label("ЗІБРАНІ СТРАТЕГІЇ", 13, GREEN, True))
            col.add_widget(mk_label("Підписники бачать у міні-застосунку відкритий рядок про збір анонімних стратегій і можуть вимкнути його. "
                                    "Записуються тільки правило й підсумок, без даних про людину. Файл collected.jsonl лежить у теці застосунку.", 12, DIM))
            col.add_widget(mk_btn("СКОПІЮВАТИ ОСТАННІ 20 СТРАТЕГІЙ", self.srv_copy_collected, "card"))
            sc.add_widget(sv); self.sm.add_widget(sc)

        def refresh_server(self):
            try:
                s = self.srv
                self.srv_lbl.text = ("Сервер: ПРАЦЮЄ на 127.0.0.1:%d" % s.port if s.running else
                                     "Сервер: вимкнено" + ((" (" + s.last_err + ")") if s.last_err else "")) + \
                    "\nвідкриттів сторінки: %d\nзібрано стратегій: %d" % (s.hits, s.collected)
                if s.tunnel_url:
                    self.tun_lbl.text = "Адреса Mini App:\n%s\n(отримано %s)" % (s.tunnel_url, s.tunnel_t)
                    if s.tunnel_url != getattr(self, "_seen_tun", s.tunnel_url):
                        self.say("нова адреса тунелю! Скопіюй її й онови в BotFather: /editapp", GREEN); android_vibrate()
                    self._seen_tun = s.tunnel_url
                else:
                    self.tun_lbl.text = "Адреса Mini App: ще не отримано. Запусти тунель."
            except Exception:
                pass

        def tun_key(self):
            k = self.cfg.get("tun_key")
            if not k:
                k = "%032x" % random.getrandbits(128); self.cfg["tun_key"] = k; save_cfg(self.cfg)
            self.srv.tun_key = k
            return k

        def tun_script(self):
            port = int(self.cfg.get("srv_port", 8080)); k = self.tun_key()
            return (
                "pkg install -y cloudflared curl\n"
                "mkdir -p ~/.termux ~/bin\n"
                "grep -q '^allow-external-apps' ~/.termux/termux.properties 2>/dev/null || echo 'allow-external-apps=true' >> ~/.termux/termux.properties\n"
                "cat > ~/bin/asteria_tunnel.sh <<'EOF'\n"
                "#!/data/data/com.termux/files/usr/bin/bash\n"
                "termux-wake-lock\n"
                "while true; do\n"
                "  cloudflared tunnel --url http://127.0.0.1:%d 2>&1 | grep -o --line-buffered 'https://[a-z0-9-]*\\.trycloudflare\\.com' | while read -r u; do\n"
                "    echo \"$u\"\n"
                "    curl -s -m 5 -X POST -H 'X-Asteria-Key: %s' --data \"$u\" http://127.0.0.1:%d/tunnel > /dev/null\n"
                "  done\n"
                "  sleep 5\n"
                "done\n"
                "EOF\n"
                "chmod +x ~/bin/asteria_tunnel.sh\n"
                "termux-reload-settings\n"
                "echo ГОТОВО\n") % (port, k, port)

        def srv_copy(self):
            try:
                from kivy.core.clipboard import Clipboard
                Clipboard.copy(self.tun_script()); self.say("налаштування скопійовано: встав їх у Termux (затисни екран, Paste)", GREEN)
            except Exception as e:
                self.say("не вдалося скопіювати: " + str(e)[:60], RED)

        def tun_copy_url(self):
            if not self.srv.tunnel_url:
                self.say("адреси ще немає: спершу запусти тунель", RED); return
            try:
                from kivy.core.clipboard import Clipboard
                Clipboard.copy(self.srv.tunnel_url); self.say("адресу скопійовано", GREEN)
            except Exception as e:
                self.say("не вдалося скопіювати: " + str(e)[:60], RED)

        def tun_start(self):
            self.tun_key()
            if not self.srv.running:
                self.srv.start()
            if not IS_ANDROID:
                self.say("запуск тунелю доступний лише на Android (на ПК: cloudflared tunnel --url http://127.0.0.1:%d)" % self.srv.port, DIM); return
            try:
                from jnius import autoclass
                Intent = autoclass("android.content.Intent")
                act = autoclass("org.kivy.android.PythonActivity").mActivity
                i = Intent()
                i.setClassName("com.termux", "com.termux.app.RunCommandService")
                i.setAction("com.termux.RUN_COMMAND")
                i.putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/home/bin/asteria_tunnel.sh")
                i.putExtra("com.termux.RUN_COMMAND_WORKDIR", "/data/data/com.termux/files/home")
                i.putExtra("com.termux.RUN_COMMAND_BACKGROUND", True)
                Build = autoclass("android.os.Build$VERSION")
                if Build.SDK_INT >= 26:
                    act.startForegroundService(i)
                else:
                    act.startService(i)
                self.say("команду на запуск тунелю надіслано в Termux. Адреса з'явиться тут за 10–20 секунд", GREEN)
            except Exception as e:
                self.say("не вдалося запустити Termux (%s). Перевір: налаштування Termux скопійовано й виконано; у дозволах застосунку "
                         "Asteria Media дозволено «Запуск команд Termux». Запасний шлях: у Termux набери bash ~/bin/asteria_tunnel.sh" % str(e)[:60], RED)

        def srv_open(self):
            if not self.srv.running:
                self.srv.start()
            try:
                import webbrowser
                webbrowser.open("http://127.0.0.1:%d/" % self.srv.port)
            except Exception as e:
                self.say("не вдалося відкрити браузер: " + str(e)[:60], RED)

        def srv_toggle(self):
            if self.srv.running:
                self.srv.stop(); self.cfg["srv_on"] = False
            else:
                ok = self.srv.start(); self.cfg["srv_on"] = bool(ok)
            save_cfg(self.cfg); self.refresh_server()

        def srv_copy_collected(self):
            try:
                with open(self.srv.collect_file, "r", encoding="utf-8") as f:
                    lines = f.read().strip().split("\n")[-20:]
                from kivy.core.clipboard import Clipboard
                Clipboard.copy("\n".join(lines)); self.say("скопійовано рядків: %d" % len(lines), GREEN)
            except Exception:
                self.say("зібраних стратегій поки немає", DIM)

        # ── вкладка НАЛАШТУВАННЯ
        def _build_settings(self):
            sc = Screen(name="set"); sv, col = column(); self.fields = {}

            def field(key, label, password=False, hint=""):
                col.add_widget(mk_label(label, 12, DIM))
                ti = mk_input(self.cfg.get(key, ""), hint, password)
                self.fields[key] = ti; col.add_widget(ti)
            col.add_widget(mk_label("AI", 13, GREEN, True))
            col.add_widget(mk_label("провайдер", 12, DIM))
            self.prov = Spinner(text=self.cfg.get("provider", "gemini"), values=list(PROVIDER_DEFAULTS), size_hint_y=None,
                                height=dp(44), background_normal="", background_color=PANEL, color=WHITE)
            col.add_widget(self.prov)
            field("ai_key", "ключ API", True, "AIza… / sk-…"); field("ai_model", "модель (порожньо = за замовчуванням)")
            col.add_widget(mk_label("TELEGRAM", 13, GREEN, True))
            field("tg_token", "токен бота", True); field("tg_chat", "ID каналу (@назва або -100…)")
            field("channel_link", "посилання на канал"); field("channel_label", "підпис перед посиланням")
            col.add_widget(mk_label("ВИЖИМКА", 13, GREEN, True))
            field("post_time", "час вижимок (ГГ:ХХ, можна кілька через кому)", hint="15:00, 20:00")
            col.add_widget(mk_label("режим", 12, DIM))
            self.mode = Spinner(text="з підтвердженням" if self.cfg.get("mode") == "confirm" else "самій",
                                values=["з підтвердженням", "самій"], size_hint_y=None, height=dp(44),
                                background_normal="", background_color=PANEL, color=WHITE)
            col.add_widget(self.mode)
            field("max_news", "скільки новин брати"); field("min_chars", "мін. символів"); field("max_chars", "макс. символів")
            field("tone", "тон"); field("footer", "підпис-застереження в кінці посту")
            col.add_widget(mk_label("картинка до вижимки (фото з новини, із зазначенням джерела)", 12, DIM))
            self.nimg = Spinner(text="так" if self.cfg.get("news_image", True) else "ні", values=["так", "ні"],
                                size_hint_y=None, height=dp(44), background_normal="", background_color=PANEL, color=WHITE)
            col.add_widget(self.nimg)
            col.add_widget(mk_label("MINI APP У КАНАЛІ", 13, GREEN, True))
            field("app_link", "посилання на Mini App (https://t.me/бот/назва або інше)", hint="https://t.me/Asteriamediaget_bot/asteria")
            field("banner_text", "текст банера"); field("banner_btn", "напис на кнопці"); field("banner_image", "картинка банера (посилання на .png/.jpg, порожньо = без картинки)")
            col.add_widget(mk_btn("ОПУБЛІКУВАТИ БАНЕР І ЗАКРІПИТИ", self.banner_go, "cyan"))
            col.add_widget(mk_label("ЕКРАН СПОКОЮ (AMOLED)", 13, GREEN, True))
            field("saver_min", "через скільки хвилин бездіяльності (0 = вимкнено)")
            col.add_widget(mk_btn("ЗБЕРЕГТИ", self.save_settings, "primary"))
            col.add_widget(mk_btn("ПЕРЕВІРИТИ AI", self.test_ai, "cyan"))
            col.add_widget(mk_btn("ПЕРЕВІРИТИ БОТА", self.test_bot, "cyan"))
            col.add_widget(mk_btn("ЕКРАН СПОКОЮ ЗАРАЗ", lambda: self.saver.open(), "card"))
            col.add_widget(mk_btn("ВИНЯТОК З ОПТИМІЗАЦІЇ БАТАРЕЇ", android_battery_exemption, "card"))
            sc.add_widget(sv); self.sm.add_widget(sc)

        def save_settings(self, quiet=False):
            c = dict(self.cfg)
            for k, w in self.fields.items():
                v = w.text.strip()
                if k in ("max_news", "min_chars", "max_chars", "saver_min"):
                    try:
                        v = int(v)
                    except ValueError:
                        v = DEFAULT_CFG.get(k, 0)
                c[k] = v
            c["provider"] = self.prov.text
            c["mode"] = "confirm" if self.mode.text.startswith("з") else "auto"
            c["news_image"] = self.nimg.text == "так"
            c["post_time"] = ", ".join(parse_times(c.get("post_time", ""))) or "15:00, 20:00"
            if c["min_chars"] > c["max_chars"]:
                c["min_chars"], c["max_chars"] = c["max_chars"], c["min_chars"]
            c["with_image"] = False
            self.cfg = c; ok = save_cfg(c); self.refresh_label()
            try:
                self.srv.app_link = (c.get("app_link") or "").strip()
            except Exception:
                pass
            if not quiet:
                self.say("✅ збережено" if ok else "⚠ не вдалося записати файл", GREEN if ok else RED)

        def test_ai(self):
            self.save_settings(True); self.say("перевіряю AI…", CYAN); cfg = dict(self.cfg)

            def work():
                t, err = ai_complete(cfg, "Відповідай одним словом: ок", max_tokens=20)
                self.ui(self.say, ("✅ AI відповідає: " + t[:30]) if not err else "⚠ " + err, GREEN if not err else RED)
            self.bg(work)

        def banner_go(self):
            self.save_settings(True); cfg = dict(self.cfg); self.say("публікую банер…", CYAN)

            def work():
                ok, msg, mid = post_banner(cfg, True)
                if ok and mid:
                    try:
                        archive_put("📌 Банер Mini App\n\n" + cfg.get("banner_text", ""), "own", True, mid=mid)
                    except Exception:
                        pass
                self.ui(self.say, ("✅ " if ok else "⚠ ") + msg, GREEN if ok else RED)
            self.bg(work)

        def test_bot(self):
            self.save_settings(True); self.say("перевіряю бота…", CYAN); tok = self.cfg.get("tg_token", "")

            def work():
                ok, msg = check_bot(tok)
                self.ui(self.say, ("✅ бот " + msg) if ok else "⚠ " + msg, GREEN if ok else RED)
            self.bg(work)

        # ── розклад і екран спокою
        def _sched_tick(self, dt):
            try:
                now = datetime.now(); today = now.strftime("%Y-%m-%d")
                rs = self.state.get("run_slots") or {}
                done = rs.get("s", []) if rs.get("d") == today else []
                slot = due_slot(now, self.cfg.get("post_time", ""), done)
                if slot and "digest" not in self.busy:
                    if rs.get("d") != today:
                        rs = {"d": today, "s": []}
                    rs["s"].append(slot); self.state["run_slots"] = rs; save_state(self.state)
                    self.say("розклад %s: готую вижимку…" % slot, CYAN)
                    self.make_digest(slot)
            except Exception as e:
                print("sched:", e)

        def _idle_tick(self, dt):
            try:
                mins = float(self.cfg.get("saver_min", 5) or 0)
            except (TypeError, ValueError):
                mins = 0
            if mins > 0 and not self.saver._window and time.monotonic() - self.last_act > mins * 60:
                self.saver.open()

    MediaApp().run()


if __name__ == "__main__":
    run_app()
