
from __future__ import annotations

import logging
import secrets
import string
from datetime import datetime, timedelta
from html import escape

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger("safobuilder.kino")


def _generate_code(length: int = 6) -> str:
    """Tasodifiy kino kodi."""
    return "".join(
        secrets.choice(string.digits)
        for _ in range(length)
    )


class KinoBot(ChildBot):
    """
    SafoBuilder kino bot.

    Imkoniyatlar:
    - Kino va videolarni kod bilan saqlash
    - Kino kodini qidirish
    - Oxirgi kinolar ro'yxati
    - Bepul sinov muddati
    - Pullik obuna
    - To'lov chekini yuborish
    - Admin orqali to'lovni tasdiqlash yoki rad etish
    - Kanalga avtomatik kino e'loni
    """

    DEFAULT_TRIAL_DAYS = 3
    DEFAULT_SUB_PRICE = 29_990
    DEFAULT_SUB_DAYS = 15

    # --------------------------------------------------
    # SETTINGS
    # --------------------------------------------------

    def _trial_days(self) -> int:
        try:
            value = int(
                self.settings.get(
                    "trial_days",
                    self.DEFAULT_TRIAL_DAYS,
                )
            )
            return max(0, min(value, 365))
        except (TypeError, ValueError):
            return self.DEFAULT_TRIAL_DAYS

    def _sub_price(self) -> int:
        try:
            value = int(
                self.settings.get(
                    "subscription_price",
                    self.DEFAULT_SUB_PRICE,
                )
            )
            return max(1, min(value, 1_000_000_000))
        except (TypeError, ValueError):
            return self.DEFAULT_SUB_PRICE

    def _sub_days(self) -> int:
        try:
            value = int(
                self.settings.get(
                    "subscription_days",
                    self.DEFAULT_SUB_DAYS,
                )
            )
            return max(1, min(value, 3650))
        except (TypeError, ValueError):
            return self.DEFAULT_SUB_DAYS

    @staticmethod
    def _parse_datetime(value: str | None):
        if not value:
            return None

        try:
            parsed = datetime.fromisoformat(value)

            if parsed.tzinfo is not None:
                parsed = parsed.replace(tzinfo=None)

            return parsed

        except (ValueError, TypeError):
            return None

    async def _persist(self):
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    # --------------------------------------------------
    # MENU
    # --------------------------------------------------

    def _main_menu(self, is_owner: bool) -> dict:
        rows = [
            [{"text": "🔎 Kino qidirish", "callback_data": "kino:search"}],
            [{"text": "🆕 Yangi kinolar", "callback_data": "kino:latest"}],
            [{"text": "💎 Obunam", "callback_data": "kino:mysub"}],
            [{"text": "ℹ️ Yordam", "callback_data": "kino:help"}],
        ]

        if is_owner:
            rows.append([
                {
                    "text": "📊 Statistika",
                    "callback_data": "kino:stats",
                }
            ])

        return {"inline_keyboard": rows}

    # --------------------------------------------------
    # REGISTRATION AND SUBSCRIPTION
    # --------------------------------------------------

    def _ensure_registered(self, chat_id: int) -> bool:
        registered = self.settings.setdefault(
            "user_registered_at",
            {},
        )

        key = str(chat_id)

        if key in registered:
            return False

        registered[key] = datetime.utcnow().isoformat()
        return True

    def _has_access(self, chat_id: int) -> bool:
        if self.is_admin(chat_id):
            return True

        now = datetime.utcnow()
        registered = self.settings.get(
            "user_registered_at",
            {},
        )

        registered_at = self._parse_datetime(
            registered.get(str(chat_id))
        )

        if registered_at:
            trial_end = registered_at + timedelta(
                days=self._trial_days()
            )

            if now < trial_end:
                return True

        subscriptions = self.settings.get(
            "user_subscription_expires",
            {},
        )

        expires_at = self._parse_datetime(
            subscriptions.get(str(chat_id))
        )

        return bool(expires_at and expires_at > now)

    def _subscription_remaining(self, chat_id: int) -> int:
        subscriptions = self.settings.get(
            "user_subscription_expires",
            {},
        )

        expires_at = self._parse_datetime(
            subscriptions.get(str(chat_id))
        )

        if not expires_at:
            return 0

        seconds = (expires_at - datetime.utcnow()).total_seconds()

        if seconds <= 0:
            return 0

        return max(1, int(seconds // 86400) + 1)

    async def _send_paywall(self, chat_id: int) -> None:
        price = self._sub_price()
        days = self._sub_days()

        card = escape(
            str(
                self.settings.get(
                    "payment_card_number",
                    "Karta hali sozlanmagan",
                )
            )
        )

        await self.send_message(
            chat_id,
            (
                "⏳ <b>Bepul sinov muddati tugadi.</b>\n\n"
                f"💎 Obuna: <b>{price:,} so'm</b>\n"
                f"📅 Muddat: {days} kun\n\n"
                f"💳 Karta: <code>{card}</code>\n\n"
                "To'lovni amalga oshirgach, chek rasmini "
                "shu botga yuboring."
            ).replace(",", " "),
            parse_mode="HTML",
        )

    # --------------------------------------------------
    # MAIN UPDATE
    # --------------------------------------------------

    async def handle_update(self, update: dict) -> None:
        message = update.get("message")
        callback = update.get("callback_query")

        if callback:
            await self._handle_callback(callback)
            return

        if not message:
            return

        chat_id = message.get("chat", {}).get("id")

        if not chat_id:
            return

        chat_id = int(chat_id)
        text = (message.get("text") or "").strip()

        # Admin videoni yuklaydi
        if "video" in message and self.is_admin(chat_id):
            await self._save_movie(message, chat_id)
            return

        # To'lov cheki
        if "photo" in message and not self.is_admin(chat_id):
            if not self._has_access(chat_id):
                await self._submit_payment_receipt(
                    message,
                    chat_id,
                )
                return

        # Obuna narxini o'zgartirish
        if text.startswith("/obunanarxi"):
            if not self.is_owner(chat_id):
                return

            parts = text.split()

            if (
                len(parts) != 3
                or not parts[1].isdigit()
                or not parts[2].isdigit()
            ):
                await self.send_message(
                    chat_id,
                    "Foydalanish:\n"
                    "/obunanarxi NARX KUN\n\n"
                    "Masalan: /obunanarxi 29990 15",
                )
                return

            price = int(parts[1])
            days = int(parts[2])

            if not (1 <= price <= 1_000_000_000):
                await self.send_message(
                    chat_id,
                    "❌ Narx noto'g'ri.",
                )
                return

            if not (1 <= days <= 3650):
                await self.send_message(
                    chat_id,
                    "❌ Kun soni 1 dan 3650 gacha bo'lishi kerak.",
                )
                return

            self.settings["subscription_price"] = price
            self.settings["subscription_days"] = days

            await self._persist()

            await self.send_message(
                chat_id,
                f"✅ Obuna narxi: {price:,} so'm / {days} kun".replace(",", " "),
            )
            return

        # Karta raqamini sozlash
        if text.startswith("/karta"):
            if not self.is_owner(chat_id):
                return

            card = text[len("/karta"):].strip()

            if not card or len(card) > 100:
                await self.send_message(
                    chat_id,
                    "Foydalanish: /karta KARTA_MALUMOTI",
                )
                return

            self.settings["payment_card_number"] = card
            await self._persist()

            await self.send_message(
                chat_id,
                "✅ Karta ma'lumoti saqlandi.",
            )
            return

        # Kanalga avtopost
        if text.startswith("/kanalpost"):
            if not self.is_owner(chat_id):
                return

            parts = text.split(maxsplit=1)

            if (
                len(parts) != 2
                or not (
                    parts[1].startswith("@")
                    or parts[1].startswith("-100")
                )
            ):
                await self.send_message(
                    chat_id,
                    "Foydalanish: /kanalpost @kanal",
                )
                return

            self.settings["post_channel"] = parts[1].strip()
            self.settings["post_channel_id"] = parts[1].strip()

            await self._persist()

            await self.send_message(
                chat_id,
                "✅ Kanal saqlandi.\n"
                "Botni kanalga admin qilib qo'shing.",
            )
            return

        if text == "/kanalpostoff":
            if not self.is_owner(chat_id):
                return

            self.settings.pop("post_channel", None)
            self.settings.pop("post_channel_id", None)

            await self._persist()

            await self.send_message(
                chat_id,
                "✅ Kanalga avtomatik post o'chirildi.",
            )
            return

        # Start
        if text == "/start" or text.startswith("/start "):
            self._ensure_registered(chat_id)
            await self._persist()

            if text.startswith("/start code_"):
                code = text.split("code_", 1)[1].strip()

                await self._send_movie_by_code(
                    chat_id,
                    code,
                )
                return

            await self.send_message(
                chat_id,
                "🎬 <b>Kino botga xush kelibsiz!</b>\n\n"
                "Kino kodini yuboring yoki menyudan foydalaning.",
                parse_mode="HTML",
                reply_markup=self._main_menu(
                    self.is_owner(chat_id)
                ),
            )
            return

        # Kino kodi
        if text.isdigit():
            await self._send_movie_by_code(
                chat_id,
                text,
            )
            return

    # --------------------------------------------------
    # CALLBACKS
    # --------------------------------------------------

    async def _handle_callback(self, callback: dict):
        callback_id = callback.get("id")
        chat_id = callback.get("from", {}).get("id")
        data = callback.get("data", "")

        if not callback_id or not chat_id:
            return

        chat_id = int(chat_id)

        if data == "kino:search":
            await self.answer_callback(callback_id)

            await self.send_message(
                chat_id,
                "🔎 Kino kodini yuboring.\n\n"
                "Masalan: 482913",
            )
            return

        if data == "kino:latest":
            movies = self.settings.get("movies", {})

            sorted_movies = sorted(
                movies.items(),
                key=lambda item: (
                    item[1].get("added_at", "")
                    if isinstance(item[1], dict)
                    else ""
                ),
                reverse=True,
            )

            last_movies = sorted_movies[:10]

            if last_movies:
                lines = [
                    f"🔑 <code>{escape(code)}</code>"
                    for code, _ in last_movies
                ]

                text = (
                    "🆕 <b>Oxirgi qo'shilgan kinolar:</b>\n\n"
                    + "\n".join(lines)
                )
            else:
                text = "Hozircha kino mavjud emas."

            await self.answer_callback(callback_id)

            await self.send_message(
                chat_id,
                text,
                parse_mode="HTML",
            )
            return

        if data == "kino:help":
            await self.answer_callback(callback_id)

            await self.send_message(
                chat_id,
                "ℹ️ <b>Yordam</b>\n\n"
                "Kino kodini yuboring. Bot mavjud bo'lsa, "
                "videoni yuboradi.\n\n"
                "Obuna haqida: 💎 Obunam.",
                parse_mode="HTML",
            )
            return

        if data == "kino:mysub":
            await self.answer_callback(callback_id)

            if self._has_access(chat_id):
                remaining = self._subscription_remaining(chat_id)

                await self.send_message(
                    chat_id,
                    "✅ Sizda kino ko'rish huquqi faol.\n"
                    + (
                        f"📅 Pullik obuna qolgan: {remaining} kun."
                        if remaining
                        else "🎁 Siz bepul sinov muddatidasiz."
                    ),
                )
            else:
                await self._send_paywall(chat_id)

            return

        if data == "kino:stats":
            if not self.is_owner(chat_id):
                await self.answer_callback(
                    callback_id,
                    "Bu bo'lim faqat bot egasi uchun.",
                    show_alert=True,
                )
                return

            movies = self.settings.get("movies", {})
            subscriptions = self.settings.get(
                "user_subscription_expires",
                {},
            )

            active_subs = sum(
                1
                for value in subscriptions.values()
                if (
                    self._parse_datetime(value)
                    and self._parse_datetime(value) > datetime.utcnow()
                )
            )

            users = self.settings.get(
                "user_registered_at",
                {},
            )

            await self.answer_callback(callback_id)

            await self.send_message(
                chat_id,
                "📊 <b>Kino bot statistikasi</b>\n\n"
                f"🎬 Kinolar: {len(movies)} ta\n"
                f"👥 Ro'yxatdan o'tganlar: {len(users)} ta\n"
                f"💎 Faol obunachilar: {active_subs} ta",
                parse_mode="HTML",
            )
            return

        # To'lov tasdiqlash
        if data.startswith("kinopay:approve:"):
            if not self.is_admin(chat_id):
                await self.answer_callback(
                    callback_id,
                    "Ruxsat yo'q.",
                    show_alert=True,
                )
                return

            try:
                target_id = int(data.split(":")[2])
            except (ValueError, IndexError):
                await self.answer_callback(
                    callback_id,
                    "Noto'g'ri foydalanuvchi.",
                    show_alert=True,
                )
                return

            await self._approve_payment(
                target_id,
                callback,
            )
            return

        # To'lovni rad etish
        if data.startswith("kinopay:reject:"):
            if not self.is_admin(chat_id):
                await self.answer_callback(
                    callback_id,
                    "Ruxsat yo'q.",
                    show_alert=True,
                )
                return

            try:
                target_id = int(data.split(":")[2])
            except (ValueError, IndexError):
                await self.answer_callback(
                    callback_id,
                    "Noto'g'ri foydalanuvchi.",
                    show_alert=True,
                )
                return

            await self.answer_callback(
                callback_id,
                "To'lov rad etildi.",
            )

            await self.send_message(
                target_id,
                "❌ To'lov chekingiz rad etildi.\n"
                "Iltimos, chekni tekshirib qayta yuboring.",
            )
            return

        await self.answer_callback(callback_id)

    # --------------------------------------------------
    # SEND MOVIE
    # --------------------------------------------------

    async def _send_movie_by_code(
        self,
        chat_id: int,
        code: str,
    ):
        movies = self.settings.get("movies", {})
        movie = movies.get(code)

        if not movie:
            await self.send_message(
                chat_id,
                "❌ Bunday kodli kino topilmadi.",
            )
            return

        if not self._has_access(chat_id):
            await self._send_paywall(chat_id)
            return

        try:
            source_chat = int(movie["chat_id"])
            message_id = int(movie["message_id"])

        except (KeyError, ValueError, TypeError):
            logger.exception("Kino ma'lumoti buzilgan: %s", code)

            await self.send_message(
                chat_id,
                "❌ Ushbu kino hozir mavjud emas.",
            )
            return

        result = await self.call_api(
            "copyMessage",
            chat_id=chat_id,
            from_chat_id=source_chat,
            message_id=message_id,
        )

        if not result.get("ok"):
            await self.send_message(
                chat_id,
                "❌ Videoni yuborishda xatolik yuz berdi.",
            )
            return

        ad = self.get_ad_text()

        if ad:
            await self.send_message(
                chat_id,
                f"📢 {ad}",
            )

    # --------------------------------------------------
    # SAVE MOVIE
    # --------------------------------------------------

    async def _save_movie(
        self,
        message: dict,
        owner_chat_id: int,
    ):
        movies = self.settings.setdefault("movies", {})

        # Takrorlanmaydigan kod yaratish
        for _ in range(100):
            code = _generate_code()

            if code not in movies:
                break
        else:
            await self.send_message(
                owner_chat_id,
                "❌ Kino kodi yaratib bo'lmadi. Qayta urinib ko'ring.",
            )
            return

        movies[code] = {
            "chat_id": int(owner_chat_id),
            "message_id": int(message["message_id"]),
            "added_at": datetime.utcnow().isoformat(),
        }

        await self._persist()

        await self.send_message(
            owner_chat_id,
            f"✅ <b>Kino saqlandi!</b>\n\n"
            f"🔑 Kod: <code>{code}</code>",
            parse_mode="HTML",
        )

        channel = (
            self.settings.get("post_channel")
            or self.settings.get("post_channel_id")
        )

        if not channel:
            return

        bot_username = getattr(
            self.bot_row,
            "bot_username",
            None,
        )

        if not bot_username:
            return

        deep_link = (
            f"https://t.me/{bot_username}?start=code_{code}"
        )

        try:
            result = await self.send_message(
                channel,
                "🎬 <b>Yangi kino qo'shildi!</b>\n\n"
                f"🔑 Kod: <code>{code}</code>",
                parse_mode="HTML",
                reply_markup={
                    "inline_keyboard": [[
                        {
                            "text": "▶️ Kinoni ko'rish",
                            "url": deep_link,
                        }
                    ]]
                },
            )

            if not result.get("ok"):
                await self.send_message(
                    owner_chat_id,
                    "⚠️ Kino saqlandi, lekin kanalga post yuborilmadi. "
                    "Botning kanal adminligini tekshiring.",
                )

        except Exception:
            logger.exception("Kanalga kino posti yuborilmadi")

            await self.send_message(
                owner_chat_id,
                "⚠️ Kino saqlandi, ammo kanalga post yuborilmadi.",
            )

    # --------------------------------------------------
    # PAYMENT RECEIPTS
    # --------------------------------------------------

    async def _submit_payment_receipt(
        self,
        message: dict,
        chat_id: int,
    ):
        owner_id = self.settings.get("owner_telegram_id")

        if not owner_id:
            await self.send_message(
                chat_id,
                "⚠️ To'lov qabul qiluvchi admin sozlanmagan.",
            )
            return

        photo = message.get("photo", [])

        if not photo:
            return

        receipt_file_id = photo[-1].get("file_id")

        if not receipt_file_id:
            return

        try:
            result = await self.call_api(
                "sendPhoto",
                chat_id=owner_id,
                photo=receipt_file_id,
                caption=(
                    f"🧾 Yangi obuna cheki\n"
                    f"👤 Foydalanuvchi: {chat_id}\n"
                    f"💎 Narx: {self._sub_price():,} so'm\n"
                    f"📅 Muddat: {self._sub_days()} kun"
                ).replace(",", " "),
                reply_markup={
                    "inline_keyboard": [[
                        {
                            "text": "✅ Tasdiqlash",
                            "callback_data": f"kinopay:approve:{chat_id}",
                        },
                        {
                            "text": "❌ Rad etish",
                            "callback_data": f"kinopay:reject:{chat_id}",
                        },
                    ]]
                },
            )

            if not result.get("ok"):
                await self.send_message(
                    chat_id,
                    "❌ Chek adminга yuborilmadi. Keyinroq urinib ko'ring.",
                )
                return

            await self.send_message(
                chat_id,
                "✅ Chekingiz adminga yuborildi.\n"
                "Tekshiruv natijasini kuting.",
            )

        except Exception:
            logger.exception("To'lov cheki yuborilmadi")

            await self.send_message(
                chat_id,
                "❌ Chekni yuborishda xatolik yuz berdi.",
            )

    # --------------------------------------------------
    # APPROVE PAYMENT
    # --------------------------------------------------

    async def _approve_payment(
        self,
        target_id: int,
        callback: dict,
    ):
        if not self.is_admin(
            callback.get("from", {}).get("id", 0)
        ):
            await self.answer_callback(
                callback["id"],
                "Ruxsat yo'q.",
                show_alert=True,
            )
            return

        subscriptions = self.settings.setdefault(
            "user_subscription_expires",
            {},
        )

        key = str(target_id)
        now = datetime.utcnow()

        current_expiry = self._parse_datetime(
            subscriptions.get(key)
        )

        base = (
            current_expiry
            if current_expiry and current_expiry > now
            else now
        )

        new_expiry = base + timedelta(
            days=self._sub_days()
        )

        subscriptions[key] = new_expiry.isoformat()

        await self._persist()

        await self.answer_callback(
            callback["id"],
            "Obuna tasdiqlandi!",
        )

        await self.send_message(
            target_id,
            "✅ <b>To'lovingiz tasdiqlandi!</b>\n\n"
            f"💎 Obuna muddati: {self._sub_days()} kun\n"
            f"📅 Tugash sanasi: {new_expiry.strftime('%d.%m.%Y')}\n\n"
            "Endi kinolardan foydalanishingiz mumkin.",
            parse_mode="HTML",
        )
