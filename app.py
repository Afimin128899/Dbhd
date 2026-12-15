import json
import logging
import os
import queue
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import messagebox

import customtkinter as ui
import win32crypt
from babel import Locale
from playwright.sync_api import sync_playwright, TimeoutError as PlayTimeout

from store import ACCOUNT, BASE, CART, SEARCH, Notice, add, country, games, inspect_cart, visit

cfg = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))
folder = Path(os.environ["LOCALAPPDATA"]) / "SteamMove"
folder.mkdir(exist_ok=True)
session = folder / "cookies.dpapi"
logging.basicConfig(handlers=[RotatingFileHandler(folder / "actions.log", maxBytes=500000,
                    backupCount=2, encoding="utf-8")], level=logging.INFO,
                    format="%(asctime)s %(message)s")
en, ru = (Locale.parse(x).territories for x in ("en", "ru"))
choices = {f"{ru[k]} ({k})": k for k in ru if len(k) == 2 and k in en}
aliases = {"Russia": "RU", "Russian Federation": "RU", "Turkey": "TR",
           "United States of America": "US", "South Korea": "KR", "Taiwan": "TW"}
aliases.update({en[k]: k for k in choices.values()})
commands, events = queue.Queue(), queue.Queue()


def report(message):
    logging.info(message)
    events.put(("log", message))


def save(context):
    cookies = [c for c in context.cookies(BASE + "/") if c["name"] in
               {"steamLoginSecure", "sessionid", "steamCountry", "Steam_Language"}]
    if not any(c["name"] == "steamLoginSecure" for c in cookies):
        raise Notice("Нет cookies входа для сохранения.")
    blob = win32crypt.CryptProtectData(json.dumps(cookies).encode(), "SteamMove",
                                       None, None, None, 1)
    temp = session.with_suffix(".tmp")
    temp.write_bytes(blob)
    temp.replace(session)
    report("Cookies магазина сохранены с защитой Windows DPAPI.")


def worker():
    with sync_playwright() as pw:
        browser = page = account_id = original = selected = None
        results = {}
        while True:
            action, target, game, remember = commands.get()
            try:
                if action == "exit":
                    if browser and browser.is_connected():
                        browser.close()
                    return
                report(f"{action} · цель {target}")
                if action == "Удалить cookies":
                    session.unlink(missing_ok=True)
                    session.with_suffix(".tmp").unlink(missing_ok=True)
                    report("Локальная копия удалена. Активный вход действует до выхода из Steam.")
                    continue
                if action == "Войти":
                    if browser and browser.is_connected():
                        raise Notice("Браузер уже открыт. Завершите вход в его окне.")
                    browser = pw.chromium.launch(headless=False, chromium_sandbox=True)
                    ctx = browser.new_context(locale="en-US")
                    ctx.set_default_timeout(cfg["timeout_ms"])
                    if remember and session.exists():
                        try:
                            data = win32crypt.CryptUnprotectData(session.read_bytes(), None,
                                                                 None, None, 1)[1]
                            ctx.add_cookies(json.loads(data))
                            report("Cookies восстановлены. Steam может запросить новый вход.")
                        except Exception:
                            report("Восстановление не удалось. Войдите вручную.")
                    page = ctx.new_page()
                    original = selected = account_id = None
                    results.clear()
                    events.put(("games", []))
                    visit(page, ACCOUNT)
                    report("Завершите вход и Steam Guard в Chromium. Затем нажмите «Моя страна».")
                    continue
                if not page or page.is_closed():
                    raise Notice("Откройте браузер кнопкой «Войти».")
                if action in ("Моя страна", "Проверить итог"):
                    check = ctx.new_page()
                    try:
                        visit(check, ACCOUNT)
                        if "/account/" not in check.url:
                            raise Notice("Проверьте вход в Steam.")
                        check.get_by_text("Country:", exact=False).first.wait_for(
                            state="attached", timeout=8000)
                        current = country(check.locator("body").inner_text(), aliases)
                        uid = check.evaluate("() => String(window.g_AccountID || '')")
                        if not uid.isdigit() or uid == "0":
                            raise Notice("Не удалось подтвердить идентификатор аккаунта.")
                    finally:
                        check.close()
                    report(f"Страна аккаунта — {ru[current]} ({current}).")
                    if action == "Моя страна":
                        account_id, original, selected = uid, current, None
                        results.clear()
                        events.put(("games", []))
                        if remember:
                            save(ctx)
                        if current == target:
                            report("Страна уже совпадает. Покупка для смены не нужна.")
                    elif not original or uid != account_id:
                        raise Notice("Нет исходных данных для этого аккаунта.")
                    elif original != target and current == target:
                        report("Смена страны подтверждена в Account details.")
                        original = current
                        if remember:
                            save(ctx)
                    else:
                        report("Изменение на выбранную страну не подтверждено.")
                    continue
                if not original or original == target:
                    raise Notice("Сначала определите страну. Если она уже совпадает, смена не нужна.")
                if action == "Найти игры":
                    selected = None
                    visit(page, SEARCH)
                    results = {f"{v['price']} | {v['title']} [{k}]": k
                               for k, v in games(page, cfg["max_results"])}
                    events.put(("games", list(results)))
                    report(f"Найдено игр — {len(results)}. Цены для текущего магазина.")
                elif action == "Открыть игру":
                    selected = None
                    if game not in results:
                        raise Notice("Выберите игру из результатов.")
                    visit(page, BASE + "/app/" + results[game] + "/?l=english")
                    selected = results[game]
                    report(f"App ID {selected}. Проверьте цену, издание и доступность.")
                elif action == "Добавить":
                    if not selected or selected != results.get(game) or not page.url.startswith(
                            f"{BASE}/app/{selected}/"):
                        raise Notice("Сначала откройте выбранную игру.")
                    if page.evaluate("() => String(window.g_AccountID || '')") != account_id:
                        raise Notice("Не удалось подтвердить тот же аккаунт на странице игры.")
                    selected = None
                    add(page)
                    report("Нажата Add to Cart. Дождитесь ответа Steam и откройте корзину.")
                elif action == "Корзина":
                    visit(page, CART)
                    page.wait_for_timeout(1800)
                    report(inspect_cart(page, [x for x, code in aliases.items() if code == target]))
                    report("Проверьте товары, страну и сумму. Оформление и оплата вручную.")
            except Notice as error:
                report(str(error))
            except PlayTimeout:
                report("Истекло время ожидания. Проверьте вход, язык, ограничения и страницу Steam.")
            except Exception as error:
                report(f"Ошибка {type(error).__name__}. Проверьте Chromium, сеть и состояние входа.")
            finally:
                events.put(("ready", None))


def run():
    try:
        worker()
    except Exception as error:
        report(f"Браузер остановлен ({type(error).__name__}). Перезапустите программу.")


root = ui.CTk()
root.title("SteamMove  •  Страна магазина")
root.geometry("780x660")
root.minsize(720, 600)
ui.CTkLabel(root, text="Страна проживания", font=("Segoe UI", 22, "bold")).pack(pady=12)
target_box = ui.CTkComboBox(root, values=sorted(choices), width=450)
target_box.set(next(label for label, code in choices.items() if code == cfg["target"]))
target_box.pack()
remember_box = ui.CTkCheckBox(root, text="Сохранять и восстанавливать cookies через Windows DPAPI")
remember_box.pack(pady=12)
if cfg["save_session"]:
    remember_box.select()
game_box = ui.CTkComboBox(root, values=[""], width=660)
game_box.pack(pady=6)
panel = ui.CTkFrame(root)
panel.pack(pady=10)
buttons = []
log = ui.CTkTextbox(root, wrap="word", state="disabled")
log.pack(fill="both", expand=True, padx=20, pady=14)


def submit(action):
    target = choices.get(target_box.get())
    if not target:
        messagebox.showwarning("Страна", "Выберите точное значение из списка.")
        return
    if action == "Войти" and not messagebox.askokcancel("Правила Steam",
            "Раздел 4.C соглашения Steam запрещает автоматизацию. Возможна блокировка "
            "аккаунта. Запустить Playwright?"):
        return
    if action == "Добавить" and not messagebox.askokcancel("Корзина",
            "Добавить выбранную игру? Проверьте текущую цену и издание в Chromium."):
        return
    if action == "Удалить cookies":
        remember_box.deselect()
    for b in buttons:
        b.configure(state="disabled")
    commands.put((action, target, game_box.get(), remember_box.get()))


for i, title in enumerate(("Войти", "Моя страна", "Найти игры", "Открыть игру",
                           "Добавить", "Корзина", "Проверить итог", "Удалить cookies")):
    button = ui.CTkButton(panel, text=title, width=156, command=lambda t=title: submit(t))
    button.grid(row=i // 4, column=i % 4, padx=5, pady=6)
    buttons.append(button)


def refresh():
    while not events.empty():
        kind, data = events.get()
        if kind == "ready":
            for b in buttons:
                b.configure(state="normal")
        elif kind == "games":
            game_box.configure(values=data or [""])
            game_box.set(data[0] if data else "")
        else:
            log.configure(state="normal")
            log.insert("end", data + "\n")
            log.see("end")
            log.configure(state="disabled")
    root.after(100, refresh)


def close():
    commands.put(("exit", None, None, None))
    root.withdraw()
    def finish():
        if thread.is_alive():
            root.after(150, finish)
        else:
            root.destroy()
    finish()


thread = threading.Thread(target=run, daemon=True)
thread.start()
root.protocol("WM_DELETE_WINDOW", close)
report("Начните с кнопки «Войти». Россия выбрана по умолчанию в исходной конфигурации.")
refresh()
root.mainloop()
