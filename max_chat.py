"""Чтение беседы MAX (web.max.ru) во второй вкладке браузера amoCRM.

Приёмы и селекторы — из агента MAX проекта Fotomania CRM (crm/agent/max_agent/max_browser):
поле «Найти» над списком чатов, `.searchResultsList` (свои чаты до раздела «Глобальный поиск»),
шапка открытого чата `span.title span.name span.text`, сообщения `.bubble` с текстом в `.text`.

В MAX ничего не пишется и не отправляется: только поиск чата и чтение сообщений.
"""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from typing import NamedTuple

from playwright.sync_api import BrowserContext, Page

from kids_lists import class_key, collect_lists, full_list_keys, is_school_class, merge_history, message_lists

MAX_URL = os.environ.get("AMO_MAX_URL", "https://web.max.ru/")  # другой адрес — только для проверок на макете
_MAX_HOST = MAX_URL.split("://", 1)[-1].split("/", 1)[0]
LOGIN_WAIT_MIN = 10
SCROLL_MAX_STEPS = 400  # ~ несколько тысяч сообщений; дальше история слишком длинная
BOTTOM_MAX_READS = 6
_REPLY_SOURCE = "Скопирован ответ на сообщение из MAX."


class _Message(NamedTuple):
    text: str
    is_reply: bool

_SEARCH_INPUTS = [
    "input.field[placeholder='Найти']",
    "input[placeholder*='Найти' i]",
    "input[type='search']",
    "input[placeholder*='Поиск' i]",
]
_HEADER_TITLE = [
    "div[class*='content--subtitle'] span.title span.name span.text",
    "span.title span.name span.text",
    "[class*='header'] h2[class*='title']",
]
_RESULTS_JS = """
() => {
  const list = document.querySelector('.searchResultsList');
  if (!list) return null;
  const rows = [];
  [...list.children].forEach((node, index) => {
    if (node.classList.contains('separator')) {
      rows.push({index, separator: (node.innerText || '').trim()});
      return;
    }
    const name = node.querySelector('.name') || node.querySelector('.title');
    const title = name ? (name.innerText || '').trim() : '';
    if (title) rows.push({index, title});
  });
  return rows;
}
"""
# Тексты сообщений на экране по порядку (сверху вниз = от старых к новым), без времени.
_BUBBLES_JS = r"""
() => {
  const quote = 'blockquote, .reply, .quote, .quoted, [class*="replyPreview" i], [class*="replyMessage" i], '
    + '[class*="reply-message" i], [class*="reply-preview" i], [class*="quotedMessage" i], '
    + '[class*="quote-preview" i], [class*="messageReply" i], [class*="replyContent" i], [class^="reply-" i], [class^="quote-" i], [data-role="quote"], [data-role="reply"]';
  const ignored = quote + ', .meta, [class*="sender" i], [class*="author" i], [data-role="author"], .bubble';
  const bubbles = [...document.querySelectorAll('.bubble')].filter(b => !b.parentElement.closest('.bubble'));
  const cleanText = node => {
    if (!node.querySelector(ignored)) {
      const rendered = node.innerText || '';
      if (rendered.includes('\n') || !node.textContent.includes('\n')) return rendered;
    }
    const clean = node.cloneNode(true);
    clean.querySelectorAll(ignored).forEach(el => el.remove());
    clean.querySelectorAll('br').forEach(el => el.replaceWith('\n'));
    clean.querySelectorAll('div, p, li').forEach(el => el.append('\n'));
    return clean.textContent.split('\n').map(s => s.trim()).filter(Boolean).join('\n');
  };
  return bubbles.map(b => {
    const content = '.text, ol, ul';
    const texts = [...b.querySelectorAll(content)].filter(t => {
      const excluded = t.closest(ignored);
      const parentText = t.parentElement.closest(content);
      return (!excluded || excluded === b || !b.contains(excluded))
        && (!parentText || !b.contains(parentText));
    });
    const text = (texts.length ? texts.map(cleanText).join('\n') : cleanText(b)).trim();
    return {text, isReply: Boolean(b.querySelector(quote))};
  });
}
"""
# Прокручиваемый контейнер истории — ближайший предок сообщения с прокруткой.
_SCROLLER_JS = """
() => {
  document.querySelectorAll('[data-kids-scroller]').forEach(el => el.removeAttribute('data-kids-scroller'));
  const b = document.querySelector('.bubble');
  let el = b && b.parentElement;
  while (el && el !== document.body) {
    const st = getComputedStyle(el);
    if (/(auto|scroll)/.test(st.overflowY) && el.scrollHeight > el.clientHeight + 1) {
      el.setAttribute('data-kids-scroller', '1');
      return true;
    }
    el = el.parentElement;
  }
  return false;
}
"""
_SCROLL_UP_JS = """
() => {
  const el = document.querySelector('[data-kids-scroller]');
  if (!el) return null;
  const before = el.scrollTop;
  el.scrollBy({top: -Math.max(1, el.clientHeight * 0.5), behavior: 'instant'});
  return {before, after: el.scrollTop, height: el.scrollHeight};
}
"""
_SCROLL_BOTTOM_JS = """
() => { const el = document.querySelector('[data-kids-scroller]');
        if (el) el.scrollTop = el.scrollHeight; }
"""
_SPACES = re.compile(r"[\s ​-‍⁠﻿]+")
_DASHES = re.compile(r"[‐-―−]")


def norm_title(s: str) -> str:
    return _SPACES.sub(" ", _DASHES.sub("-", s or "")).strip().casefold().replace("ё", "е")


class ChatNotFound(RuntimeError):
    pass


def pick_chat(titles: list[str], query: str) -> int:
    """Индекс чата: точное совпадение названия, иначе единственный, где есть все слова запроса."""
    q = norm_title(query)
    exact = [i for i, t in enumerate(titles) if norm_title(t) == q]
    if len(exact) == 1:
        return exact[0]
    words = set(q.split())
    partial = [i for i, t in enumerate(titles) if words <= set(norm_title(t).split())]
    if len(partial) == 1:
        return partial[0]
    if not partial and not exact:
        raise ChatNotFound(f"Чат «{query}» не найден в MAX. Проверьте название.")
    names = ", ".join(f"«{titles[i]}»" for i in (exact or partial)[:5])
    raise RuntimeError(f"По названию «{query}» в MAX несколько чатов: {names}. Впишите название точнее.")


class MaxChat:
    """Вкладка MAX в том же браузере, что и amoCRM (вход по QR запоминается в профиле)."""

    def __init__(self, ctx: BrowserContext, log=print, should_stop=lambda: False):
        self.ctx = ctx
        self.log = log
        self.should_stop = should_stop
        self.page: Page | None = None

    def _check_stop(self):
        if self.should_stop():
            raise RuntimeError("Остановлено пользователем")

    def _sleep(self, ms: int):
        end = time.time() + ms / 1000
        while time.time() < end:
            self._check_stop()
            self.page.wait_for_timeout(min(250, max(1, int((end - time.time()) * 1000))))

    def _visible(self, selectors: list[str]):
        for sel in selectors:
            loc = self.page.locator(sel)
            try:
                for i in range(min(loc.count(), 5)):
                    if loc.nth(i).is_visible():
                        return loc.nth(i)
            except Exception:  # noqa: BLE001 — страница перерисовалась
                continue
        return None

    def open(self):
        """Открывает (или находит) вкладку MAX и ждёт входа."""
        if self.page is None or self.page.is_closed():
            self.page = next((p for p in self.ctx.pages if _MAX_HOST in p.url), None)
        if self.page is None:
            self.page = self.ctx.new_page()
            self.page.goto(MAX_URL, wait_until="domcontentloaded")
        self.page.bring_to_front()
        if self._visible(_SEARCH_INPUTS):
            return
        self.log("MAX: войдите в аккаунт во вкладке MAX (QR-код из приложения MAX на телефоне). Жду до "
                 f"{LOGIN_WAIT_MIN} мин.")
        deadline = time.time() + LOGIN_WAIT_MIN * 60
        while time.time() < deadline:
            self._sleep(1000)
            if self._visible(_SEARCH_INPUTS):
                self.log("MAX: вход выполнен.")
                self._sleep(1500)
                return
        raise RuntimeError("Не дождался входа в MAX")

    def _header_title(self) -> str:
        loc = self._visible(_HEADER_TITLE)
        try:
            return _SPACES.sub(" ", loc.inner_text(timeout=500)).strip() if loc else ""
        except Exception:  # noqa: BLE001
            return ""

    def _open_tab_all(self):
        btn = self.page.get_by_role("button", name=re.compile(r"^Все")).locator("visible=true").first
        try:
            if btn.count() and "active" not in (btn.get_attribute("class") or ""):
                btn.click()
                self._sleep(500)
        except Exception:  # noqa: BLE001 — кнопки раздела нет, остаёмся где были
            pass

    def _search_chats(self, query: str, name: str) -> list[tuple[int, str]]:
        search = self._visible(_SEARCH_INPUTS)
        if search is None:
            raise RuntimeError("Не нашёл поле «Найти» в MAX")
        search.fill("")
        search.fill(query)
        found: list[tuple[int, str]] = []
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self._sleep(400)
            rows = self.page.evaluate(_RESULTS_JS) or []
            found = []
            for r in rows:
                if "separator" in r:
                    if re.search(r"глобальн|global", r["separator"], re.I):
                        break
                    continue
                t = _SPACES.sub(" ", r["title"]).strip()
                if t.casefold() != "ничего не нашли":
                    found.append((r["index"], t))
            titles = [t for _, t in found]
            if any(norm_title(t) == norm_title(name) for t in titles):
                break
        self.log(f"MAX: найдено чатов: {len(found)}" + (f" ({', '.join(t for _, t in found[:5])})" if found else ""))
        return found

    def open_chat(self, name: str) -> bool:
        """Открывает чат через «Найти». Возвращает True при переходе в чат."""
        if norm_title(self._header_title()) == norm_title(name):
            return False
        # открыт другой чат или профиль — «назад» к списку
        back = self.page.locator("button[aria-label*='назад' i]").locator("visible=true")
        if back.count():
            try:
                back.first.click(timeout=2000)
                self._sleep(400)
            except Exception:  # noqa: BLE001
                pass
        self._open_tab_all()
        found = self._search_chats(name, name)
        try:
            idx = pick_chat([title for _, title in found], name)
        except ChatNotFound:
            # MAX иногда показывает чат только после поиска по началу названия.
            parts = name.split(maxsplit=1)
            if len(parts) != 2:
                raise
            prefix = parts[0]
            self.log(f"MAX: повторяю поиск по началу названия «{prefix}».")
            found = self._search_chats(prefix, name)
            found = [(row, title) for row, title in found if norm_title(title) == norm_title(name)]
            idx = pick_chat([title for _, title in found], name)
        self.page.locator(".searchResultsList > *").nth(found[idx][0]).click()
        for _ in range(20):
            self._sleep(250)
            if norm_title(self._header_title()) == norm_title(found[idx][1]):
                break
        else:
            raise RuntimeError("Не удалось подтвердить открытие выбранного чата MAX")
        self.log(f"MAX: открыт чат «{self._header_title() or found[idx][1]}»")
        return True

    def read_lists(self, chat: str, need: set[str]) -> dict[str, str]:
        """Читает историю чата с учётом нескольких дней съёмки школьного класса."""
        self.warnings: list[str] = []
        self._saw_replies = False
        self.open()
        self.open_chat(chat)
        for _ in range(40):  # сообщения подгружаются после открытия чата
            if self._visible_messages() or self._saw_replies:
                break
            self._sleep(250)
        else:
            raise RuntimeError("В чате MAX не видно сообщений")
        history, limited = self._scan_history(need)
        originals = collect_lists([msg.text for msg in history if not msg.is_reply], need)
        if need.difference(originals):
            self.log(f"MAX: после первого чтения найдено {len(need & originals.keys())} из {len(need)} списков, "
                     "повторяю чтение истории.")
            self._sleep(1500)
            retry_history, retry_limited = self._scan_history(need)
            history = merge_history(history, retry_history)
            limited = limited or retry_limited
        lists = self._finish_lists(history, need)
        if self._saw_replies:
            self.warnings.append("В MAX найдены ответы. Их текст используется только для классов и групп без списка в обычных сообщениях.")
        if limited:
            self.warnings.append("Достигнут предел чтения истории MAX. Списки из более ранних сообщений могли не попасть в сделки.")
        return lists

    def _read_bottom(self) -> list[_Message]:
        """Дожидается свежих сообщений до начала прокрутки вверх."""
        history: list[_Message] = []
        previous = None
        stable = 0
        for _ in range(BOTTOM_MAX_READS):
            # Высота истории может вырасти при догрузке, поэтому возвращаемся вниз.
            self.page.evaluate(_SCROLL_BOTTOM_JS)
            self._sleep(750)
            snapshot = self._visible_messages()
            if snapshot:
                history = merge_history(snapshot, history) if history else snapshot
            stable = stable + 1 if snapshot and snapshot == previous else 0
            if stable >= 2:
                break
            previous = snapshot
        return history

    def _scan_history(self, need: set[str]) -> tuple[list[_Message], bool]:
        if not self.page.evaluate(_SCROLLER_JS):
            return self._visible_messages(), False
        history = self._read_bottom()
        full = full_list_keys([msg.text for msg in history if not msg.is_reply], need)
        scan_all = any(is_school_class(key) for key in need)
        still = 0
        for step in range(SCROLL_MAX_STEPS):
            self._check_stop()
            before = len(history)
            history = merge_history(history, self._visible_messages())
            oldest = [msg.text for msg in history[:len(history) - before] if not msg.is_reply]
            # Первый ранее прочитанный обычный текст может продолжать новый заголовок.
            if oldest:
                overlap = next((msg.text for msg in history[len(history) - before:] if not msg.is_reply), "")
                full |= full_list_keys([*oldest, overlap], need)
            if len(history) > before:
                still = 0
            # У школьного класса списки разных дней могут быть на разных экранах.
            if still >= 3 or (not scan_all and need <= full):
                break
            pos = self.page.evaluate(_SCROLL_UP_JS)
            if pos is None:
                break
            moved = abs(pos["after"] - pos["before"]) > 1
            self._sleep(200 if moved else 1000)  # у начала MAX догружает старые сообщения
            if moved:
                still = 0
            else:
                h = self.page.evaluate("() => document.querySelector('[data-kids-scroller]')?.scrollHeight")
                still = 0 if h != pos["height"] else still + 1
            if step and step % 20 == 0:
                self.log(f"MAX: листаю историю… сообщений: {len(history)}, полных списков: {len(full & need)}")
        else:
            return history, True
        return history, False

    def _visible_messages(self) -> list[_Message]:
        messages = [_Message(row["text"], row["isReply"]) for row in self.page.evaluate(_BUBBLES_JS)]
        self._saw_replies |= any(msg.is_reply for msg in messages)
        return [msg for msg in messages if msg.text]

    def _finish_lists(self, messages: list[_Message], need: set[str]) -> dict[str, str]:
        originals = [msg.text for msg in messages if not msg.is_reply]
        counts = Counter()
        complete = set()
        for entries in message_lists(originals, need):
            counts.update({key for key, _, _ in entries if key in need})
            complete.update(key for key, _, full in entries if full)
        for key, count in sorted(counts.items()):
            if count > 1:
                if key not in complete:
                    used = "Объединили короткие записи из этих сообщений."
                elif is_school_class(key):
                    used = "Объединили списки и дополнения из этих сообщений."
                else:
                    used = "Взяли последний полный список и дополнения после него."
                label = "Класс" if class_key(key) else "Группа"
                self.warnings.append(f"{label} {key}: найдено несколько сообщений ({count}). {used}")
        lists = collect_lists(originals, need)
        if need.difference(lists):
            # Пустая строка сохраняет границу между отдельными ответами.
            replies = [part for msg in messages if msg.is_reply for part in (msg.text, "")]
            fallback = collect_lists(replies, need)
            for key in sorted(need.difference(lists) & fallback.keys()):
                lists[key] = f"{_REPLY_SOURCE}\n\n{fallback[key]}"
        return lists
