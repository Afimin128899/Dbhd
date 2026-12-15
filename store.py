import re
from urllib.parse import urlsplit

BASE = "https://store.steampowered.com"
ACCOUNT = BASE + "/account/?l=english"
CART = BASE + "/cart/?l=english"
SEARCH = BASE + "/search/?sort_by=Price_ASC&category1=998&hidef2p=1&l=english"


class Notice(Exception):
    pass


def visit(page, url):
    response = page.goto(url, wait_until="domcontentloaded")
    if response and response.status >= 400:
        raise Notice(f"Steam HTTP {response.status}. Остановитесь и проверьте страницу.")
    if urlsplit(page.url).netloc != "store.steampowered.com":
        raise Notice("Перенаправление за пределы магазина. Проверьте браузер.")


def country(body, names):
    match = re.search(r"(?im)^\s*(?:store )?country\s*:\s*([^\n]+)", body)
    if match:
        value = match[1].strip().casefold()
        for name in sorted(names, key=len, reverse=True):
            if value == name.casefold() or value.startswith(name.casefold() + " "):
                return names[name]
    raise Notice("Страна не распознана. Проверьте Country в Account details и язык English.")


def games(page, limit):
    rows = page.locator("a.search_result_row")
    rows.first.wait_for(state="attached")
    items = rows.evaluate_all("""rows => rows.map(a => ({
        url:a.href, title:a.querySelector('.title')?.textContent.trim(),
        price:a.querySelector('.discount_final_price')?.textContent.trim(),
        amount:Number(a.querySelector('[data-price-final]')?.dataset.priceFinal),
        owned:!!a.querySelector('.ds_owned_flag,.ds_flag.ds_owned') ||
              a.classList.contains('ds_owned')
    }))""")
    found = {}
    for item in items:
        m = re.match(r"https://store\.steampowered\.com/app/(\d+)/", item["url"])
        if (m and item.get("amount") and item["amount"] > 0 and item.get("price")
                and item.get("title") and not item["owned"]):
            found[m[1]] = item
    return sorted(found.items(), key=lambda pair: pair[1]["amount"])[:limit]


def add(page):
    boxes = page.locator(".game_area_purchase_game").filter(
        has=page.locator(".btn_addtocart").get_by_text("Add to Cart", exact=True))
    boxes.first.wait_for(state="visible", timeout=6000)
    if boxes.count() != 1 or boxes.first.locator(".game_purchase_price,.discount_final_price").count() != 1:
        raise Notice("Несколько изданий или нестандартная цена. Добавьте нужное издание вручную.")
    boxes.first.locator(".btn_addtocart").get_by_text("Add to Cart", exact=True).click(timeout=5000)


def inspect_cart(page, names):
    body = page.locator("body").inner_text()
    restriction = re.search(r"(?i)(cannot|unable to|can't) (?:change|update) (?:your )?(?:store )?country|once every (?:3|three) months", body)
    if restriction:
        return "Обнаружено сообщение об ограничениях. Прочитайте его перед продолжением."
    for label in ("Store Country", "Country of Residence", "Country"):
        control = page.get_by_role("combobox", name=re.compile("^" + label, re.I)).or_(
            page.get_by_role("button", name=re.compile("^" + label, re.I)))
        if control.count() == 1 and control.is_visible():
            if control.evaluate("e => e.tagName") == "SELECT":
                options = control.locator("option:enabled").all_text_contents()
                if any(x.strip() in names for x in options):
                    return "Страна есть в списке. Подтвердите её вручную. Решение принимает Steam."
                return "Целевая страна не найдена в этом списке. Проверьте оформление заказа."
            control.click(timeout=3000)
            page.wait_for_timeout(600)
            if any(page.get_by_text(x, exact=True).first.is_visible() for x in names):
                return "Название страны видно в меню. Проверьте доступность и выберите вручную."
            break
    return "Доступность не установлена. Проверьте выбор страны в корзине или при оформлении."
