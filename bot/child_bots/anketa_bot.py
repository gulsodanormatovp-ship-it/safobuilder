
from html import escape
import logging

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class AnketaBot(ChildBot):

    def _owner_id(self):
        try:
            return int(self.settings.get("owner_telegram_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _is_admin(self, user_id):
        return int(user_id) == self._owner_id() and self._owner_id() != 0

    def _questions(self):
        questions = self.settings.get("questions", [])
        if not isinstance(questions, list):
            return []
        return [str(q).strip() for q in questions if str(q).strip()]

    def _users(self):
        value = self.settings.get("responses", {})
        if not isinstance(value, dict):
            value = {}
            self.settings["responses"] = value
        return value

    def _keyboard(self, admin=False):
        rows = [
            [{"text": "📝 Anketani boshlash"}],
            [{"text": "📋 Mening holatim"}, {"text": "ℹ️ Yordam"}],
        ]

        if admin:
            rows = [
                [{"text": "📊 Natijalar"}, {"text": "❓ Savollar"}],
                [{"text": "➕ Savol qo‘shish"}, {"text": "🗑 Savollarni tozalash"}],
                [{"text": "👥 Ishtirokchilar"}, {"text": "🏠 Bosh menyu"}],
            ]

        return {
            "keyboard": rows,
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _cancel_keyboard(self):
        return {
            "keyboard": [[{"text": "❌ Anketani bekor qilish"}]],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    async def _send(self, chat_id, text, admin=False, keyboard=True):
        return await self.call_api(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            reply_markup=self._keyboard(admin) if keyboard else self._cancel_keyboard(),
        )

    async def _save(self):
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def _start_form(self, user_id):
        questions = self._questions()

        if not questions:
            await self._send(
                user_id,
                "⚠️ Hozircha anketa savollari yo‘q. Admin savollar qo‘shishi kerak.",
                admin=self._is_admin(user_id),
            )
            return

        responses = self._users()
        old = responses.get(str(user_id), {})

        if old.get("completed"):
            await self._send(
                user_id,
                "✅ Siz anketani allaqachon to‘ldirgansiz.",
                admin=self._is_admin(user_id),
            )
            return

        responses[str(user_id)] = {
            "index": 0,
            "answers": [],
            "completed": False,
        }

        await self._save()

        await self._send(
            user_id,
            f"📝 <b>ANKETA BOSHLANDI</b>\n\n"
            f"📍 Savol: 1/{len(questions)}\n\n"
            f"❓ {escape(questions[0])}\n\n"
            "Javobingizni xabar qilib yuboring.",
            keyboard=False,
        )

    async def _add_question(self, admin_id):
        self.settings.setdefault("admin_mode", {})[str(admin_id)] = "add_question"
        await self._save()

        await self._send(
            admin_id,
            "➕ <b>Yangi savol qo‘shish</b>\n\n"
            "Savol matnini yuboring.\n"
            "Bekor qilish uchun «🏠 Bosh menyu» tugmasini bosing.",
            admin=True,
        )

    async def _show_questions(self, chat_id):
        questions = self._questions()

        if not questions:
            await self._send(chat_id, "📭 Hozircha savollar mavjud emas.", admin=True)
            return

        lines = ["❓ <b>ANKETA SAVOLLARI</b>\n"]

        for i, question in enumerate(questions, 1):
            lines.append(f"{i}. {escape(question)}")

        await self._send(chat_id, "\n".join(lines), admin=True)

    async def _clear_questions(self, chat_id):
        self.settings["questions"] = []
        self.settings["responses"] = {}
        await self._save()

        await self._send(
            chat_id,
            "🗑 Barcha savollar va anketa javoblari tozalandi.",
            admin=True,
        )

    async def _show_stats(self, chat_id):
        responses = self._users()

        completed = [
            data for data in responses.values()
            if isinstance(data, dict) and data.get("completed")
        ]

        active = [
            data for data in responses.values()
            if isinstance(data, dict)
            and not data.get("completed")
            and data.get("answers")
        ]

        await self._send(
            chat_id,
            "📊 <b>ANKETA STATISTIKASI</b>\n\n"
            f"👥 Jami qatnashchilar: <b>{len(responses)}</b>\n"
            f"✅ Yakunlangan: <b>{len(completed)}</b>\n"
            f"⏳ Jarayonda: <b>{len(active)}</b>\n"
            f"❓ Savollar: <b>{len(self._questions())}</b>",
            admin=True,
        )

    async def _show_results(self, chat_id):
        if not self._is_admin(chat_id):
            return

        questions = self._questions()
        responses = self._users()

        completed = [
            (uid, data)
            for uid, data in responses.items()
            if isinstance(data, dict) and data.get("completed")
        ]

        if not completed:
            await self._send(chat_id, "📭 Hozircha natijalar yo‘q.", admin=True)
            return

        await self._send(
            chat_id,
            f"📊 <b>Jami {len(completed)} ta yakunlangan anketa.</b>",
            admin=True,
        )

        for uid, data in completed[-10:]:
            answers = data.get("answers", [])
            lines = [
                "📩 <b>ANKETA NATIJASI</b>",
                f"👤 ID: <code>{escape(str(uid))}</code>",
                "",
            ]

            for index, question in enumerate(questions):
                answer = answers[index] if index < len(answers) else "Javob yo‘q"
                lines.append(
                    f"<b>{index + 1}. {escape(question)}</b>\n"
                    f"➡️ {escape(str(answer))}"
                )

            await self._send(chat_id, "\n\n".join(lines), admin=True)

    async def _show_participants(self, chat_id):
        responses = self._users()

        if not responses:
            await self._send(chat_id, "👥 Ishtirokchilar hali yo‘q.", admin=True)
            return

        lines = ["👥 <b>ISHTIROKCHILAR</b>\n"]

        for uid, data in list(responses.items())[-30:]:
            status = "✅ Yakunlagan" if data.get("completed") else "⏳ Jarayonda"
            lines.append(f"🆔 <code>{escape(str(uid))}</code> — {status}")

        await self._send(chat_id, "\n".join(lines), admin=True)

    async def _process_answer(self, message):
        user_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()

        if not text:
            await self._send(
                user_id,
                "⚠️ Iltimos, javobni matn ko‘rinishida yuboring.",
                keyboard=False,
            )
            return

        responses = self._users()
        key = str(user_id)
        session = responses.get(key)

        if not isinstance(session, dict) or session.get("completed"):
            return

        questions = self._questions()
        answers = session.setdefault("answers", [])

        try:
            index = int(session.get("index", 0))
        except (TypeError, ValueError):
            index = 0

        if index < 0 or index >= len(questions):
            responses.pop(key, None)
            await self._save()
            await self._send(user_id, "⚠️ Anketa qayta boshlanishi kerak.")
            return

        answers.append(text)
        index += 1
        session["index"] = index

        if index < len(questions):
            await self._save()
            await self._send(
                user_id,
                f"📍 <b>Savol: {index + 1}/{len(questions)}</b>\n\n"
                f"❓ {escape(questions[index])}",
                keyboard=False,
            )
            return

        session["completed"] = True
        await self._save()

        await self._send(
            user_id,
            "🎉 <b>ANKETA YAKUNLANDI!</b>\n\n"
            "Barcha javoblaringiz muvaffaqiyatli saqlandi. Rahmat!",
            admin=self._is_admin(user_id),
        )

        owner = self._owner_id()

        if owner:
            try:
                await self._send(
                    owner,
                    "📩 <b>YANGI ANKETA TO‘LDIRILDI!</b>\n\n"
                    f"👤 Foydalanuvchi: <code>{user_id}</code>\n"
                    "📊 Natijalarni admin panelidan ko‘rishingiz mumkin.",
                    admin=True,
                )
            except Exception:
                logger.exception("Admin notification failed")

    async def handle_update(self, update: dict):
        callback = update.get("callback_query")

        if callback:
            await self.answer_callback(callback["id"])
            return

        message = update.get("message")
        if not message:
            return

        user_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()
        admin = self._is_admin(user_id)

        if text == "/start" or text.startswith("/start "):
            await self._send(
                user_id,
                "👋 <b>ANKETA PLATFORMASIGA XUSH KELIBSIZ!</b>\n\n"
                "Quyidagi tugmalardan foydalaning.",
                admin=admin,
            )
            return

        if text == "/cancel" or text == "❌ Anketani bekor qilish":
            self._users().pop(str(user_id), None)
            await self._save()
            await self._send(
                user_id,
                "❌ Anketa bekor qilindi.",
                admin=admin,
            )
            return

        if admin:
            modes = self.settings.setdefault("admin_mode", {})
            mode = modes.get(str(user_id))

            if text == "🏠 Bosh menyu":
                modes.pop(str(user_id), None)
                await self._save()
                await self._send(user_id, "🏠 Admin bosh menyusi", admin=True)
                return

            if mode == "add_question":
                if not text:
                    await self._send(user_id, "Savol matnini yuboring.", admin=True)
                    return

                self.settings.setdefault("questions", []).append(text)
                modes.pop(str(user_id), None)
                await self._save()

                await self._send(
                    user_id,
                    "✅ Yangi savol qo‘shildi!\n"
                    f"📚 Jami savollar: {len(self._questions())}",
                    admin=True,
                )
                return

            if text == "📊 Natijalar":
                await self._show_results(user_id)
                return

            if text == "❓ Savollar":
                await self._show_questions(user_id)
                return

            if text == "➕ Savol qo‘shish":
                await self._add_question(user_id)
                return

            if text == "🗑 Savollarni tozalash":
                await self._clear_questions(user_id)
                return

            if text == "👥 Ishtirokchilar":
                await self._show_participants(user_id)
                return

            if text == "🏠 Bosh menyu":
                await self._send(user_id, "🏠 Admin bosh menyusi", admin=True)
                return

        if text == "📝 Anketani boshlash":
            await self._start_form(user_id)
            return

        if text == "📋 Mening holatim":
            session = self._users().get(str(user_id))

            if not session:
                status = "Siz hali anketa boshlamagansiz."
            elif session.get("completed"):
                status = "✅ Anketani to‘liq yakunlagansiz."
            else:
                status = (
                    f"⏳ Anketa jarayonda.\n"
                    f"Javob berilgan savollar: {len(session.get('answers', []))}"
                    f"/{len(self._questions())}"
                )

            await self._send(user_id, status, admin=admin)
            return

        if text == "ℹ️ Yordam":
            await self._send(
                user_id,
                "ℹ️ <b>YORDAM</b>\n\n"
                "1. «Anketani boshlash» tugmasini bosing.\n"
                "2. Savollarga ketma-ket javob bering.\n"
                "3. Yakunda javoblaringiz saqlanadi.\n"
                "4. Bekor qilish uchun maxsus tugmani bosing.",
                admin=admin,
            )
            return

        # Admin panelidan tashqari savolga javob berish.
        if self._users().get(str(user_id), {}).get("completed"):
            await self._send(
                user_id,
                "✅ Anketangiz yakunlangan.",
                admin=admin,
            )
            return

        await self._process_answer(message)
