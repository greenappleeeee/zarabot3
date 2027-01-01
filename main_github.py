import hashlib
import html
import json
import time
import random
import re
import subprocess
from datetime import datetime
from urllib.parse import urlparse, unquote
from zoneinfo import ZoneInfo
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException
from webdriver_manager.chrome import ChromeDriverManager
import os
import requests
from scraperHelpers import check_stock_zara, check_stock_bershka, check_stock_stradivarius, check_stock_oysho, read_price

def load_config():
    """Config dosyasını yükle"""
    try:
        with open("config.json", "r") as config_file:
            config = json.load(config_file)
        return config
    except FileNotFoundError:
        print("❌ config.json file not found!")
        return None

def item_id(item):
    """Ürün için kısa ve değişmeyen kimlik (Telegram düğmesinde kullanılır)"""
    key = item.get("url", "") + "|" + ",".join(item.get("sizes", []))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]

def write_config(config):
    with open("config.json", "w", encoding="utf-8") as config_file:
        json.dump(config, config_file, indent=2, ensure_ascii=False)
        config_file.write("\n")

def update_config(change, commit_msg):
    """config.json'un en güncel halini değiştirip kaydeder.

    change(config) değişiklik yaptıysa True döndürmelidir.
    GitHub'da önce son sürüm çekilir, böylece arada yapılan düzenlemeler ezilmez.
    """
    if not os.getenv("GITHUB_ACTIONS"):
        config = load_config()
        if config and change(config):
            write_config(config)
        return True

    def git(*args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True)

    for attempt in range(3):
        try:
            git("config", "user.name", "Stock Checker Bot")
            git("config", "user.email", "actions@github.com")
            git("fetch", "origin", "main")
            git("reset", "--hard", "origin/main")
            config = load_config()
            if not config or not change(config):
                return bool(config)
            write_config(config)
            git("add", "config.json")
            git("commit", "-m", commit_msg)
            git("push", "origin", "HEAD:main")
            print("✅ Config changes pushed to GitHub")
            return True
        except subprocess.CalledProcessError as e:
            print(f"⚠️ Git denemesi {attempt + 1}/3 başarısız: {(e.stderr or '').strip()[-300:]}")
            time.sleep(2)
    return False

def save_item_state(item, **fields):
    """Ürünün son durumunu kaydeder: notified_size (haber verilen beden), price (son fiyat).

    notified_size=None: stok bitti, tekrar gelirse yeniden haber ver.
    """
    target = item_id(item)

    def change(config):
        changed = False
        for entry in config.get("urls", []):
            if item_id(entry) != target:
                continue
            for key, value in fields.items():
                if entry.get(key) == value:
                    continue
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
                changed = True
        return changed

    return update_config(change, f"Durum güncellendi: {item.get('person', '')}")

def price_value(text):
    """'2.590,00 TL' -> 2590.0"""
    return float(re.sub(r"[^\d,]", "", text).replace(",", "."))

def price_change_text(old, new):
    """'3.290,00 TL → 2.590,00 TL (%21 indirim)' gibi yazar"""
    before, after = price_value(old), price_value(new)
    percent = round(abs(after - before) / before * 100) if before else 0
    kind = "indirim" if after < before else "artış"
    return f"{old} → <b>{new}</b> (%{percent} {kind})"

def remove_item(target):
    """Kullanıcı onayladığında ürünü listeden çıkarır. (başarılı mı, ürün adı) döndürür."""
    removed = []

    def change(config):
        removed.clear()
        keep = []
        for entry in config.get("urls", []):
            (removed if item_id(entry) == target else keep).append(entry)
        config["urls"] = keep
        return bool(removed)

    ok = update_config(change, "🗑️ Kullanıcı onayıyla listeden çıkarıldı")
    return ok, (removed[0].get("person", "Ürün") if removed else None)

ADD_TEXT = (
    "➕ <b>Ürün eklemek için</b> linki ve bedeni birlikte yaz:\n"
    "<code>ÜRÜN_LİNKİ S siyah ceket</code>\n\n"
    "Birden fazla beden: <code>ÜRÜN_LİNKİ S,M siyah ceket</code>\n"
    "İsim yazmasan da olur. Zara, Stradivarius ve Oysho linkleri çalışır.\n\n"
    "💰 Ürün stoktaysa fiyatı değişince de haber veririm, ayrıca bir şey yazman gerekmez."
)
HELP_TEXT = (
    "🤖 <b>Neler yapabilirim?</b>\n\n"
    "📋 <b>Listele</b>: takip ettiğin ürünler, düğmeyle çıkarma\n"
    "🔎 <b>Kontrol</b>: ürünlerin şu anki stok durumu\n"
    "➕ <b>Ürün ekle</b>: nasıl ekleneceğini gösterir\n"
    "🤖 <b>Bot</b>: bu menüyü açar\n\n"
    "Aşağıdaki düğmelere basman yeterli. Cevap birkaç dakika içinde gelir."
)
# Yazı alanının altında sürekli duran düğmeler
MENU_KEYBOARD = {
    "keyboard": [[{"text": "📋 Listele"}, {"text": "🔎 Kontrol"}], [{"text": "➕ Ürün ekle"}, {"text": "🤖 Bot"}]],
    "resize_keyboard": True,
    "is_persistent": True,
}
# Telegram'ın kendi "Menü" düğmesindeki komutlar
BOT_COMMANDS = [
    {"command": "listele", "description": "Takip listesi ve ürün çıkarma"},
    {"command": "kontrol", "description": "Şu anki stok durumu"},
    {"command": "ekle", "description": "Nasıl ürün eklenir"},
    {"command": "bot", "description": "Tüm komutlar"},
]

SIZE_PATTERN = re.compile(r"(?:X{0,3}S|M|X{0,3}L|[2-5]XL|(?:XS|S|M|L)[-/](?:S|M|L|XL)|\d{2,3}[A-F]?)")

def parse_new_item(text):
    """'link beden isim' mesajını çözer. (ürün, hata mesajı) döndürür."""
    match = re.search(r"https?://\S+", text)
    url = match.group(0)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = unquote(parsed.path)

    if host in ("zara.com", "www.zara.com"):
        store, is_product = "zara", re.search(r"-p\d+\.html$", path)
    elif host in ("stradivarius.com", "www.stradivarius.com"):
        store, is_product = "stradivarius", re.search(r"-l\d+$|/c\d+p\d+\.html$", path)
    elif host in ("oysho.com", "www.oysho.com"):
        store, is_product = "oysho", re.search(r"-l\d+$|/c\d+p\d+\.html$", path)
    else:
        return None, "⚠️ Sadece Zara, Stradivarius ve Oysho linklerini ekleyebilirim."
    if not is_product:
        return None, ("⚠️ Bu link bir ürün sayfası gibi görünmüyor. Ürünü tarayıcıda açıp "
                      "adres çubuğundaki linki gönder.")

    sizes, name = [], []
    rest = text[:match.start()] + " " + text[match.end():]
    for word in rest.split():
        parts = [part.upper() for part in word.split(",") if part]
        if parts and all(SIZE_PATTERN.fullmatch(part) for part in parts):
            sizes.extend(part for part in parts if part not in sizes)
        elif parts:
            name.append(word)
    if not sizes:
        return None, "⚠️ Beden yazmadın, ürünü eklemedim.\n\n" + ADD_TEXT

    person = " ".join(name)[:60]
    if not person:
        slug = re.sub(r"-[pl]\d+(\.html)?$", "", path.rsplit("/", 1)[-1])
        person = slug.replace("-", " ")[:60]
        if re.fullmatch(r"c\d+p\d+\.html", slug):
            # Uygulamadan paylaşılan linkte ürün adı yazmaz
            person = f"{store.capitalize()} ürünü {slug[-9:-5]}"
    return {"store": store, "url": url, "sizes": sizes, "person": person}, None

def add_item(text):
    """Telegram mesajındaki ürünü listeye ekler, kullanıcıya gidecek cevabı döndürür."""
    item, error = parse_new_item(text)
    if error:
        return error
    result = {}

    def change(config):
        urls = config.setdefault("urls", [])
        result["exists"] = any(item_id(entry) == item_id(item) for entry in urls)
        if not result["exists"]:
            urls.append(item)
        result["count"] = len(urls)
        return not result["exists"]

    if not update_config(change, f"➕ Telegram'dan eklendi: {item['person']}"):
        return "⚠️ Ürün eklenemedi, lütfen tekrar gönder."
    if result["exists"]:
        return "ℹ️ Bu ürün bu bedenle zaten listede."
    reply = (f"➕ <b>{html.escape(item['person'])}</b> eklendi.\n"
             f"🏪 {item['store'].upper()} | 📏 {', '.join(item['sizes'])}\n"
             f"📋 Toplam {result['count']} ürün")
    if result["count"] > 12:
        reply += "\n⚠️ Liste uzadı, kontroller yetişmeyebilir. Gerekmeyenleri çıkar."
    return reply

def setup_telegram():
    """Telegram credentials setup"""
    BOT_API = os.getenv("BOT_API")
    CHAT_ID = os.getenv("CHAT_ID")
    
    if not BOT_API or not CHAT_ID:
        print("⚠️ BOT_API or CHAT_ID not found in environment variables. Telegram messages will be disabled.")
        return False, None, None
    
    return True, BOT_API, CHAT_ID

def send_telegram_message(message, bot_api, chat_id, buttons=None, keyboard=None):
    """Telegram message gönder (Linkler tıklanabilir şekilde)"""
    if not bot_api or not chat_id:
        print("⚠️ Telegram message skipped (missing credentials).")
        return False

    url = f"https://api.telegram.org/bot{bot_api}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False  # Linklerin tıklanabilir olmasını sağlar
    }
    if buttons:
        payload["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    elif keyboard:
        payload["reply_markup"] = json.dumps(keyboard)
    
    try:
        response = requests.post(url, data=payload, timeout=10)
        response.raise_for_status()
        print("✅ Telegram message sent successfully.")
        return True
    except requests.exceptions.RequestException as e:
        print(f"❌ Failed to send Telegram message: {e}")
        return False
        
def setup_chrome_driver():
    """Super fast Chrome driver setup for GitHub Actions"""
    chrome_options = Options()
    
    # Maximum speed optimization
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox") 
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--disable-web-security")
    chrome_options.add_argument("--disable-extensions")
    chrome_options.add_argument("--disable-plugins")
    chrome_options.add_argument("--disable-images")
    # JavaScript'i tamamen kapatmak Zara için sorunlu - sadece resim ve CSS'i kapat
    chrome_options.add_argument("--disable-fonts")
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--disable-background-networking")
    chrome_options.add_argument("--disable-background-timer-throttling")
    chrome_options.add_argument("--disable-renderer-backgrounding")
    chrome_options.add_argument("--disable-backgrounding-occluded-windows")
    chrome_options.add_argument("--disable-client-side-phishing-detection")
    chrome_options.add_argument("--disable-sync")
    chrome_options.add_argument("--disable-translate")
    chrome_options.add_argument("--hide-scrollbars")
    chrome_options.add_argument("--metrics-recording-only")
    chrome_options.add_argument("--mute-audio")
    chrome_options.add_argument("--no-first-run")
    chrome_options.add_argument("--safebrowsing-disable-auto-update")
    chrome_options.add_argument("--ignore-ssl-errors")
    chrome_options.add_argument("--ignore-certificate-errors")
    chrome_options.add_argument("--window-size=1280,720")  # Smaller window
    chrome_options.add_argument("--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    
    # Memory limits
    chrome_options.add_argument("--memory-pressure-off")
    chrome_options.add_argument("--max_old_space_size=2048")  # Lower memory
    
    try:
        # Skip ChromeDriverManager for speed, use system chrome
        service = Service('/usr/bin/chromedriver') if os.path.exists('/usr/bin/chromedriver') else Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
        driver.set_page_load_timeout(15)  # Faster timeout
        driver.implicitly_wait(5)  # Faster implicit wait
        return driver
    except Exception as e:
        print(f"❌ Chrome driver setup failed: {e}")
        return None

def describe_result(driver, item, result):
    """'kontrol' cevabı için tek ürünün durumunu yazar"""
    if result:
        return f"✅ stokta: {result}"
    if result is False:
        return "❌ tükenmiş"
    product = re.search(r"-([pl]\d+)", urlparse(item.get("url", "")).path)
    current = str(getattr(driver, "current_url", ""))
    if product and current and product.group(1) not in current:
        return "🚫 ürün sayfası açılmıyor, kaldırılmış olabilir"
    title = str(getattr(driver, "title", ""))[:60]
    return f"⚠️ okunamadı (sayfa: {title or 'boş'})"

# Son çalışmadaki sonuçlar: item_id -> durum yazısı
RESULTS = {}

def send_check_report(urls, bot_api, chat_id):
    report = "🔎 <b>Kontrol sonucu</b>\n\n"
    for i, item in enumerate(urls, 1):
        status = RESULTS.get(item_id(item), "⚠️ sayfa açılamadı")
        report += html.escape(f"{i}. {item['person']} ({', '.join(item['sizes'])})\n   {status}") + "\n"
    send_telegram_message(report, bot_api, chat_id)

def check_single_item(driver, item, telegram_enabled, bot_api, chat_id, config):
    """Tek item için stok kontrolü"""
    try:
        url = item.get("url")
        store = item.get("store", "").lower()
        sizes_to_check = item.get("sizes", [])
        person = item.get("person", "Bilinmeyen")
        
        if not url or not store:
            print("⚠️ Invalid item configuration")
            return False
            
        print(f"\n📋 Checking: {store.upper()} - {url} ({person})")
        
        # Driver'ı sayfaya yönlendir
        driver.get(url)
        
        # Minimal bekleme (speed optimization)
        time.sleep(random.uniform(1, 2))
        
        size_in_stock = None
        
        # Store'a göre stok kontrolü - timeout'a karşı robust error handling
        try:
            if store == "zara":
                size_in_stock = check_stock_zara(driver, sizes_to_check)
            elif store == "bershka":
                size_in_stock = check_stock_bershka(driver, sizes_to_check)
            elif store == "stradivarius":
                size_in_stock = check_stock_stradivarius(driver, sizes_to_check)
            elif store == "oysho":
                size_in_stock = check_stock_oysho(driver, sizes_to_check)
            else:
                print(f"❌ Unsupported store: {store}")
                return False
        except Exception as e:
            print(f"⚠️ Store checker failed for {store}: {e}")
            size_in_stock = None

        price = read_price(driver) if size_in_stock is not None else None
        old_price = item.get("price")
        price_changed = bool(price and old_price and price != old_price)

        RESULTS[item_id(item)] = describe_result(driver, item, size_in_stock) + (f" | {price}" if price else "")
        print(f"Sonuç: {RESULTS[item_id(item)]}")

        if size_in_stock:
            print(f"🎉 STOCK FOUND: {size_in_stock} - {store.upper()}")

            now = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%H:%M")
            buttons = [[{"text": "✅ Aldım, listeden çıkar", "callback_data": "sil:" + item_id(item)}]]

            if item.get("notified_size") == size_in_stock:
                print("🔕 Bu stok için daha önce haber verildi.")
                if price_changed:
                    dropped = price_value(price) < price_value(old_price)
                    message = f"{'💸 <b>FİYAT DÜŞTÜ!</b>' if dropped else '📈 <b>FİYAT ARTTI</b>'}\n\n" \
                             f"👤 Ürün: <b>{html.escape(person)}</b>\n" \
                             f"💰 {price_change_text(old_price, price)}\n" \
                             f"📏 Stokta: <b>{html.escape(size_in_stock)}</b>\n" \
                             f"🏪 Mağaza: <b>{store.upper()}</b>\n" \
                             f"🔗 <a href=\"{html.escape(url)}\">Ürün Linki</a>\n" \
                             f"⏰ Zaman: {now}"
                    # Mesaj gitmezse eski fiyat kalır, sonraki kontrolde tekrar denenir
                    if telegram_enabled and send_telegram_message(message, bot_api, chat_id, buttons):
                        save_item_state(item, price=price)
                elif price and not old_price:
                    save_item_state(item, price=price)
                return True

            price_line = ""
            if price:
                price_line = f"💰 Fiyat: {price_change_text(old_price, price) if price_changed else price}\n"
            message = f"🛍️ <b>STOK BULUNDU!</b>\n\n" \
                     f"👤 Ürün: <b>{html.escape(person)}</b>\n" \
                     f"📏 Beden: <b>{html.escape(size_in_stock)}</b>\n" \
                     f"{price_line}" \
                     f"🏪 Mağaza: <b>{store.upper()}</b>\n" \
                     f"🔗 <a href=\"{html.escape(url)}\">Ürün Linki</a>\n" \
                     f"⏰ Zaman: {now}\n\n" \
                     f"Sen çıkarana kadar takip sürüyor."

            # Önce mesaj, sonra kayıt: mesaj gitmezse bir sonraki kontrolde tekrar denenir
            if telegram_enabled and send_telegram_message(message, bot_api, chat_id, buttons):
                save_item_state(item, notified_size=size_in_stock, **({"price": price} if price else {}))
            return True

        print(f"❌ No stock found for sizes: {', '.join(sizes_to_check)}")
        if size_in_stock is False:
            # Kesin olarak tükendi: tekrar gelirse yeniden haber ver. Fiyat sessizce güncellenir.
            state = {}
            if item.get("notified_size"):
                state["notified_size"] = None
            if price and price != old_price:
                state["price"] = price
            if state:
                save_item_state(item, **state)
        return False

    except TimeoutException:
        print(f"⏱️ Timeout while checking {url}")
        return False
    except WebDriverException as e:
        print(f"🌐 WebDriver error for {url}: {e}")
        return False
    except Exception as e:
        print(f"❌ Error checking {url}: {e}")
        return False

def send_item_list(bot_api, chat_id):
    items = (load_config() or {}).get("urls", [])
    if not items:
        send_telegram_message("📋 Takip listesi boş.", bot_api, chat_id)
        return
    reply = "📋 <b>Takip Edilen Ürünler:</b>\n\n"
    buttons = []
    for i, item in enumerate(items, 1):
        sizes = ", ".join(item.get("sizes", []))
        status = f" ✅ stokta: {item['notified_size']}" if item.get("notified_size") else ""
        status += f" | {item['price']}" if item.get("price") else ""
        reply += html.escape(f"{i}. {item['store'].upper()} - {item['person']} ({sizes}){status}") + "\n"
        buttons.append([{"text": f"🗑️ {i}. ürünü çıkar", "callback_data": "sil:" + item_id(item)}])
    send_telegram_message(reply, bot_api, chat_id, buttons)

def simplify(text):
    """Büyük/küçük harf ve Türkçe karakter farkını yok sayar (ÇIKAR = çıkar = cikar)"""
    text = text.replace("İ", "i").replace("I", "i").lower()
    return text.translate(str.maketrans("ıçğöşü", "icgosu")).strip()

REMOVE_WORDS = {"cikar", "cikart", "sil", "kaldir"}

def send_menu(bot_api, chat_id):
    """Komutları ve kalıcı düğmeleri gönderir"""
    try:
        requests.post(f"https://api.telegram.org/bot{bot_api}/setMyCommands",
                      data={"commands": json.dumps(BOT_COMMANDS)}, timeout=10)
    except requests.exceptions.RequestException:
        pass
    send_telegram_message(HELP_TEXT, bot_api, chat_id, keyboard=MENU_KEYBOARD)

def handle_telegram_updates(bot_api, chat_id):
    """Ürün ekleme, 'listele' ve 'listeden çıkar' isteklerini işler (sadece kendi sohbetinden).

    'kontrol' yazıldıysa True döndürür (kontrol bitince sonuç gönderilir).
    """
    report_requested = False
    api = f"https://api.telegram.org/bot{bot_api}"
    try:
        requests.get(f"{api}/deleteWebhook", timeout=10)
        response = requests.get(f"{api}/getUpdates", timeout=10).json()
        updates = response.get("result", []) if response.get("ok") else []
        handled = set()
        for update in updates:
            callback = update.get("callback_query")
            message = (callback or {}).get("message") or update.get("message") or {}
            if str(message.get("chat", {}).get("id")) != str(chat_id).strip():
                continue

            if callback:
                data = callback.get("data", "")
                try:
                    requests.post(f"{api}/answerCallbackQuery",
                                  data={"callback_query_id": callback["id"]}, timeout=10)
                except requests.exceptions.RequestException:
                    pass
                if data.startswith("sil:") and data not in handled:
                    handled.add(data)
                    ok, name = remove_item(data[4:])
                    if not ok:
                        text = "⚠️ Ürün listeden çıkarılamadı. Düğmeye tekrar bas."
                    elif name:
                        text = f"🗑️ <b>{html.escape(name)}</b> listeden çıkarıldı."
                    else:
                        text = "Bu ürün zaten listede yok."
                    send_telegram_message(text, bot_api, chat_id)
                continue

            text = message.get("text", "").strip()
            command = re.sub(r"^[^a-z0-9]+", "", simplify(text)).split("@")[0].strip()
            if command in handled:
                continue
            handled.add(command)
            if command == "listele":
                send_item_list(bot_api, chat_id)
            elif command == "kontrol":
                report_requested = True
            elif re.search(r"https?://\S+", text):
                send_telegram_message(add_item(text), bot_api, chat_id)
            elif REMOVE_WORDS & set(command.split()):
                # Yazıyla silinmez: düğmeli liste gönderilir, silme sadece düğmeyle olur
                send_item_list(bot_api, chat_id)
            elif command in ("ekle", "urun ekle"):
                send_telegram_message(ADD_TEXT, bot_api, chat_id)
            elif text:
                # "bot", "menü", "yardım" ve anlaşılmayan her yazı
                send_menu(bot_api, chat_id)

        if updates:
            # Hepsini okundu say
            requests.get(f"{api}/getUpdates",
                         params={"offset": updates[-1]["update_id"] + 1, "limit": 1}, timeout=10)
    except Exception as e:
        print(f"Komut kontrolü hatası: {type(e).__name__}")
    return report_requested

def main():
    """Super Fast Stock Checker - GitHub Actions Optimized"""
    print("⚡ SUPER FAST Stock Checker (Every 5 min)")
    print(f"🚀 Start: {time.strftime('%H:%M:%S')}")

    # 1. 3. Madde: Telegram listele komutunu kontrol et
    telegram_enabled, bot_api, chat_id = setup_telegram()
    report_requested = False
    if telegram_enabled:
        report_requested = handle_telegram_updates(bot_api, chat_id)

    # 2. Config yükle (Bu satır her seferinde güncel okur)
    config = load_config()
    if not config:
        print("❌ Failed to load configuration")
        return
        
    urls_to_check = config.get("urls", [])
    # ... (kodun devamı)
    
    if not urls_to_check:
        print("❌ No URLs to check in configuration")
        if report_requested:
            send_telegram_message("📋 Takip listesi boş.", bot_api, chat_id)
        return
        
    # Telegram setup
    telegram_enabled, bot_api, chat_id = setup_telegram()
    
    # Chrome driver setup
    driver = setup_chrome_driver()
    if not driver:
        print("❌ Failed to setup Chrome driver")
        return
        
    found_stock = False
    checked_count = 0
    
    try:
        for item in urls_to_check:
            checked_count += 1
            print(f"\n{'='*50}")
            print(f"📦 Item {checked_count}/{len(urls_to_check)}")
            
            result = check_single_item(
                driver, item, 
                telegram_enabled, bot_api, chat_id, config
            )
            
            if result:
                found_stock = True
                
            # Items arası minimal bekleme (speed optimization)
            if checked_count < len(urls_to_check):
                wait_time = random.uniform(1, 2)
                print(f"⚡ Fast transition in {wait_time:.1f}s...")
                time.sleep(wait_time)
                
    except KeyboardInterrupt:
        print("\n⏹️ Stock checker stopped by user")
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
    finally:
        print("\n🔄 Closing browser...")
        driver.quit()
        
    # Fast summary
    remaining_items = len(config.get("urls", []))
    print(f"\n⚡ FAST SUMMARY")
    print(f"✅ Checked: {checked_count} | 🛍️ Found: {'YES' if found_stock else 'NO'}")
    print(f"📋 Remaining items: {remaining_items} | ⏱️ End: {time.strftime('%H:%M:%S')}")
    print(f"🏁 Next check in 5min")
    
    # Telegram summary and special cases
    if telegram_enabled:
        if report_requested:
            send_check_report(urls_to_check, bot_api, chat_id)
        current_minute = int(time.strftime('%M'))
        
        # Send hourly summary only if items remain and no stock found
        if not found_stock and (current_minute % 60 == 0):
            summary_message = f"⚡ <b>Hourly Stock Summary</b>\n\n" \
                             f"✅ System running every 5 min\n" \
                             f"📋 {remaining_items} items being tracked\n" \
                             f"❌ No stock found this hour\n" \
                             f"⏰ {time.strftime('%H:%M')}"
            send_telegram_message(summary_message, bot_api, chat_id)

if __name__ == "__main__":
    main() 
