from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, ElementClickInterceptedException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium import webdriver
from webdriver_manager.chrome import ChromeDriverManager
import time
import random
import os
import sys

# Zara: sayfadaki beden listesini, sınıf adlarına bağlı kalmadan okur
ZARA_STATE_JS = r"""
const root = document.querySelector('main') || document.body;
const clean = t => (t || '').replace(/\s+/g, ' ').trim();
const upper = t => clean(t).toLocaleUpperCase('tr');
const firstText = el => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) { const t = clean(walker.currentNode.textContent); if (t) return t; }
  return '';
};
const sizes = {};
let soldOut = false, addButton = null;
for (const button of root.querySelectorAll('button')) {
  const text = upper(button.textContent);
  const action = button.getAttribute('data-qa-action') || '';
  if (!button.closest('li')) {
    if (text.includes('BENZER ÜRÜNLER') && text.includes('TÜKENDİ')) soldOut = true;
    if (!addButton && (action === 'add-to-cart' || text === 'EKLE')) addButton = button;
    continue;
  }
  const label = upper(firstText(button)).replace(/\s*\(.*$/, '');
  if (!/^(X{0,3}S|M|X{0,3}L|[2-5]XL|(XS|S|M|L)-(S|M|L|XL)|\d{2})$/.test(label)) continue;
  const extra = text.slice(upper(firstText(button)).length).trim();
  let inStock;
  if (action.startsWith('size-')) inStock = ['size-in-stock', 'size-low-on-stock'].includes(action);
  else inStock = extra === '' || /^(AZ SAYIDA|SON )/.test(extra);
  if (/BENZER ÜRÜNLER|TÜKENDİ|YAKINDA/.test(extra) || button.disabled) inStock = false;
  sizes[label] = inStock;
}
if (arguments[0] && addButton) addButton.click();
return {sizes: sizes, soldOut: soldOut, hasAdd: addButton !== null};
"""


def check_stock_zara(driver, sizes_to_check):
    """Stokta olan ilk bedeni, hepsi tükenmişse False, okunamazsa None döndürür."""
    try:
        wanted = [size.strip().upper() for size in sizes_to_check]
        deadline = time.time() + 20
        sold_out_reads, clicks, previous = 0, 0, None
        while time.time() < deadline:
            # Beden listesi açılmadıysa "Ekle" düğmesine bas (sadece listeyi açar)
            state = driver.execute_script(ZARA_STATE_JS, False)
            sizes = state["sizes"]
            if sizes:
                if sizes == previous:
                    print("Zara bedenleri: " + ", ".join(
                        f"{label}={'VAR' if in_stock else 'yok'}" for label, in_stock in sizes.items()))
                    for original, size in zip(sizes_to_check, wanted):
                        if size not in sizes:
                            print(f"⚠️ {original} bedeni sayfada bulunamadı.")
                        elif sizes[size]:
                            print(f"✅ {original} bedeni stokta.")
                            return original
                    return False if any(size in sizes for size in wanted) else None
                previous = sizes
            elif state["soldOut"]:
                sold_out_reads += 1
                if sold_out_reads >= 2:
                    print("Zara: ürün tamamen tükenmiş.")
                    return False
            elif state["hasAdd"] and clicks < 4:
                driver.execute_script(ZARA_STATE_JS, True)
                clicks += 1
            time.sleep(1.5)
        print("⚠️ Zara: bedenler okunamadı (stok durumu bilinmiyor).")
    except Exception as e:
        print(f"An error occurred during the operation: {e}")

    return None


# Function to check stock availability (For Rossmann)
def rossmannStockCheck(driver):
    wait = WebDriverWait(driver, 40)
    try:
        wait.until(EC.presence_of_element_located((By.CLASS_NAME, "product-add-form")))
    except Exception:
        print(f"Yok yok bu ürün")
        return False
    try:
        # Locate the button with the text "Sepete Ekle"
        button = driver.find_element(By.XPATH, "//button[@type='submit' and contains(., 'Sepete Ekle')]")
        if button:
            print("Rossmann ürünü stokta")
            print("Sepete eklendi!")
            driver.execute_script("arguments[0].click();", button)
            return True
    except Exception:
        print(f"Yok yok bu ürün anla yok kalmamış")
    return False


def check_stock_bershka(driver, sizes_to_check):
    try:
        # GitHub Actions için optimize edilmiş timeout
        is_github_actions = os.getenv('GITHUB_ACTIONS')
        timeout = 8 if is_github_actions else 10
        wait = WebDriverWait(driver, timeout)

        # Handle cookie popup if present
        try:
            print("Checking for cookie alert...")
            cookie_wait = WebDriverWait(driver, 3)  # Cookie için kısa timeout
            accept_cookies_button = cookie_wait.until(EC.element_to_be_clickable((By.ID, "onetrust-accept-btn-handler")))
            accept_cookies_button.click()
            print("Cookie alert closed.")
        except Exception:
            print("No cookie alert or already closed.")

        # Wait for the size list to load
        print("Waiting for the size list...")
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "ul[data-qa-anchor='productDetailSize']")))

        # Allow extra time for dynamic class updates to finish
        time.sleep(3)  # Give JS time to update classes (can be adjusted or replaced by smarter wait below)

        size_buttons = driver.find_elements(By.CSS_SELECTOR, "button[data-qa-anchor='sizeListItem']")
        sizes_found = {size: False for size in sizes_to_check}

        for button in size_buttons:
            try:
                size_label_elem = button.find_element(By.CSS_SELECTOR, "span.text__label")
                size_label = size_label_elem.text.strip()

                if size_label in sizes_to_check:
                    sizes_found[size_label] = True

                    # Wait for the class to include 'is-disabled' or not
                    def class_stabilized(driver):
                        cls = button.get_attribute("class")
                        return "is-disabled" in cls or "is-disabled" not in cls

                    WebDriverWait(driver, 5).until(class_stabilized)

                    class_attr = button.get_attribute("class")
                    if "is-disabled" in class_attr:
                        print(f"{size_label} is out of stock.")
                    else:
                        print(f"{size_label} is in stock!")
                        return size_label
            except Exception as e:
                print(f"Error processing size button: {e}")
                continue

        if not any(sizes_found.values()):
            print(f"⚠️ Sizes {', '.join(sizes_to_check)} not found.")
        else:
            return False  # Bedenler okundu, hepsi tükenmiş
    except Exception as e:
        print(f"An error occurred while checking Bershka stock: {e}")

    return None
    
def watsonsChecker(driver):
    wait = WebDriverWait(driver, 40)
    try:
        element = wait.until(EC.presence_of_all_elements_located(By.CLASS_NAME, "product-grid-manager__view-mount"))
        text = element.text.strip()
        return not ("0 ürün") in text
    except:
        return False

# Stradivarius: ana ürünün beden düğmelerini okur.
# Sayfanın altındaki önerilen ürünlerin bedenleri liste (li/grid) içinde olduğu için atlanır.
STRADIVARIUS_SIZES_JS = """
const result = {};
for (const button of document.querySelectorAll('button')) {
  if (button.closest('li, ul, [role="listitem"], [role="list"], [role="grid"]')) continue;
  const p = button.querySelector('p');
  if (!p) continue;
  const label = p.textContent.trim().toUpperCase();
  if (!label || label.length > 8) continue;
  const html = button.outerHTML.toLowerCase();
  const crossed = button.querySelector('del, s, strike, [role="deletion"]') !== null
    || [p, ...p.querySelectorAll('*')].some(
         e => getComputedStyle(e).textDecorationLine.includes('line-through'));
  const soldOut = crossed || button.disabled
    || button.getAttribute('aria-disabled') === 'true'
    || html.includes('benzer ürün') || html.includes('tükendi')
    || /disabled|sold-?out|out-of-stock|unavailable/.test(button.className.toString().toLowerCase());
  result[label] = !soldOut;
}
return result;
"""


def check_stock_stradivarius(driver, sizes_to_check):
    """Stokta olan ilk bedeni, hepsi tükenmişse False, okunamazsa None döndürür."""
    try:
        wanted = [size.strip().upper() for size in sizes_to_check]

        # Art arda iki okuma aynı sonucu verene kadar bekle (sayfa yüklenirken yanılmamak için)
        deadline = time.time() + 20
        previous, sizes = None, None
        while time.time() < deadline:
            current = driver.execute_script(STRADIVARIUS_SIZES_JS)
            if current and current == previous:
                sizes = current
                break
            previous = current
            time.sleep(2)

        if not sizes:
            print("⚠️ Stradivarius: bedenler okunamadı (stok durumu bilinmiyor).")
            return None

        print("Stradivarius bedenleri: " + ", ".join(
            f"{label}={'VAR' if in_stock else 'yok'}" for label, in_stock in sizes.items()))

        for original, size in zip(sizes_to_check, wanted):
            if size not in sizes:
                print(f"⚠️ {original} bedeni sayfada bulunamadı.")
            elif sizes[size]:
                print(f"✅ {original} bedeni stokta.")
                return original
        if any(size in sizes for size in wanted):
            return False  # Bedenler okundu, hepsi tükenmiş
    except Exception as e:
        print(f"An error occurred during Stradivarius stock check: {e}")

    return None


# Oysho: ana ürünün beden listesini okur (sayfadaki ilk beden listesi; alttaki öneriler atlanır)
OYSHO_SIZES_JS = r"""
const clean = t => (t || '').replace(/\s+/g, ' ').trim();
const firstText = el => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) { const t = clean(walker.currentNode.textContent); if (t) return t; }
  return '';
};
const isSize = /^(X{0,3}S|M|X{0,3}L|[2-5]XL|(XS|S|M|L)[-\/](S|M|L|XL)|\d{2,3}[A-F]?)$/;
const root = document.querySelector('main') || document.body;
for (const list of root.querySelectorAll('ul, ol, [role="list"]')) {
  const sizes = {};
  for (const button of list.querySelectorAll('li button, [role="listitem"] button')) {
    const label = firstText(button).toUpperCase().replace('/', '-');
    if (!isSize.test(label)) continue;
    const text = clean(button.textContent).toLocaleUpperCase('tr');
    const crossed = button.querySelector('del, s, strike, [role="deletion"]') !== null
      || [button, ...button.querySelectorAll('*')].some(
           e => clean(e.textContent).toUpperCase() === label
                && getComputedStyle(e).textDecorationLine.includes('line-through'));
    sizes[label] = !(crossed || button.disabled || button.getAttribute('aria-disabled') === 'true'
      || /BENZER ÜRÜN|TÜKENDİ|YAKINDA|HABER VER/.test(text));
  }
  if (Object.keys(sizes).length) return sizes;
}
return {};
"""


def check_stock_oysho(driver, sizes_to_check):
    """Stokta olan ilk bedeni, hepsi tükenmişse False, okunamazsa None döndürür."""
    try:
        wanted = [size.strip().upper().replace("/", "-") for size in sizes_to_check]
        deadline = time.time() + 20
        previous = None
        while time.time() < deadline:
            sizes = driver.execute_script(OYSHO_SIZES_JS)
            if sizes and sizes == previous:
                print("Oysho bedenleri: " + ", ".join(
                    f"{label}={'VAR' if in_stock else 'yok'}" for label, in_stock in sizes.items()))
                for original, size in zip(sizes_to_check, wanted):
                    if size not in sizes:
                        print(f"⚠️ {original} bedeni sayfada bulunamadı.")
                    elif sizes[size]:
                        print(f"✅ {original} bedeni stokta.")
                        return original
                return False if any(size in sizes for size in wanted) else None
            previous = sizes
            time.sleep(2)
        print("⚠️ Oysho: bedenler okunamadı (stok durumu bilinmiyor).")
    except Exception as e:
        print(f"An error occurred during Oysho stock check: {e}")

    return None


# Ürün başlığından sonraki ilk güncel (üstü çizili olmayan) fiyatı okur. Üç mağazada da aynı çalışır.
PRICE_JS = r"""
const clean = t => (t || '').replace(/\s+/g, ' ').trim();
const isPrice = /^\d{1,3}(\.\d{3})*,\d{2} ?(TL|TRY|₺)$/;
const struck = 'del, s, strike, [role="deletion"]';
const lined = e => getComputedStyle(e).textDecorationLine.includes('line-through');
const title = document.querySelector('main h1') || document.querySelector('h1');
if (!title) return null;
for (const el of document.querySelectorAll('span, p, div, ins, strong, b')) {
  if (!(title.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
  const text = clean(el.textContent);
  if (text.length > 20 || !isPrice.test(text)) continue;
  if (el.closest(struck) || el.querySelector(struck)) continue;
  let crossed = [el, ...el.querySelectorAll('*')].some(lined);
  for (let a = el.parentElement, i = 0; a && i < 4 && !crossed; a = a.parentElement, i++) crossed = lined(a);
  if (!crossed) return text.replace(/ ?(TL|TRY|₺)$/, ' TL');
}
return null;
"""


def read_price(driver):
    """Güncel fiyatı '2.590,00 TL' gibi döndürür. Emin olamazsa None döndürür."""
    try:
        first = driver.execute_script(PRICE_JS)
        time.sleep(1)
        return first if first and first == driver.execute_script(PRICE_JS) else None
    except Exception as e:
        print(f"Fiyat okunamadı: {type(e).__name__}")
        return None
