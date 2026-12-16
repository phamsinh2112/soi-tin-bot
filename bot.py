#!/usr/bin/env python3
"""Bot Telegram đăng tin thị trường: ảnh banner (tiêu đề + ngày giờ + ảnh gốc của tin)
kèm nội dung tóm tắt dưới 300 từ. Không chèn link Telegram nào vào ảnh."""
from __future__ import annotations

import calendar
import html
import io
import json
import os
import re
import sys
import textwrap
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- cấu hình
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")          # @tenkenh hoặc -100xxxxxxxxxx
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")  # tuỳ chọn: tóm tắt tiếng Việt
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")
INTERVAL_MIN = int(os.getenv("INTERVAL_MIN", "120"))     # 2 giờ / bài
MAX_PER_CYCLE = int(os.getenv("MAX_PER_CYCLE", "1"))      # 1 tin / vòng
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Ho_Chi_Minh"))
FONT_PATH = os.getenv("FONT_PATH")                # font Bold hỗ trợ tiếng Việt
# CHẾ ĐỘ THỬ (chạy trên máy): INTERVAL_SEC=15 -> 15 giây/vòng; MAX_POSTS=5 -> dừng sau 5 bài;
# TEST_MODE=1 -> không ghi seen.json (không ảnh hưởng bot trên GitHub)
INTERVAL_SEC = int(os.getenv("INTERVAL_SEC", "0"))
MAX_POSTS = int(os.getenv("MAX_POSTS", "0"))
TEST_MODE = os.getenv("TEST_MODE") == "1"
POSTED = 0
STOP_AFTER_MIN = int(os.getenv("STOP_AFTER_MIN", "0"))   # tự thoát sau N phút (dùng cho GitHub Actions chạy liên tục)
START_TS = time.time()
MAX_WORDS = 280
CAPTION_LIMIT = 1000   # Telegram: caption ảnh tối đa 1024 ký tự (bot không gửi được dài hơn)
GREEN = (46, 230, 110)  # màu ngày giờ trên banner
BOLD_FONT = Path(__file__).with_name("fonts") / "BeVietnamPro-Black.ttf"
SEEN_FILE = Path(__file__).with_name("seen.json")
UA = {"User-Agent": "Mozilla/5.0 (compatible; MarketNewsBot/1.0)"}

# TÍN HIỆU: chỉ lấy tiêu đề để biết tin nóng (Investing không cho đọc thân bài/ảnh).
SIGNAL_FEEDS = {
    "Investing.com": [
        "https://www.investing.com/rss/news_1.rss",    # tin chung
        "https://www.investing.com/rss/news_11.rss",   # hàng hóa
        "https://www.investing.com/rss/news_14.rss",   # kinh tế
        "https://www.investing.com/rss/news_95.rss",   # chỉ báo kinh tế
        "https://www.investing.com/rss/news_301.rss",  # crypto
    ],
}
# THÂN BÀI + ẢNH: bot tìm bài cùng chủ đề ở các nguồn này.
BODY_FEEDS = {
    "FXStreet": "https://www.fxstreet.com/rss/news",
    "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "CNBC Markets": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
    "CNBC World": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362",
    "OilPrice": "https://oilprice.com/rss/main",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "FXEmpire": "https://www.fxempire.com/api/v1/en/articles/rss/news",
    "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
}
# CHẾ ĐỘ KHÔNG CẦN API KEY: lấy thẳng tin tiếng Việt từ các báo Việt, lọc theo vàng/BTC/USD.
VN_FEEDS = {
    "Vietstock Vàng": "https://vietstock.vn/759/hang-hoa/vang-va-kim-loai-quy.rss",
    "CafeF Tài chính QT": "https://cafef.vn/tai-chinh-quoc-te.rss",
    "CafeF Vĩ mô": "https://cafef.vn/vi-mo-dau-tu.rss",
    "VnExpress Kinh doanh": "https://vnexpress.net/rss/kinh-doanh.rss",
    "VnExpress Thế giới": "https://vnexpress.net/rss/the-gioi.rss",
    "Tuổi Trẻ Thế giới": "https://tuoitre.vn/rss/the-gioi.rss",
    "VietnamNet Thế giới": "https://vietnamnet.vn/rss/the-gioi.rss",
    "BeInCrypto VN": "https://vn.beincrypto.com/feed/",
}
MAX_AGE_HOURS = int(os.getenv("MAX_AGE_HOURS", "36"))   # chỉ đăng tin mới trong 36 giờ qua
PENDING_HOURS = int(os.getenv("PENDING_HOURS", "6"))   # chờ bài khớp tối đa bao lâu
MIN_SHARED = 3                                          # số từ khoá chung tối thiểu

# Bộ lọc: tin phải chứa ít nhất 1 từ khoá (không phân biệt hoa thường)
# trong tiêu đề hoặc mô tả. Sửa danh sách này để mở rộng/thu hẹp chủ đề.
KEYWORDS = [
    # kim loại & năng lượng
    "gold", "silver", "xau", "xag", "platinum", "copper", "crude", "brent", "wti", "oil", "opec",
    "natural gas", "vàng", "giá bạc", "dầu thô", "giá dầu", "giá đồng", "kim loại quý", "xăng dầu",
    # tiền tệ / forex
    "forex", "fx", "dollar", "usd", "dxy", "euro", "eur/", "yen", "jpy", "yuan", "cny", "renminbi",
    "sterling", "gbp", "aud", "cad", "chf", "currency", "exchange rate", "đô la", "đồng usd", "tỷ giá",
    "nhân dân tệ", "yên nhật",
    # ngân hàng trung ương, vĩ mô
    "fed", "federal reserve", "powell", "fomc", "ecb", "boj", "bank of japan", "pboc", "boe",
    "interest rate", "rate cut", "rate hike", "inflation", "cpi", "pce", "nonfarm", "payroll",
    "gdp", "treasury", "yield", "tariff", "trade war", "recession", "jobless", "pmi", "retail sales",
    "lãi suất", "lạm phát", "thuế quan", "trái phiếu", "gdp", "việc làm phi nông nghiệp",
    # thị trường
    "stocks", "s&p 500", "nasdaq", "dow", "nikkei", "shanghai", "hang seng", "bitcoin", "wall street",
    "chứng khoán", "cổ phiếu mỹ", "phố wall",
    # quốc gia: chỉ tính khi đi kèm chủ đề kinh tế
    "us economy", "chinese economy", "china economy", "japan economy", "eurozone", "kinh tế mỹ",
    "kinh tế trung quốc", "kinh tế nhật", "nền kinh tế",
]
# Loại tin không liên quan dù có từ khoá (đời sống, giải trí…)
BLOCKLIST = ["horoscope", "recipe", "celebrity", "lottery", "football", "my brother", "my mother",
             "my husband", "my wife", "my daughter", "my son", "hàng quán", "giải trí", "world cup", "sports",
             "di chúc", "tỷ phú", "phá sản", "nvidia", "netflix", "battery", "social support"]


# CHỦ ĐỀ ƯU TIÊN: vàng, BTC/crypto, đồng USD (+ yếu tố tác động: Fed, lạm phát, lợi suất…)
# BẬC 1 (ưu tiên cao nhất): vàng, bạc, dầu, đồng đô la
TIER1 = ["gold", "bullion", "xau", "silver", "xag", "oil", "crude", "brent", "wti", "dollar", "usd",
         "dxy", "greenback", "vàng", "giá bạc", "kim loại quý", "giá dầu", "dầu thô", "xăng dầu",
         "dầu brent", "đô la", "đồng usd"]
# BẬC 2: crypto + yếu tố tác động tới vàng/USD
TIER2 = ["bitcoin", "btc", "crypto", "ethereum", "tiền số", "tiền mã hóa", "fed", "fomc", "powell",
         "rate cut", "rate hike", "interest rate", "inflation", "cpi", "pce", "nonfarm", "payroll",
         "treasury", "yield", "tariff", "safe haven", "etf", "lãi suất", "lạm phát", "thuế quan",
         "trái phiếu"]
# BẬC 3 (dự phòng): kinh tế, chiến tranh, địa chính trị thế giới
TIER3 = ["war", "conflict", "sanction", "sanctions", "iran", "russia", "ukraine", "israel", "gaza",
         "china", "trade", "economy", "economic", "recession", "gdp", "stock", "stocks",
         "wall street", "markets", "opec", "central bank", "ceasefire", "chiến tranh", "xung đột",
         "trừng phạt", "kinh tế", "chứng khoán", "thị trường", "ngân hàng trung ương", "đình chiến",
         "căng thẳng", "nga", "ukraine", "trung đông", "trung quốc", "nhật bản"]
PRIMARY, SECONDARY = TIER1, TIER2   # tên cũ, giữ để tương thích


def _hit(t: str, k: str) -> bool:
    return re.search(rf"(?<![^\W\d_]){re.escape(k)}(?![^\W\d_])", t) is not None


def topic_score(title: str) -> int:
    t = f" {title} ".lower()
    # "12 tỷ USD", "$5 million"… chỉ là đơn vị tiền, không phải tin về đồng USD
    t = re.sub(r"(\d|tỷ|triệu|nghìn|ngàn|billion|million|trillion)\s*(usd|đô la)(?![^\W\d_])", " ", t)
    return (100 * sum(_hit(t, k) for k in TIER1) + 30 * sum(_hit(t, k) for k in TIER2)
            + 10 * sum(_hit(t, k) for k in TIER3))


def is_priority(title: str) -> bool:
    t = f" {title} ".lower()
    if any(b in t for b in BLOCKLIST):
        return False
    return topic_score(title) > 0


def is_relevant(title: str, summary: str) -> bool:
    text = f" {title} {summary} ".lower()
    if any(b in text for b in BLOCKLIST):
        return False
    return any(re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", text) for k in KEYWORDS)


# ---------------------------------------------------------------- tiện ích
def load_seen() -> set:
    return set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()


def save_seen(seen: set) -> None:
    SEEN_FILE.write_text(json.dumps(sorted(seen)[-3000:]))


def clean_html(html: str) -> str:
    return re.sub(r"\s+", " ", BeautifulSoup(html or "", "html.parser").get_text(" ")).strip()


def limit_words(text: str, n: int = MAX_WORDS) -> str:
    words = text.split()
    return text if len(words) <= n else " ".join(words[:n]).rstrip(",.;:") + "…"


def upscale_url(u: str) -> str:
    # CafeF: /zoom/600_315/ -> bản lớn hơn
    u = re.sub(r"/ace/standard/\d+/", "/ace/standard/976/", u)  # BBC
    return re.sub(r"/zoom/\d+_\d+/", "/zoom/1200_630/", u)


def find_image_url(entry) -> str | None:
    """Lấy đúng ảnh gốc của bài: media tag -> enclosure -> <img> trong nội dung -> og:image."""
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key, []) or []:
            if m.get("url"):
                return m["url"]
    for link in entry.get("links", []):
        if link.get("type", "").startswith("image") and link.get("href"):
            return link["href"]
    html = " ".join(
        [entry.get("summary", "")] + [c.get("value", "") for c in entry.get("content", [])]
    )
    img = BeautifulSoup(html, "html.parser").find("img")
    if img and img.get("src"):
        return img["src"]
    try:
        page = requests.get(entry.link, headers=UA, timeout=15).text
        og = BeautifulSoup(page, "html.parser").find("meta", property="og:image")
        return og["content"] if og and og.get("content") else None
    except requests.RequestException:
        return None


def fetch_article_text(url: str) -> str:
    try:
        soup = BeautifulSoup(requests.get(url, headers=UA, timeout=15).text, "html.parser")
        return " ".join(p.get_text(" ", strip=True) for p in soup.find_all("p"))[:6000]
    except requests.RequestException:
        return ""


# ---------------------------------------------------------------- Claude: dịch + tóm tắt
def claude(prompt: str, max_tokens: int = 700) -> str:
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": CLAUDE_MODEL, "max_tokens": max_tokens,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["content"][0]["text"].strip()


def translate_title(title: str) -> str:
    return claude("Dịch tiêu đề tin tài chính sau sang tiếng Việt ngắn gọn, tự nhiên, "
                  f"giữ nguyên mã/ký hiệu (XAU/USD, Fed, S&P 500…). Chỉ trả về bản dịch:\n{title}", 150)


def summarize(headline: str, article_title: str, raw: str) -> str | None:
    """Tóm tắt tiếng Việt từ bài tham chiếu. Trả None nếu bài không cùng sự kiện với tiêu đề."""
    out = claude(
        f"Tiêu đề tin nóng: {headline}\n\nBài tham chiếu: {article_title}\n{raw}\n\n"
        "Nếu bài tham chiếu KHÔNG nói về cùng sự kiện/chủ đề với tiêu đề tin nóng, "
        "chỉ trả về đúng một từ: SKIP.\n"
        "Ngược lại, viết tóm tắt tiếng Việt khoảng 120-150 từ (tối đa 750 ký tự), giọng báo chí trung lập, "
        "nêu số liệu chính. CHỈ dùng thông tin có trong bài tham chiếu, không bịa, không khuyên "
        "mua/bán. Chỉ trả về nội dung tóm tắt.")
    return None if out.upper().startswith("SKIP") else limit_words(out)


# ---------------------------------------------------------------- ghép tin
STOP = set("""the a an and or of to in on at for with as by from is are was were be been it its this that
these those after before over under into amid than more less new says say said will would could may might
has have had not but up down out off per vs about against between during while who what when where why how
all one two three their his her they them you your our us""".split())
SYN = {"greenback": "dollar", "usd": "dollar", "buck": "dollar", "bullion": "gold", "xau": "gold",
       "xag": "silver", "crude": "oil", "brent": "oil", "wti": "oil", "yuan": "yuan", "cny": "yuan",
       "renminbi": "yuan", "jpy": "yen", "eur": "euro", "gbp": "sterling", "pound": "sterling",
       "federal": "fed", "reserve": "fed", "powell": "fed", "prices": "price", "stocks": "stock",
       "shares": "stock", "equities": "stock", "yields": "yield", "rates": "rate", "tariffs": "tariff"}


def tokens(text: str) -> set:
    text = text.lower().replace("u.s.", "us").replace("s&p", "sp")
    out = set()
    for w in re.findall(r"[a-z0-9]+", text):
        if w in STOP or len(w) < 3:
            continue
        w = SYN.get(w, w)
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(SYN.get(w, w))
    return out


def match_score(sig_tokens: set, entry) -> tuple:
    t_tok = tokens(clean_html(entry.title))
    all_tok = t_tok | tokens(clean_html(entry.get("summary", "")))
    shared_title, shared_all = len(sig_tokens & t_tok), len(sig_tokens & all_tok)
    ok = (shared_all >= MIN_SHARED and shared_title >= 2
          and shared_all / max(len(sig_tokens), 1) >= 0.5)
    return ok, shared_all + shared_title


def find_matches(headline: str, body: list, used: set) -> list:
    sig = tokens(headline)
    res = []
    for source, e in body:
        if (e.get("id") or e.link) in used:
            continue
        ok, score = match_score(sig, e)
        if ok:
            res.append((score, source, e))
    return sorted(res, key=lambda x: -x[0])


# ---------------------------------------------------------------- banner
def load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [FONT_PATH, str(BOLD_FONT), "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                  "/Library/Fonts/Arial Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "C:/Windows/Fonts/arialbd.ttf"]
    for p in candidates:
        if p and Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def make_banner(image_url: str, title: str, when: datetime) -> bytes:
    W, H = 1280, 720
    resp = requests.get(upscale_url(image_url), headers=UA, timeout=20)
    if resp.status_code != 200:
        resp = requests.get(image_url, headers=UA, timeout=20)
    src = Image.open(io.BytesIO(resp.content)).convert("RGB")
    # cắt giữa để lấp đầy khung, giữ nguyên ảnh gốc của tin
    scale = max(W / src.width, H / src.height)
    src = src.resize((round(src.width * scale), round(src.height * scale)), Image.LANCZOS)
    left, top = (src.width - W) // 2, (src.height - H) // 2
    img = src.crop((left, top, left + W, top + H)).convert("RGBA")

    # lớp tối dần ở đáy để chữ dễ đọc
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(H // 3, H):
        gd.line([(0, y), (W, y)], fill=(0, 0, 0, int(235 * (y - H // 3) / (H - H // 3))))
    for y in range(0, 170):  # lớp tối nhẹ phía trên cho nhãn + ngày giờ
        gd.line([(0, y), (W, y)], fill=(0, 0, 0, int(170 * (1 - y / 170))))
    img = Image.alpha_composite(img, grad)
    d = ImageDraw.Draw(img)

    # nhãn BREAKING NEWS
    f_tag, f_date, f_title = load_font(26), load_font(30), load_font(46)
    d.polygon([(40, 40), (320, 40), (305, 88), (40, 88)], fill=(220, 30, 30))
    d.text((62, 50), "BREAKING NEWS", font=f_tag, fill="white")

    # ngày giờ góc phải
    day = when.strftime("%A").upper()
    stamp = when.strftime("%d/%m/%Y  %H:%M")
    d.rectangle([W - 40 - 4, 40, W - 40, 100], fill=GREEN)
    d.text((W - 60, 40), day, font=f_tag, fill=GREEN, anchor="ra", stroke_width=2, stroke_fill="black")
    d.text((W - 60, 68), stamp, font=f_date, fill=GREEN, anchor="ra", stroke_width=2, stroke_fill="black")

    # tiêu đề
    lines, cur = [], ""
    for w in title.upper().split():
        t = (cur + " " + w).strip()
        if f_title.getlength(t) <= W - 100:
            cur = t
        else:
            lines.append(cur)
            cur = w
    lines = (lines + [cur])[:3]
    y = H - 50 - len(lines) * 62
    for ln in lines:
        d.text((50, y), ln, font=f_title, fill="white")
        y += 62

    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


ALERT_BG = Path(__file__).with_name("assets") / "banner.jpg"
SERIF_FONTS = [str(Path(__file__).with_name("fonts") / "alert.ttf"),
               "/System/Library/Fonts/Supplemental/Baskerville.ttc"]


def alert_font(size: int) -> ImageFont.FreeTypeFont:
    for p in SERIF_FONTS:
        if Path(p).exists():
            return ImageFont.truetype(p, size, index=4) if p.endswith(".ttc") else ImageFont.truetype(p, size)
    return load_font(size)          # dự phòng: Be Vietnam Pro Black


def make_alert_banner(items: list, t: datetime, mins: int) -> bytes:
    """Banner TIN MẠNH: nền Sói Đọc Nến làm mờ, chữ vàng ở giữa, ngày giờ bạc. items = [(tên, dự báo, kỳ trước)]."""
    from PIL import ImageFilter
    W, H = 1280, 720
    sharp = Image.open(ALERT_BG).convert("RGB").resize((W, H), Image.LANCZOS).convert("RGBA")
    bg = sharp.filter(ImageFilter.GaussianBlur(7))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rectangle([40, 30, 680, 200], fill=255)      # giữ logo nét
    bg.paste(sharp, (0, 0), mask.filter(ImageFilter.GaussianBlur(14)))
    bg = Image.alpha_composite(bg, Image.new("RGBA", (W, H), (0, 0, 0, 110)))

    def paint(text, font, xy, kind, anchor="ma"):
        nonlocal bg
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).text(xy, text, font=font, fill=255, anchor=anchor)
        bb = m.getbbox()
        if not bb:
            return
        grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(grad)
        for y in range(bb[1], bb[3] + 1):
            k = (y - bb[1]) / max(1, bb[3] - bb[1])
            if kind == "gold":
                c = (int(255 - 45 * k), int(226 - 86 * k), int(140 - 90 * k), 255)
            else:   # bạc
                v = max(150, int(250 - 120 * abs(k - 0.35)))
                c = (v, v, min(255, v + 6), 255)
            gd.line([(0, y), (W, y)], fill=c)
        glow = m.filter(ImageFilter.GaussianBlur(10)).point(lambda a: int(a * 0.9))
        bg.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (0, 0), glow)
        bg.paste(grad, (0, 0), m)

    days = ["THỨ HAI", "THỨ BA", "THỨ TƯ", "THỨ NĂM", "THỨ SÁU", "THỨ BẢY", "CHỦ NHẬT"]
    paint(days[t.weekday()], alert_font(26), (W - 50, 44), "silver", "ra")
    paint(t.strftime("%d/%m/%Y  %H:%M"), alert_font(32), (W - 50, 76), "silver", "ra")

    shown = items[:2]
    rows = 2 + 2 * len(shown)
    y = max(190, (H - (110 + 70 + len(shown) * 120)) // 2 + 40)
    paint("TIN MẠNH", alert_font(120), (W // 2, y - 20), "gold")
    paint(f"CÒN {mins} PHÚT NỮA CÔNG BỐ", alert_font(46), (W // 2, y + 120), "gold")
    y += 215
    for name, fc, pv in shown:
        paint(name.upper(), alert_font(44), (W // 2, y), "gold")
        paint(f"Dự báo {fc}   ·   Kỳ trước {pv}", alert_font(34), (W // 2, y + 56), "gold")
        y += 120
    out = io.BytesIO()
    bg.convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


# ---------------------------------------------------------------- Telegram
def tg(method: str, **kw):
    r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", timeout=60, **kw)
    r.raise_for_status()
    return r.json()


def build_caption(title: str, body: str) -> str:
    """<b>TIÊU ĐỀ IN HOA</b> + nội dung, vừa trong giới hạn caption, cắt ở cuối câu."""
    esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    head = f"<b>{esc(title.upper())}</b>\n\n"
    room = CAPTION_LIMIT - len(head)
    text = esc(body)
    if len(text) > room:
        cut = text[:room]
        end = max(cut.rfind(". "), cut.rfind("."), cut.rfind("; "))
        text = cut[:end + 1] if end > room * 0.5 else cut.rstrip() + "…"
    return head + text


def post_news(banner: bytes, title: str, body: str) -> None:
    global POSTED
    # 1 tin nhắn duy nhất: ảnh + (tiêu đề in hoa, nội dung) trong caption
    tg("sendPhoto", data={"chat_id": CHAT_ID, "parse_mode": "HTML",
                          "caption": build_caption(title, body)},
       files={"photo": ("news.jpg", banner, "image/jpeg")})
    POSTED += 1


# ---------------------------------------------------------------- vòng lặp
DRY = "--dry" in sys.argv


def is_fresh(e) -> bool:
    t = e.get("published_parsed") or e.get("updated_parsed")
    return True if not t else (time.time() - calendar.timegm(t)) < MAX_AGE_HOURS * 3600


def load_state() -> dict:
    if SEEN_FILE.exists():
        d = json.loads(SEEN_FILE.read_text())
        if isinstance(d, dict) and d.get("v") == 2:
            return {"v": 2, "seen": d.get("seen", []), "pending": d.get("pending", {}),
                    "used": d.get("used", []), "alerted": d.get("alerted", []),
                    "last_news": d.get("last_news", 0)}
    return {"v": 2, "seen": [], "pending": {}, "used": [], "alerted": [], "last_news": 0}


def save_state(st: dict) -> None:
    if DRY or TEST_MODE:
        return
    st["seen"], st["used"] = st["seen"][-3000:], st["used"][-3000:]
    st["alerted"] = st["alerted"][-200:]
    SEEN_FILE.write_text(json.dumps(st, ensure_ascii=False))


def collect_body() -> list:
    body = []
    for source, url in BODY_FEEDS.items():
        try:
            f = feedparser.parse(url, agent=UA["User-Agent"])
        except Exception as e:
            print(f"[{source}] lỗi feed: {e}")
            continue
        body += [(source, e) for e in f.entries[:30]]
    return body


def collect_signals() -> list:
    sigs = []
    for source, urls in SIGNAL_FEEDS.items():
        for url in urls:
            try:
                f = feedparser.parse(url, agent=UA["User-Agent"])
            except Exception as e:
                print(f"[{source}] lỗi feed: {e}")
                continue
            sigs += [e for e in f.entries[:15]]
    return sigs


def run_cycle(st: dict, first_run: bool) -> None:
    seen, used = set(st["seen"]), set(st["used"])
    now = time.time()
    # 1) tín hiệu mới từ Investing -> hàng chờ
    for e in collect_signals():
        uid = e.get("id") or e.link
        if uid in seen:
            continue
        seen.add(uid)
        st["seen"].append(uid)
        title = clean_html(e.title)
        if is_fresh(e) and is_priority(title):
            st["pending"][uid] = {"title": title, "link": e.link, "ts": now}
    # 2) ghép với bài ở nguồn khác
    body = collect_body()
    posted = 0
    for uid, sig in sorted(st["pending"].items(),
                           key=lambda kv: (-topic_score(kv[1]["title"]), -kv[1]["ts"])):
        if now - sig["ts"] > PENDING_HOURS * 3600:
            del st["pending"][uid]
            print(f"Hết hạn, bỏ qua: {sig['title']}")
            continue
        if posted >= MAX_PER_CYCLE:
            break
        for score, source, e in find_matches(sig["title"], body, used)[:3]:
            img_url = find_image_url(e)
            if not img_url:
                continue
            raw = clean_html(e.get("summary", ""))
            if len(raw.split()) < 80:
                raw = fetch_article_text(e.link) or raw
            if DRY:
                print(f"\n[KHỚP] Investing: {sig['title']}\n   <- {source}: {clean_html(e.title)}"
                      f" (điểm {score})\n   ảnh: {img_url}")
                break
            try:
                text = summarize(sig["title"], clean_html(e.title), raw)
                if text is None:
                    continue            # Claude xác nhận bài không cùng sự kiện
                title = translate_title(sig["title"])
                banner = make_banner(img_url, title, datetime.now(TZ))
                post_news(banner, title, text)
                used.add(e.get("id") or e.link)
                st["used"].append(e.get("id") or e.link)
                del st["pending"][uid]
                posted += 1
                print(f"Đã đăng: {title}  (tin: Investing, bài: {source})")
                time.sleep(3)
                break
            except Exception as ex:
                print(f"Lỗi khi đăng '{sig['title']}': {ex}")
    if posted == 0 and not DRY:
        print("Không có tin ghép được: dùng tin tiếng Việt dự phòng.")
        run_cycle_nokey(st)


def run_cycle_nokey(st: dict, first_run: bool = False) -> bool:
    """Không dùng Claude: đăng thẳng tin tiếng Việt, chọn tin ưu tiên cao nhất trong 36 giờ qua.
    Trả về True nếu đã đăng."""
    seen = set(st["seen"])
    cands = []
    for source, url in VN_FEEDS.items():
        try:
            f = feedparser.parse(url, agent=UA["User-Agent"])
        except Exception as e:
            print(f"[{source}] lỗi feed: {e}")
            continue
        for e in f.entries[:25]:
            uid = e.get("id") or e.link
            title = clean_html(e.title)
            if uid in seen or not is_fresh(e) or not is_priority(title):
                continue
            t = e.get("published_parsed")
            cands.append((topic_score(title), calendar.timegm(t) if t else 0, source, e, title, uid))
    cands.sort(key=lambda x: (-x[0], -x[1]))
    for score, _, source, e, title, uid in cands[:6]:
        img_url = find_image_url(e)
        if not img_url:
            st["seen"].append(uid)          # không có ảnh: bỏ, đừng thử lại
            continue
        raw = clean_html(e.get("summary", ""))
        if len(raw.split()) < 40:
            raw = fetch_article_text(e.link) or raw
        if DRY:
            print(f"\n[TIN VN] điểm {score} | {source}: {title}\n   ảnh: {img_url}\n   nội dung: {raw[:160]}")
            continue
        try:
            banner = make_banner(img_url, title, datetime.now(TZ))
            post_news(banner, title, raw)
            st["seen"].append(uid)
            print(f"Đã đăng: {title} ({source}, điểm {score})")
            return True
        except Exception as ex:
            print(f"Lỗi khi đăng '{title}': {ex}")
    if not DRY:
        print("Không có tin phù hợp để đăng lần này.")
    return False


# ---------------------------------------------------------------- lịch kinh tế (Forex Factory)
CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
ALERT_MIN = int(os.getenv("ALERT_MIN", "15"))   # báo trước bao nhiêu phút
CAL = {"ts": 0, "events": []}
VN_TITLE = {"Core PPI m/m": "PPI lõi (tháng)", "PPI m/m": "PPI - giá sản xuất (tháng)",
            "Core CPI m/m": "CPI lõi (tháng)", "CPI m/m": "CPI - lạm phát (tháng)", "CPI y/y": "CPI - lạm phát (năm)",
            "Retail Sales m/m": "Doanh số bán lẻ (tháng)", "Core Retail Sales m/m": "Doanh số bán lẻ lõi (tháng)",
            "Non-Farm Employment Change": "Bảng lương phi nông nghiệp (NFP)", "Unemployment Rate": "Tỷ lệ thất nghiệp",
            "Federal Funds Rate": "Quyết định lãi suất Fed", "FOMC Statement": "Tuyên bố FOMC",
            "FOMC Press Conference": "Họp báo FOMC", "Unemployment Claims": "Đơn xin trợ cấp thất nghiệp",
            "Advance GDP q/q": "GDP sơ bộ (quý)", "Final GDP q/q": "GDP cuối cùng (quý)",
            "ISM Manufacturing PMI": "PMI sản xuất ISM", "ISM Services PMI": "PMI dịch vụ ISM",
            "Core PCE Price Index m/m": "PCE lõi (tháng)", "ADP Non-Farm Employment Change": "Việc làm ADP"}


def load_calendar() -> list:
    if time.time() - CAL["ts"] > 1800:
        CAL["ts"] = time.time()           # lỗi cũng đợi 30 phút mới thử lại (tránh bị chặn)
        try:
            r = requests.get(CAL_URL, headers=UA, timeout=20)
            r.raise_for_status()
            CAL["events"] = [e for e in r.json() if e.get("country") == "USD" and e.get("impact") == "High"]
            print(f"Lịch kinh tế: {len(CAL['events'])} tin đỏ USD trong tuần.")
        except Exception as e:
            print(f"Lỗi tải lịch kinh tế: {e}")
    return CAL["events"]


def check_calendar(st: dict) -> None:
    now = datetime.now(TZ)
    groups = {}
    for e in load_calendar():
        try:
            t = datetime.fromisoformat(e["date"])
        except Exception:
            continue
        mins = (t - now).total_seconds() / 60
        if 0 < mins <= ALERT_MIN and e["date"] not in st["alerted"]:
            groups.setdefault(e["date"], []).append((t, e))
    for key, items in groups.items():
        t = items[0][0].astimezone(TZ)
        mins = max(1, round((t - now).total_seconds() / 60))
        lines = [f"🔴 <b>TIN MẠNH: CÒN {mins} PHÚT NỮA SẼ CÔNG BỐ</b>",
                 f"⏰ {t:%H:%M} (giờ VN) - {t:%d/%m/%Y}", ""]
        inverse = False
        for _, e in items:
            ti = e.get("title", "")
            inverse |= "Unemployment" in ti or "Jobless" in ti
            lines.append(f"📊 <b>{html.escape(VN_TITLE.get(ti, ti))}</b>")
            lines.append(f"   • Thị trường dự báo: <b>{html.escape(e.get('forecast') or 'chưa có')}</b>")
            lines.append(f"   • Kỳ trước: {html.escape(e.get('previous') or 'chưa có')}")
        if inverse:
            lines += ["", "Số liệu tốt hơn dự báo (thất nghiệp thấp hơn) thường hỗ trợ USD, gây áp lực lên vàng, BTC; kém hơn thì ngược lại."]
        else:
            lines += ["", "Số liệu cao hơn dự báo thường hỗ trợ USD, gây áp lực lên vàng, BTC; thấp hơn dự báo thì ngược lại. Biến động mạnh quanh giờ ra tin, anh em chú ý quản lý vốn."]
        text = "\n".join(lines)
        rows = [(VN_TITLE.get(e.get("title", ""), e.get("title", "")), e.get("forecast") or "chưa có",
                 e.get("previous") or "chưa có") for _, e in items]
        try:
            banner = make_alert_banner(rows, t, mins)
        except Exception as ex:
            print(f"Lỗi vẽ banner tin đỏ: {ex}")
            banner = None
        if DRY:
            print(text)
            if banner:
                Path("alert_test.jpg").write_bytes(banner)
        elif banner:
            tg("sendPhoto", data={"chat_id": CHAT_ID, "parse_mode": "HTML", "caption": text[:1020]},
               files={"photo": ("alert.jpg", banner, "image/jpeg")})
        else:
            tg("sendMessage", data={"chat_id": CHAT_ID, "parse_mode": "HTML", "text": text})
        st["alerted"].append(key)
        save_state(st)


def main() -> None:
    if not DRY and not (BOT_TOKEN and CHAT_ID):
        sys.exit("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID.")
    if not ANTHROPIC_API_KEY:
        print("Không có ANTHROPIC_API_KEY: chạy chế độ tin tiếng Việt trực tiếp (không dịch/tóm tắt).")
    first_run = not SEEN_FILE.exists()
    st = load_state()
    wait = INTERVAL_SEC or INTERVAL_MIN * 60
    while True:
        try:
            check_calendar(st)
        except Exception as e:
            print(f"Lỗi báo tin đỏ: {e}")
        if time.time() - st.get("last_news", 0) >= wait:
            (run_cycle if ANTHROPIC_API_KEY else run_cycle_nokey)(st, first_run)
            st["last_news"] = time.time()
            save_state(st)
            first_run = False
            if MAX_POSTS and POSTED >= MAX_POSTS:
                print(f"Đã đăng đủ {POSTED} bài thử, dừng.")
                break
        if DRY or "--once" in sys.argv:
            break
        if STOP_AFTER_MIN and time.time() - START_TS + 60 > STOP_AFTER_MIN * 60:
            print("Hết thời gian của lượt chạy này, thoát để lượt kế tiếp chạy.")
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
