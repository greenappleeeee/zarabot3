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

# Function to check stock availability (For ZARA)
def check_stock_zara(driver, sizes_to_check):
    try:
        # GitHub Actions için daha kısa timeout
        is_github_actions = os.getenv('GITHUB_ACTIONS')
        timeout = 10 if is_github_actions else 60
        wait = WebDriverWait(driver, timeout)

        # Close the cookie alert if it appears
        try:
            print("Checking for cookie alert...")
            cookie_wait = WebDriverWait(driver, 5)  # Cookie için kısa timeout
            accept_cookies_button = cookie_wait.until(EC.element_to_be_clickable((By.ID, "onetrust-accept-btn-handler")))
            accept_cookies_button.click()
            print("Cookie alert closed successfully.")
        except TimeoutException:
            print("Cookie alert not found or already closed.")

        # Wait for "Add to Cart" button to be clickable
        try:
            add_to_cart_button = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "button[data-qa-action='add-to-cart']")))

            # Check if an overlay is blocking the button
            overlays = driver.find_elements(By.CLASS_NAME, "zds-backdrop")
            if overlays:
                print("Overlay detected. Attempting to remove it...")
                driver.execute_script("arguments[0].remove();", overlays[0])  # Remove overlay with JS

            # Click "Add to Cart" using JavaScript to bypass any hidden overlays
            driver.execute_script("arguments[0].click();", add_to_cart_button)
            print("Clicked 'Add to Cart' button.")
        except (TimeoutException, ElementClickInterceptedException) as e:
            print(f"Failed to click 'Add to Cart' button: {e}")
            return None

        # Wait for the size selector to appear
        print("Waiting for sizes to appear...")
        wait.until(EC.presence_of_element_located((By.CLASS_NAME, "size-selector-sizes")))

        # Find size elements
        size_elements = driver.find_elements(By.CLASS_NAME, "size-selector-sizes-size")
        sizes_found = {size: False for size in sizes_to_check}

        for li in size_elements:
            try:
                size_label = li.find_element(By.CSS_SELECTOR, "div[data-qa-qualifier='size-selector-sizes-size-label']").text.strip()
                if size_label in sizes_to_check:
                    sizes_found[size_label] = True
                    button = li.find_element(By.CLASS_NAME, "size-selector-sizes-size__button")

                    # Check if the button contains "Benzer ürünler" text
                    try:
                        similar_products_text = button.find_element(By.CLASS_NAME, "size-selector-sizes-size__action").text.strip()
                        if "Benzer ürünler" in similar_products_text:
                            print(f"The {size_label} size is out of stock and showing similar products.")
                            continue
                    except NoSuchElementException:
                        pass  # No "Benzer ürünler" text found, proceed with normal check

                    # Check stock status
                    if button.get_attribute("data-qa-action") in ["size-in-stock", "size-low-on-stock"]:
                        print(f"The {size_label} size is in stock.")
                        return size_label
                    else:
                        print(f"The {size_label} size is out of stock.")
                        continue
            except Exception as e:
                print(f"Error processing size element: {e}")
                continue

        if not any(sizes_found.values()):
            print(f"Sizes {', '.join(sizes_to_check)} not found.")
        else:
            return False  # Bedenler okundu, hepsi tükenmiş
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
