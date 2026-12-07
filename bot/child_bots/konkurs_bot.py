
import logging
import time
from html import escape
from urllib.parse import quote

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class KonkursBot(ChildBot):
    """Tugmali referal konkurs boshqaruv boti."""

    def _participants(self):
        data = self.settings.get("participants", {})
        if not isinstance(data, dict):
            data = {}
            self.settings["participants"] = data
        return data

    def _owner(self):
        try:
            return str(int(self.settings.get("owner_telegram_id") or 0))
        except (TypeError, ValueError):
            return "0"

    def _is_owner(self, uid):
        return self._owner() != "0" and str(uid) == self._owner()

    def _is_admin(self, uid):
        admins = self.settings.get("admins", [])
        return self._is_owner(uid) or str(uid) in {str(x) for x in admins}

    async def _save(self):
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def _send(self, chat_id, text, markup=None):
        params = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if markup is not None:
            params["reply_markup"] = markup
        return await self.call_api("sendMessage", **params)

    async def _answer(self, callback, text=""):
        try:
            await self.answer_callback(callback["id"], text)
        except Exception:
            logger.exception("Konkurs callback javob xatosi")

    def _user_keyboard(self):
        return {
            "keyboard": [
                [{"text": "🔗 Mening taklif havolam"}],
                [{"text": "👥 Takliflarim"}, {"text": "🏆 Reyting"}],
                [{"text": "🎁 Sovrinlar"}, {"text": "👤 Mening profilim"}],
                [{"text": "ℹ️ Yordam"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _admin_keyboard(self):
        return {
            "keyboard": [
                [{"text": "📊 Konkurs statistikasi"}],
                [{"text": "🏆 Reyting"}, {"text": "🎁 Sovrinlarni o'zgartirish"}],
                [{"text": "👥 Ishtirokchilar"}],
                [{"text": "👤 Oddiy menyu"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _bot_username(self):
        username = getattr(self.bot_row, "bot_username", None)
        if username:
            return str(username).lstrip("@")

        return str(self.settings.get("bot_username", "")).lstrip("@")

    def _referral_link(self, uid):
        username = self._bot_username()
        if not username:
            return None
        return f"https://t.me/{username}?start={uid}"

    def _get_participant(self, uid):
        participants = self._participants()
        key = str(uid)

        if key not in participants:
            participants[key] = {
                "invited": 0,
                "joined_at": int(time.time()),
                "came_from": None,
            }

        data = participants[key]
        if not isinstance(data, dict):
            data = {
                "invited": 0,
                "joined_at": int(time.time()),
                "came_from": None,
            }
            participants[key] = data

        data.setdefault("invited", 0)
        data.setdefault("joined_at", int(time.time()))
        data.setdefault("came_from", None)
        return data

    def _prize_text(self):
        return str(
            self.settings.get(
                "prize_text",
                "🎁 Sovrinlar tez orada e'lon qilinadi.",
            )
        )

    async def _welcome(self, chat_id, uid):
        participant = self._get_participant(uid)
        link = self._referral_link(uid)

        text = (
            "🏆 <b>KONKURS PLATFORMASIGA XUSH KELIBSIZ!</b>\n\n"
            "Do'stlaringizni taklif qiling va sovrinlarni yutib oling!\n\n"
            f"👥 Siz taklif qilganlar: <b>{participant['invited']} ta</b>\n\n"
            f"🎁 <b>Sovrinlar:</b>\n{escape(self._prize_text())}\n\n"
        )

        if link:
            text += f"🔗 Sizning havolangiz:\n<code>{escape(link)}</code>"
        else:
            text += "⚠️ Taklif havolasi hozircha sozlanmagan."

        markup = self._admin_keyboard() if self._is_admin(uid) else self._user_keyboard()
        await self._send(chat_id, text, markup)

    async def _show_link(self, chat_id, uid):
        link = self._referral_link(uid)
        if not link:
            await self._send(
                chat_id,
                "⚠️ Bot username sozlanmagan. Bot egasi sozlamalarni tekshirishi kerak.",
            )
            return

        share_url = (
            "https://t.me/share/url?url="
            + quote(link, safe="")
            + "&text="
            + quote("Mening konkurs havolam orqali qo'shiling!", safe="")
        )

        await self._send(
            chat_id,
            "🔗 <b>SIZNING TAKLIF HAVOLANGIZ</b>\n\n"
            f"<code>{escape(link)}</code>\n\n"
            "Havolani do'stlaringizga yuboring. Ular botga birinchi marta shu havola orqali kirsa, takliflaringiz soni oshadi.",
            {
                "inline_keyboard": [
                    [{"text": "📤 Do'stlarga ulashish", "url": share_url}],
                    [{"text": "🔗 Bot havolasini ochish", "url": link}],
                ]
            },
        )

    async def _show_profile(self, chat_id, uid):
        participant = self._get_participant(uid)
        invited = int(participant.get("invited", 0))
        position = self._position(uid)

        await self._send(
            chat_id,
            "👤 <b>MENING PROFILIM</b>\n\n"
            f"🆔 ID: <code>{uid}</code>\n"
            f"👥 Takliflarim: <b>{invited} ta</b>\n"
            f"🏆 Reytingdagi o'rnim: <b>{position}</b>\n"
            f"📅 Qo'shilgan sana: "
            f"{time.strftime('%d.%m.%Y', time.localtime(int(participant.get('joined_at', time.time()))))}",
            self._user_keyboard(),
        )

    def _sorted_participants(self):
        participants = self._participants()
        return sorted(
            participants.items(),
            key=lambda item: int(item[1].get("invited", 0))
            if isinstance(item[1], dict) else 0,
            reverse=True,
        )

    def _position(self, uid):
        for index, (user_id, _) in enumerate(self._sorted_participants(), 1):
            if str(user_id) == str(uid):
                return index
        return "—"

    async def _leaderboard(self, chat_id, uid=None):
        top = self._sorted_participants()[:10]

        if not top:
            await self._send(chat_id, "🏆 Hozircha reyting bo'sh.")
            return

        medals = ["🥇", "🥈", "🥉"]
        lines = []

        for index, (user_id, data) in enumerate(top):
            prefix = medals[index] if index < 3 else f"{index + 1}."
            invited = int(data.get("invited", 0)) if isinstance(data, dict) else 0
            marker = " ◀️ Siz" if uid and str(user_id) == str(uid) else ""
            lines.append(
                f"{prefix} <code>{escape(str(user_id))}</code> — "
                f"<b>{invited} ta</b>{marker}"
            )

        text = "🏆 <b>TOP-10 ISHTIROKCHILAR</b>\n\n"
        text += "\n".join(lines)

        if uid:
            text += f"\n\n📍 Sizning o'rningiz: <b>{self._position(uid)}</b>"

        await self._send(chat_id, text)

    async def _show_prizes(self, chat_id):
        await self._send(
            chat_id,
            "🎁 <b>KONKURS SOVRINLARI</b>\n\n"
            + escape(self._prize_text()),
            self._user_keyboard(),
        )

    async def _admin_stats(self, chat_id):
        participants = self._participants()
        total = len(participants)
        invited = sum(
            int(data.get("invited", 0))
            for data in participants.values()
            if isinstance(data, dict)
        )
        today = time.strftime("%Y-%m-%d", time.localtime())
        joined_today = 0

        for data in participants.values():
            if not isinstance(data, dict):
                continue
            joined_at = int(data.get("joined_at", 0))
            if time.strftime("%Y-%m-%d", time.localtime(joined_at)) == today:
                joined_today += 1

        await self._send(
            chat_id,
            "📊 <b>KONKURS STATISTIKASI</b>\n\n"
            f"👥 Jami ishtirokchilar: <b>{total}</b>\n"
            f"📨 Jami takliflar: <b>{invited}</b>\n"
            f"🆕 Bugun qo'shilganlar: <b>{joined_today}</b>\n"
            f"📈 O'rtacha taklif: <b>{invited / total:.1f}</b>"
            if total else
            "📊 <b>KONKURS STATISTIKASI</b>\n\nHozircha ishtirokchilar yo'q.",
            self._admin_keyboard(),
        )

    async def _admin_participants(self, chat_id):
        participants = self._sorted_participants()[:30]
        if not participants:
            await self._send(chat_id, "👥 Ishtirokchilar hali yo'q.")
            return

        lines = ["👥 <b>ISHTIROKCHILAR — TOP 30</b>\n"]
        for index, (uid, data) in enumerate(participants, 1):
            invited = int(data.get("invited", 0)) if isinstance(data, dict) else 0
            lines.append(f"{index}. <code>{escape(str(uid))}</code> — {invited} ta")

        await self._send(chat_id, "\n".join(lines))

    async def _prize_editor(self, chat_id):
        await self._send(
            chat_id,
            "🎁 <b>SOVRINLARNI O'ZGARTIRISH</b>\n\n"
            "Yangi sovrinlar matnini kiriting.\n"
            "Masalan:\n"
            "🥇 1-o'rin — 500 000 so'm\n"
            "🥈 2-o'rin — 300 000 so'm\n"
            "🥉 3-o'rin — 100 000 so'm\n\n"
            "Bekor qilish uchun pastdagi tugmani bosing.",
            {
                "keyboard": [
                    [{"text": "❌ Bekor qilish"}],
                ],
                "resize_keyboard": True,
            },
        )

    async def _handle_callback(self, callback):
        data = callback.get("data", "")
        uid = callback.get("from", {}).get("id")
        chat_id = (callback.get("message") or {}).get("chat", {}).get("id")

        if not uid or not chat_id:
            await self._answer(callback, "Foydalanuvchi aniqlanmadi.")
            return

        if data == "contest:link":
            await self._answer(callback)
            await self._show_link(chat_id, uid)
            return

        if data == "contest:top":
            await self._answer(callback)
            await self._leaderboard(chat_id, uid)
            return

        if data == "contest:prizes":
            await self._answer(callback)
            await self._show_prizes(chat_id)
            return

        if data == "contest:profile":
            await self._answer(callback)
            await self._show_profile(chat_id, uid)
            return

        if data == "contest:admin":
            if not self._is_admin(uid):
                await self._answer(callback, "Ruxsat yo'q.")
                return
            await self._answer(callback)
            await self._send(
                chat_id,
                "⚙️ <b>KONKURS ADMIN PANELI</b>\nKerakli bo'limni tanlang.",
                self._admin_keyboard(),
            )
            return

        await self._answer(callback, "Noma'lum tugma.")

    async def _process_referral(self, uid, payload):
        if not payload or not str(payload).isdigit():
            return None

        referrer_id = str(payload)
        user_id = str(uid)

        if referrer_id == user_id:
            return None

        participants = self._participants()
        if referrer_id not in participants:
            return None

        participant = self._get_participant(uid)
        if participant.get("came_from"):
            return None

        participant["came_from"] = referrer_id
        referrer = self._get_participant(referrer_id)
        referrer["invited"] = int(referrer.get("invited", 0)) + 1

        await self._save()
        return referrer_id

    async def handle_update(self, update: dict) -> None:
        callback = update.get("callback_query")
        if callback:
            await self._handle_callback(callback)
            return

        message = update.get("message")
        if not message:
            return

        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return

        chat_id = chat.get("id")
        uid = (message.get("from") or {}).get("id")
        text = (message.get("text") or "").strip()

        if not chat_id or not uid:
            return

        if self.is_blocked(chat_id):
            return

        participant = self._get_participant(uid)
        state = self.settings.setdefault("contest_admin_states", {})

        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            payload = parts[1] if len(parts) > 1 else None

            referrer_id = await self._process_referral(uid, payload)
            self._get_participant(uid)
            await self._save()

            if referrer_id:
                try:
                    await self._send(
                        int(referrer_id),
                        "🎉 <b>Yangi ishtirokchi!</b>\n"
                        "Do'stingiz taklif havolangiz orqali konkursga qo'shildi.\n"
                        f"👥 Jami takliflaringiz: "
                        f"<b>{self._get_participant(referrer_id)['invited']} ta</b>",
                    )
                except Exception:
                    logger.exception("Taklif qiluvchiga xabar yuborilmadi")

            await self._welcome(chat_id, uid)
            return

        if self._is_admin(uid) and state.get(str(uid)) == "prize":
            if text == "❌ Bekor qilish":
                state.pop(str(uid), None)
                await self._save()
                await self._send(
                    chat_id,
                    "❌ O'zgartirish bekor qilindi.",
                    self._admin_keyboard(),
                )
                return

            if not text:
                await self._send(chat_id, "Iltimos, sovrinlar matnini yuboring.")
                return

            self.settings["prize_text"] = text[:3000]
            state.pop(str(uid), None)
            await self._save()
            await self._send(
                chat_id,
                "✅ Sovrinlar muvaffaqiyatli yangilandi!",
                self._admin_keyboard(),
            )
            return

        if text == "🔗 Mening taklif havolam":
            await self._show_link(chat_id, uid)
            return

        if text == "👥 Takliflarim":
            await self._send(
                chat_id,
                f"👥 <b>SIZNING TAKLIFLARINGIZ</b>\n\n"
                f"Jami: <b>{int(participant.get('invited', 0))} ta</b>",
                self._user_keyboard(),
            )
            return

        if text == "🏆 Reyting":
            await self._leaderboard(chat_id, uid)
            return

        if text == "🎁 Sovrinlar":
            await self._show_prizes(chat_id)
            return

        if text == "👤 Mening profilim":
            await self._show_profile(chat_id, uid)
            return

        if text == "ℹ️ Yordam":
            await self._send(
                chat_id,
                "ℹ️ <b>KONKURS QOIDALARI</b>\n\n"
                "1. Taklif havolangizni do'stlaringizga yuboring.\n"
                "2. Do'stingiz havola orqali botga birinchi marta kirishi kerak.\n"
                "3. Har bir yangi ishtirokchi takliflaringiz sonini oshiradi.\n"
                "4. Reytingda yuqori o'rinlarni egallang.\n\n"
                "⚠️ O'zingizning havolangiz orqali qayta qo'shilish hisoblanmaydi.",
                self._user_keyboard(),
            )
            return

        if self._is_admin(uid):
            if text == "📊 Konkurs statistikasi":
                await self._admin_stats(chat_id)
                return

            if text == "🏆 Reyting":
                await self._leaderboard(chat_id)
                return

            if text == "🎁 Sovrinlarni o'zgartirish":
                state[str(uid)] = "prize"
                await self._save()
                await self._prize_editor(chat_id)
                return

            if text == "👥 Ishtirokchilar":
                await self._admin_participants(chat_id)
                return

            if text == "👤 Oddiy menyu":
                await self._send(
                    chat_id,
                    "👤 Oddiy ishtirokchi menyusi:",
                    self._user_keyboard(),
                )
                return

        await self._send(
            chat_id,
            "Kerakli bo'limni pastdagi tugmalardan tanlang.",
            self._admin_keyboard() if self._is_admin(uid) else self._user_keyboard(),
        )
