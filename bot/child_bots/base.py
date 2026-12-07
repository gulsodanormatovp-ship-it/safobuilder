
from __future__ import annotations

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from datetime import datetime
from html import escape
from typing import Any

import httpx

logger = logging.getLogger("safobuilder.childbot")


class ChildBot(ABC):
    """
    SafoBuilder Professional Child Bot Engine.

    Barcha child botlar shu klassdan foydalanadi.
    Mavjud child botlar bilan mos interfeys saqlangan.
    """

    API_TIMEOUT = 20
    MAX_RETRIES = 3
    RATE_LIMIT = 8
    RATE_WINDOW = 10
    MAX_BROADCAST_USERS = 5000

    LEVELS = [
        (0, "🆕 Yangi"),
        (50, "🥉 Bronza"),
        (200, "🥈 Kumush"),
        (500, "🥇 Oltin"),
        (1000, "💎 Olmos"),
    ]

    def __init__(self, bot_row):
        self.bot_row = bot_row
        self.token = bot_row.bot_token
        self.settings: dict[str, Any] = self._load_settings(
            bot_row.settings_json
        )

        self.api_base = f"https://api.telegram.org/bot{self.token}"

        self._http: httpx.AsyncClient | None = None
        self._rate_history = defaultdict(deque)
        self._locks = defaultdict(asyncio.Lock)

        self._closed = False

    # --------------------------------------------------
    # SETTINGS
    # --------------------------------------------------

    @staticmethod
    def _load_settings(raw):
        try:
            data = json.loads(raw or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            logger.exception("Bot settings JSON buzilgan")
            return {}

    async def save_settings(self, session):
        self.bot_row.settings_json = json.dumps(
            self.settings,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        session.add(self.bot_row)

    async def persist(self):
        from database.db import get_session

        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def close(self):
        self._closed = True

        if self._http and not self._http.is_closed:
            await self._http.aclose()

    # --------------------------------------------------
    # TELEGRAM API
    # --------------------------------------------------

    async def _client(self):
        if self._closed:
            raise RuntimeError("Bot yopilgan")

        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self.API_TIMEOUT,
                    connect=10,
                ),
                limits=httpx.Limits(
                    max_connections=30,
                    max_keepalive_connections=10,
                ),
            )

        return self._http

    async def call_api(self, method: str, **params) -> dict:
        """
        Telegram API uchun timeout, retry va 429 nazorati.
        """
        client = await self._client()
        url = f"{self.api_base}/{method}"

        for attempt in range(self.MAX_RETRIES):
            try:
                response = await client.post(url, json=params)

                if response.status_code == 429:
                    try:
                        retry_after = response.json().get(
                            "parameters", {}
                        ).get("retry_after", 2)
                    except ValueError:
                        retry_after = 2

                    await asyncio.sleep(
                        min(max(float(retry_after), 1), 30)
                    )
                    continue

                response.raise_for_status()
                result = response.json()

                if not result.get("ok"):
                    logger.warning(
                        "Telegram API xatosi: %s",
                        result.get("description", method),
                    )

                return result

            except (
                httpx.TimeoutException,
                httpx.NetworkError,
            ):
                if attempt == self.MAX_RETRIES - 1:
                    logger.exception(
                        "Telegram API ulanish xatosi: %s", method
                    )
                    raise

                await asyncio.sleep(2 ** attempt)

            except httpx.HTTPStatusError:
                logger.exception(
                    "Telegram HTTP xatosi: %s", method
                )
                raise

        return {"ok": False, "description": "API retry limit"}

    async def send_message(
        self,
        chat_id: int,
        text: str,
        **kwargs,
    ) -> dict:
        return await self.call_api(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            **kwargs,
        )

    async def answer_callback(
        self,
        callback_query_id: str,
        text: str = "",
        show_alert: bool = False,
    ) -> dict:
        return await self.call_api(
            "answerCallbackQuery",
            callback_query_id=callback_query_id,
            text=text,
            show_alert=show_alert,
        )

    # --------------------------------------------------
    # USER MANAGEMENT
    # --------------------------------------------------

    def track_user(self, chat_id: int):
        users = self.settings.setdefault("known_users", [])

        if chat_id not in users:
            users.append(chat_id)

    def is_blocked(self, chat_id: int) -> bool:
        return chat_id in self.settings.get("blocked_users", [])

    def block_user(self, chat_id: int):
        blocked = self.settings.setdefault("blocked_users", [])

        if chat_id not in blocked:
            blocked.append(chat_id)

    def unblock_user(self, chat_id: int):
        blocked = self.settings.setdefault("blocked_users", [])

        if chat_id in blocked:
            blocked.remove(chat_id)

    def is_owner(self, chat_id: int) -> bool:
        return int(chat_id) == int(
            self.settings.get("owner_telegram_id") or 0
        )

    def is_admin(self, chat_id: int) -> bool:
        admins = self.settings.get("admins", [])

        return (
            self.is_owner(chat_id)
            or chat_id in admins
            or str(chat_id) in [str(x) for x in admins]
        )

    def get_ad_text(self):
        return self.settings.get("ad_text")

    # --------------------------------------------------
    # BALANCE AND POINTS
    # --------------------------------------------------

    def get_balance(self, chat_id: int) -> int:
        balances = self.settings.get("user_balances", {})
        return int(balances.get(str(chat_id), 0))

    def add_points(self, chat_id: int, amount: int = 1):
        if amount <= 0:
            return

        points = self.settings.setdefault("user_points", {})
        key = str(chat_id)

        points[key] = int(points.get(key, 0)) + amount

    def get_points(self, chat_id: int) -> int:
        return int(
            self.settings.get("user_points", {}).get(str(chat_id), 0)
        )

    def get_level(self, chat_id: int) -> str:
        points = self.get_points(chat_id)
        level = self.LEVELS[0][1]

        for threshold, name in self.LEVELS:
            if points >= threshold:
                level = name

        return level

    # --------------------------------------------------
    # RATE LIMIT
    # --------------------------------------------------

    def check_rate_limit(
        self,
        chat_id: int,
        max_per_10s: int = RATE_LIMIT,
    ) -> bool:
        now = time.monotonic()
        history = self._rate_history[chat_id]

        while history and now - history[0] > self.RATE_WINDOW:
            history.popleft()

        if len(history) >= max_per_10s:
            return False

        history.append(now)
        return True

    # --------------------------------------------------
    # FORCED SUBSCRIPTION
    # --------------------------------------------------

    async def check_forced_subscription(
        self,
        chat_id: int,
    ) -> bool:
        required = self.settings.get("required_channel")

        if not required or self.is_admin(chat_id):
            return True

        result = await self.call_api(
            "getChatMember",
            chat_id=required,
            user_id=chat_id,
        )

        if not result.get("ok"):
            logger.warning(
                "Obuna tekshiruvi bajarilmadi: %s",
                result.get("description"),
            )
            return False

        status = result.get("result", {}).get("status")

        return status in (
            "member",
            "administrator",
            "creator",
        )

    async def send_forced_sub_prompt(self, chat_id: int):
        required = self.settings.get("required_channel", "")
        username = str(required).lstrip("@")

        link = f"https://t.me/{username}"

        await self.call_api(
            "sendMessage",
            chat_id=chat_id,
            text=(
                "⚠️ Botdan foydalanish uchun "
                "avval kanalga obuna bo'ling."
            ),
            reply_markup={
                "inline_keyboard": [
                    [
                        {
                            "text": "📢 Kanalga o'tish",
                            "url": link,
                        }
                    ],
                    [
                        {
                            "text": "✅ Tekshirish",
                            "callback_data": "checksub",
                        }
                    ],
                ]
            },
        )

    # --------------------------------------------------
    # COMMON UPDATE PROCESSOR
    # --------------------------------------------------

    async def process_common_update(
        self,
        update: dict,
        session,
    ) -> bool:

        message = update.get("message") or {}
        callback = update.get("callback_query") or {}

        chat_id = (
            (message.get("chat") or {}).get("id")
            or (callback.get("from") or {}).get("id")
        )

        if chat_id is None:
            return True

        chat_id = int(chat_id)

        if self.is_blocked(chat_id):
            return False

        # Obuna tekshirish tugmasi spam limitdan mustasno.
        if callback.get("data") == "checksub":
            subscribed = await self.check_forced_subscription(chat_id)

            await self.answer_callback(
                callback["id"],
                (
                    "✅ Obuna tasdiqlandi!"
                    if subscribed
                    else "❌ Avval kanalga obuna bo'ling."
                ),
                show_alert=True,
            )

            if not subscribed:
                await self.send_forced_sub_prompt(chat_id)

            return False

        if not self.check_rate_limit(chat_id):
            return False

        if not await self.check_forced_subscription(chat_id):
            await self.send_forced_sub_prompt(chat_id)
            return False

        self.track_user(chat_id)

        if message:
            self.add_points(chat_id, 1)

        await self.save_settings(session)
        await session.commit()

        return True

    # --------------------------------------------------
    # UNIVERSAL USER COMMANDS
    # --------------------------------------------------

    async def handle_universal_user_commands(
        self,
        update: dict,
        session,
    ) -> bool:

        message = update.get("message")

        if not message:
            return False

        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()

        if text == "/ballim":
            await self.send_message(
                chat_id,
                f"⭐ Ballaringiz: {self.get_points(chat_id)}\n"
                f"🏅 Darajangiz: {self.get_level(chat_id)}",
            )
            return True

        if text == "/reyting":
            points = self.settings.get("user_points", {})

            top = sorted(
                points.items(),
                key=lambda item: int(item[1]),
                reverse=True,
            )[:10]

            if not top:
                await self.send_message(
                    chat_id,
                    "🏆 Hali reyting bo'sh.",
                )
                return True

            medals = ["🥇", "🥈", "🥉"]

            lines = [
                f"{medals[i] if i < 3 else str(i + 1) + '.'} "
                f"{uid} — {score} ball"
                for i, (uid, score) in enumerate(top)
            ]

            await self.send_message(
                chat_id,
                "🏆 <b>TOP-10 reyting</b>\n\n"
                + "\n".join(lines),
                parse_mode="HTML",
            )
            return True

        return False

    # --------------------------------------------------
    # OWNER AND ADMIN COMMANDS
    # --------------------------------------------------

    async def handle_owner_commands(
        self,
        update: dict,
        session,
    ) -> bool:

        message = update.get("message")

        if not message:
            return False

        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()

        # OWNER ONLY
        if self.is_owner(chat_id):

            if text.startswith("/addadmin"):
                parts = text.split()

                if len(parts) != 2 or not parts[1].isdigit():
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /addadmin USER_ID",
                    )
                    return True

                uid = int(parts[1])
                admins = self.settings.setdefault("admins", [])

                if uid not in admins:
                    admins.append(uid)

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    f"✅ Admin qo'shildi: {uid}",
                )
                return True

            if text.startswith("/removeadmin"):
                parts = text.split()

                if len(parts) != 2 or not parts[1].isdigit():
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /removeadmin USER_ID",
                    )
                    return True

                uid = int(parts[1])
                admins = self.settings.setdefault("admins", [])

                self.settings["admins"] = [
                    x for x in admins if int(x) != uid
                ]

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    f"✅ Admin olib tashlandi: {uid}",
                )
                return True

            if text == "/adminlar":
                admins = self.settings.get("admins", [])

                await self.send_message(
                    chat_id,
                    "👮 <b>Adminlar:</b>\n\n"
                    + (
                        "\n".join(map(str, admins))
                        if admins
                        else "Qo'shimcha adminlar yo'q."
                    ),
                    parse_mode="HTML",
                )
                return True

            if text.startswith("/balance+"):
                parts = text.split()

                if (
                    len(parts) != 3
                    or not parts[1].isdigit()
                    or not parts[2].isdigit()
                    or int(parts[2]) <= 0
                    or int(parts[2]) > 50_000_000
                ):
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /balance+ USER_ID SUMMA",
                    )
                    return True

                balances = self.settings.setdefault(
                    "user_balances", {}
                )

                key = parts[1]
                balances[key] = int(balances.get(key, 0)) + int(parts[2])

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    f"✅ Yangi balans: {balances[key]:,} so'm".replace(",", " "),
                )
                return True

            if text.startswith("/balance-"):
                parts = text.split()

                if (
                    len(parts) != 3
                    or not parts[1].isdigit()
                    or not parts[2].isdigit()
                    or int(parts[2]) <= 0
                    or int(parts[2]) > 50_000_000
                ):
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /balance- USER_ID SUMMA",
                    )
                    return True

                balances = self.settings.setdefault(
                    "user_balances", {}
                )

                key = parts[1]
                current = int(balances.get(key, 0))
                amount = int(parts[2])

                if current < amount:
                    await self.send_message(
                        chat_id,
                        "❌ Balansda yetarli mablag' yo'q.",
                    )
                    return True

                balances[key] = current - amount

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    f"✅ Yangi balans: {balances[key]:,} so'm".replace(",", " "),
                )
                return True

            if text == "/majburiyoff":
                self.settings.pop("required_channel", None)

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "✅ Majburiy obuna o'chirildi.",
                )
                return True

            if text.startswith("/majburiy"):
                parts = text.split()

                if len(parts) != 2 or not parts[1].startswith("@"):
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /majburiy @kanal",
                    )
                    return True

                self.settings["required_channel"] = parts[1]

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "✅ Majburiy kanal o'rnatildi.",
                )
                return True

            if text == "/reklamaoff":
                self.settings.pop("ad_text", None)

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "✅ Reklama o'chirildi.",
                )
                return True

            if text.startswith("/reklama"):
                ad_text = text[len("/reklama"):].strip()

                if not ad_text:
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /reklama MATN",
                    )
                    return True

                self.settings["ad_text"] = ad_text

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "✅ Reklama saqlandi.",
                )
                return True

        # OWNER + ADMIN
        if self.is_admin(chat_id):

            if text.startswith("/block"):
                parts = text.split()

                if len(parts) != 2 or not parts[1].isdigit():
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /block USER_ID",
                    )
                    return True

                self.block_user(int(parts[1]))

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "⛔ Foydalanuvchi bloklandi.",
                )
                return True

            if text.startswith("/unblock"):
                parts = text.split()

                if len(parts) != 2 or not parts[1].isdigit():
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /unblock USER_ID",
                    )
                    return True

                self.unblock_user(int(parts[1]))

                await self.save_settings(session)
                await session.commit()

                await self.send_message(
                    chat_id,
                    "✅ Blokdan chiqarildi.",
                )
                return True

            if text.startswith("/broadcast"):
                broadcast_text = text[len("/broadcast"):].strip()

                if not broadcast_text:
                    await self.send_message(
                        chat_id,
                        "Foydalanish: /broadcast XABAR",
                    )
                    return True

                users = self.settings.get("known_users", [])

                if len(users) > self.MAX_BROADCAST_USERS:
                    await self.send_message(
                        chat_id,
                        "❌ Juda ko'p foydalanuvchi. "
                        "Xabarni qismlarga bo'lib yuboring.",
                    )
                    return True

                sent = 0
                failed = 0

                for uid in users:
                    if uid == chat_id or self.is_blocked(uid):
                        continue

                    try:
                        result = await self.send_message(
                            uid,
                            broadcast_text,
                        )

                        if result.get("ok"):
                            sent += 1
                        else:
                            failed += 1

                    except Exception:
                        failed += 1
                        logger.exception(
                            "Broadcast xatosi: %s", uid
                        )

                    await asyncio.sleep(0.05)

                await self.send_message(
                    chat_id,
                    f"📢 Yuborildi: {sent}\n"
                    f"❌ Xatolik: {failed}",
                )
                return True

        return False

    # --------------------------------------------------
    # CHILD BOT HANDLER
    # --------------------------------------------------

    @abstractmethod
    async def handle_update(self, update: dict) -> None:
        """
        Har bir bot turi o'zining update handlerini yozadi.
        """
        raise NotImplementedError
