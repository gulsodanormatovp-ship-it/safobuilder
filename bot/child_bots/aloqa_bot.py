
import logging
from html import escape

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class AloqaBot(ChildBot):
    """Professional tugmali aloqa va murojaatlar bot."""

    def _owner_id(self):
        value = self.settings.get("owner_telegram_id")
        try:
            return int(value) if value else None
        except (TypeError, ValueError):
            return None

    def _is_owner(self, user_id):
        return self._owner_id() == int(user_id)

    def _threads(self):
        value = self.settings.get("threads", {})
        if not isinstance(value, dict):
            value = {}
            self.settings["threads"] = value
        return value

    def _tickets(self):
        value = self.settings.get("tickets", {})
        if not isinstance(value, dict):
            value = {}
            self.settings["tickets"] = value
        return value

    async def _save(self):
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def _html(self, chat_id, text, **kwargs):
        return await self.call_api(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            **kwargs,
        )

    def _user_menu(self):
        return {
            "keyboard": [
                [{"text": "✉️ Murojaat yuborish"}],
                [{"text": "📋 Murojaatlarim"}, {"text": "ℹ️ Yordam"}],
            ],
            "resize_keyboard": True,
        }

    def _admin_menu(self):
        return {
            "keyboard": [
                [{"text": "📊 Statistika"}, {"text": "📨 Murojaatlar"}],
                [{"text": "🏠 Bosh menyu"}],
            ],
            "resize_keyboard": True,
        }

    async def _start_contact(self, chat_id):
        if not self._owner_id():
            await self.send_message(
                chat_id,
                "⚠️ Hozircha aloqa xizmati sozlanmagan.",
            )
            return

        self.settings.setdefault("writing", {})[str(chat_id)] = True
        await self._save()

        await self._html(
            chat_id,
            "✉️ <b>Murojaat yuborish</b>\n\n"
            "Xabaringizni yuboring. Matn, rasm, video yoki hujjat yuborishingiz mumkin.\n\n"
            "Bekor qilish uchun «❌ Bekor qilish» tugmasini bosing.",
            reply_markup={
                "keyboard": [[{"text": "❌ Bekor qilish"}]],
                "resize_keyboard": True,
            },
        )

    async def _send_admin_contact(self, message):
        owner_id = self._owner_id()
        user_id = message["chat"]["id"]

        if not owner_id:
            return

        user = message.get("from", {})
        username = user.get("username")
        full_name = " ".join(
            str(user.get(key, "")).strip()
            for key in ("first_name", "last_name")
            if user.get(key)
        )

        header = (
            "📨 <b>YANGI MUROJAAT</b>\n\n"
            f"👤 Ism: {escape(full_name or 'Noma’lum')}\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"🔗 Username: @{escape(username) if username else 'yo‘q'}\n\n"
            "👇 Javob berish uchun ushbu xabarga Reply qiling."
        )

        try:
            result = await self._html(
                owner_id,
                header,
                reply_markup={
                    "inline_keyboard": [[
                        {
                            "text": "🔒 Murojaatni yopish",
                            "callback_data": f"aloqa:close:{user_id}",
                        }
                    ]]
                },
            )

            admin_message_id = result.get("result", {}).get("message_id")

            copied = await self.call_api(
                "copyMessage",
                chat_id=owner_id,
                from_chat_id=user_id,
                message_id=message["message_id"],
            )

            copied_id = copied.get("result", {}).get("message_id")

            if admin_message_id:
                self._threads()[str(admin_message_id)] = user_id

            if copied_id:
                self._threads()[str(copied_id)] = user_id

            tickets = self._tickets()
            ticket = tickets.setdefault(str(user_id), {
                "count": 0,
                "status": "open",
            })
            ticket["count"] = int(ticket.get("count", 0)) + 1
            ticket["status"] = "open"

            await self._save()

            await self.send_message(
                user_id,
                "✅ Murojaatingiz adminga yuborildi!\n"
                "Javob kelganda shu bot orqali olasiz.",
                reply_markup=self._user_menu(),
            )

        except Exception:
            logger.exception("Murojaatni adminga yuborishda xatolik")
            await self.send_message(
                user_id,
                "❌ Xabar yuborilmadi. Iltimos, keyinroq urinib ko‘ring.",
                reply_markup=self._user_menu(),
            )

    async def _admin_reply(self, message):
        reply = message.get("reply_to_message")
        if not reply:
            return False

        target_id = self._threads().get(
            str(reply.get("message_id"))
        )

        if not target_id:
            return False

        user_id = int(target_id)

        try:
            if message.get("text"):
                await self._html(
                    user_id,
                    "💬 <b>Admin javobi:</b>\n\n"
                    + escape(message["text"]),
                )
            else:
                await self.call_api(
                    "copyMessage",
                    chat_id=user_id,
                    from_chat_id=message["chat"]["id"],
                    message_id=message["message_id"],
                )

            await self.send_message(
                message["chat"]["id"],
                "✅ Javob foydalanuvchiga yuborildi.",
                reply_markup=self._admin_menu(),
            )
            return True

        except Exception:
            logger.exception("Admin javobini yuborishda xatolik")
            await self.send_message(
                message["chat"]["id"],
                "❌ Javob yuborilmadi. Foydalanuvchi botni bloklagan bo‘lishi mumkin.",
            )
            return True

    async def _close_ticket(self, admin_id, user_id):
        if not self._is_owner(admin_id):
            return

        tickets = self._tickets()
        ticket = tickets.setdefault(str(user_id), {"count": 0})
        ticket["status"] = "closed"
        await self._save()

        await self.send_message(
            user_id,
            "🔒 Murojaatingiz admin tomonidan yopildi.\n"
            "Yangi murojaat yuborish uchun menyudan foydalaning.",
            reply_markup=self._user_menu(),
        )

        await self.send_message(
            admin_id,
            f"✅ {user_id} foydalanuvchisining murojaati yopildi.",
            reply_markup=self._admin_menu(),
        )

    async def _show_stats(self, chat_id):
        if not self._is_owner(chat_id):
            return

        tickets = self._tickets()
        total = len(tickets)
        opened = sum(
            1 for item in tickets.values()
            if isinstance(item, dict) and item.get("status") == "open"
        )
        closed = sum(
            1 for item in tickets.values()
            if isinstance(item, dict) and item.get("status") == "closed"
        )
        messages = sum(
            int(item.get("count", 0))
            for item in tickets.values()
            if isinstance(item, dict)
        )

        await self._html(
            chat_id,
            "📊 <b>ALOQA BOTI STATISTIKASI</b>\n\n"
            f"👥 Murojaat qilganlar: <b>{total}</b>\n"
            f"📨 Jami murojaatlar: <b>{messages}</b>\n"
            f"🟢 Ochiq murojaatlar: <b>{opened}</b>\n"
            f"🔒 Yopilgan murojaatlar: <b>{closed}</b>",
            reply_markup=self._admin_menu(),
        )

    async def _show_user_tickets(self, chat_id):
        ticket = self._tickets().get(str(chat_id))

        if not ticket:
            await self.send_message(
                chat_id,
                "📭 Siz hali murojaat yubormagansiz.",
                reply_markup=self._user_menu(),
            )
            return

        status = (
            "🟢 Ochiq"
            if ticket.get("status") == "open"
            else "🔒 Yopilgan"
        )

        await self.send_message(
            chat_id,
            "📋 <b>Murojaatlaringiz</b>\n\n"
            f"📨 Murojaatlar soni: {ticket.get('count', 0)}\n"
            f"📌 Holati: {status}",
            reply_markup=self._user_menu(),
        )

    async def handle_update(self, update: dict):
        callback = update.get("callback_query")

        if callback:
            data = callback.get("data", "")
            user_id = callback["from"]["id"]

            await self.answer_callback(callback["id"])

            if data.startswith("aloqa:close:"):
                if not self._is_owner(user_id):
                    return

                try:
                    target_id = int(data.split(":")[2])
                    await self._close_ticket(user_id, target_id)
                except (ValueError, IndexError):
                    await self.send_message(user_id, "❌ Noto‘g‘ri murojaat ID.")

            return

        message = update.get("message")
        if not message:
            return

        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()
        owner_id = self._owner_id()

        # Admin xabarga Reply qilsa, javob mijozga boradi.
        if owner_id and chat_id == owner_id:
            if await self._admin_reply(message):
                return

        # Boshlash
        if text == "/start" or text.startswith("/start "):
            if self._is_owner(chat_id):
                await self.send_message(
                    chat_id,
                    "🛠 <b>ALOQA BOTI — ADMIN PANEL</b>\n\n"
                    "Murojaatlarni boshqaring va mijozlarga javob bering.",
                    reply_markup=self._admin_menu(),
                )
            else:
                await self.send_message(
                    chat_id,
                    "👋 <b>Assalomu alaykum!</b>\n\n"
                    "📞 Aloqa markaziga xush kelibsiz.\n"
                    "Quyidagi tugmalardan foydalaning.",
                    reply_markup=self._user_menu(),
                )
            return

        # Admin menyusi
        if self._is_owner(chat_id):
            if text == "📊 Statistika":
                await self._show_stats(chat_id)
                return

            if text == "📨 Murojaatlar":
                await self._html(
                    chat_id,
                    "📨 <b>Murojaatlarni ko‘rish</b>\n\n"
                    "Foydalanuvchi yuborgan murojaat xabariga Reply qilib javob bering.",
                    reply_markup=self._admin_menu(),
                )
                return

            if text == "🏠 Bosh menyu":
                await self.send_message(
                    chat_id,
                    "🏠 Admin bosh menyusi",
                    reply_markup=self._admin_menu(),
                )
                return

        # Foydalanuvchi menyusi
        if text == "✉️ Murojaat yuborish":
            await self._start_contact(chat_id)
            return

        if text == "📋 Murojaatlarim":
            await self._show_user_tickets(chat_id)
            return

        if text == "ℹ️ Yordam":
            await self.send_message(
                chat_id,
                "ℹ️ <b>Yordam</b>\n\n"
                "1. «Murojaat yuborish» tugmasini bosing.\n"
                "2. Xabaringizni yuboring.\n"
                "3. Admin javobini shu bot orqali oling.",
                reply_markup=self._user_menu(),
            )
            return

        if text == "❌ Bekor qilish":
            self.settings.setdefault("writing", {}).pop(str(chat_id), None)
            await self._save()
            await self.send_message(
                chat_id,
                "❌ Murojaat yuborish bekor qilindi.",
                reply_markup=self._user_menu(),
            )
            return

        # Murojaat yozish rejimi
        writing = self.settings.setdefault("writing", {})
        if writing.get(str(chat_id)):
            if not self._owner_id():
                await self.send_message(chat_id, "⚠️ Admin ID sozlanmagan.")
                return

            writing.pop(str(chat_id), None)
            await self._save()
            await self._send_admin_contact(message)
            return

        # Oddiy foydalanuvchiga menyuni ko‘rsatish
        if not self._is_owner(chat_id):
            await self.send_message(
                chat_id,
                "Murojaat yuborish uchun menyudagi tugmani bosing.",
                reply_markup=self._user_menu(),
            )
