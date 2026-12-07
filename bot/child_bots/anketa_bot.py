
from html import escape

from database.db import get_session
from .base import ChildBot


class AnketaBot(ChildBot):
    """Anketa bot: savollar, javoblarni saqlash va admin natijalari."""

    def _questions(self) -> list:
        raw = self.settings.get("questions", [])

        if not isinstance(raw, list):
            return []

        return [
            str(question).strip()
            for question in raw
            if isinstance(question, (str, int, float)) and str(question).strip()
        ]

    def _is_owner(self, user_id: int) -> bool:
        owner_id = self.settings.get("owner_telegram_id")

        if owner_id is None:
            return False

        return str(owner_id) == str(user_id)

    def _main_menu(self, is_owner: bool) -> dict:
        rows = [
            [{"text": "📝 Anketani boshlash", "callback_data": "anketa:begin"}],
            [{"text": "ℹ️ Yordam", "callback_data": "anketa:help"}],
        ]

        if is_owner:
            rows.insert(
                1,
                [{"text": "📊 Natijalar", "callback_data": "anketa:results"}],
            )

        return {"inline_keyboard": rows}

    async def _send_html(self, chat_id: int, text: str, **kwargs):
        return await self.call_api(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            **kwargs,
        )

    async def _persist(self) -> None:
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def _begin(self, chat_id: int) -> None:
        questions = self._questions()

        if not questions:
            await self.send_message(
                chat_id,
                "⚠️ Anketa hali sozlanmagan. Admin savollarni qo‘shishi kerak.",
            )
            return

        responses = self.settings.setdefault("responses", {})

        responses[str(chat_id)] = {
            "index": 0,
            "answers": [],
            "completed": False,
        }

        await self._persist()

        await self.send_message(
            chat_id,
            f"📝 Anketa boshlandi!\n\n"
            f"1/{len(questions)}. {questions[0]}\n\n"
            "Bekor qilish uchun /cancel buyrug‘ini yuboring.",
        )

    async def _show_results(self, chat_id: int) -> None:
        if not self._is_owner(chat_id):
            return

        questions = self._questions()
        responses = self.settings.get("responses", {})

        if not isinstance(responses, dict):
            responses = {}

        completed = [
            (user_id, data)
            for user_id, data in responses.items()
            if isinstance(data, dict) and data.get("completed") is True
        ]

        if not completed:
            await self.send_message(chat_id, "📊 Hozircha to‘ldirilgan anketalar yo‘q.")
            return

        await self.send_message(
            chat_id,
            f"📊 Jami to‘ldirilgan anketalar: {len(completed)} ta",
        )

        # Eng oxirgi 10 ta anketani ko‘rsatamiz.
        for user_id, data in completed[-10:]:
            answers = data.get("answers", [])

            lines = [
                f"📩 <b>Yangi anketa</b>",
                f"👤 Foydalanuvchi ID: <code>{escape(str(user_id))}</code>",
                "",
            ]

            for index, question in enumerate(questions):
                answer = answers[index] if index < len(answers) else "Javob yo‘q"

                lines.append(
                    f"<b>{index + 1}. {escape(question)}</b>\n"
                    f"➡️ {escape(str(answer))}"
                )

            await self._send_html(chat_id, "\n\n".join(lines))

    async def handle_update(self, update: dict) -> None:
        message = update.get("message")
        callback = update.get("callback_query")

        # Tugmalar
        if callback:
            user_id = callback["from"]["id"]
            data = callback.get("data", "")

            await self.answer_callback(callback["id"])

            if data == "anketa:begin":
                await self._begin(user_id)

            elif data == "anketa:help":
                await self.send_message(
                    user_id,
                    "ℹ️ Anketani boshlash tugmasini bosing.\n"
                    "Savollarga navbat bilan javob bering.\n"
                    "Anketani bekor qilish uchun /cancel buyrug‘ini yuboring.",
                )

            elif data == "anketa:results":
                await self._show_results(user_id)

            return

        if not message:
            return

        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()

        # Boshlash
        if text == "/start" or text.startswith("/start "):
            await self.call_api(
                "sendMessage",
                chat_id=chat_id,
                text="📝 <b>Anketaga xush kelibsiz!</b>\n\n"
                     "Anketani boshlash uchun tugmani bosing.",
                parse_mode="HTML",
                reply_markup=self._main_menu(self._is_owner(chat_id)),
            )
            return

        # Anketani bekor qilish
        if text == "/cancel":
            responses = self.settings.setdefault("responses", {})
            responses.pop(str(chat_id), None)

            await self._persist()
            await self.send_message(chat_id, "❌ Anketa bekor qilindi.")
            return

        questions = self._questions()

        if not text or text.startswith("/"):
            return

        responses = self.settings.setdefault("responses", {})
        key = str(chat_id)
        session_data = responses.get(key)

        if not isinstance(session_data, dict):
            return

        if session_data.get("completed") is True:
            await self.send_message(
                chat_id,
                "✅ Siz anketani allaqachon to‘ldirgansiz. "
                "Qayta boshlash uchun menyudan foydalaning.",
            )
            return

        answers = session_data.setdefault("answers", [])

        try:
            index = int(session_data.get("index", 0))
        except (TypeError, ValueError):
            index = 0

        if index < 0 or index >= len(questions):
            responses.pop(key, None)
            await self._persist()
            await self.send_message(
                chat_id,
                "⚠️ Anketa sessiyasida xatolik yuz berdi. "
                "Iltimos, qaytadan boshlang.",
            )
            return

        # Foydalanuvchi javobini saqlash
        answers.append(text)
        index += 1
        session_data["index"] = index

        # Keyingi savol
        if index < len(questions):
            await self._persist()

            await self.send_message(
                chat_id,
                f"{index + 1}/{len(questions)}. {questions[index]}",
            )
            return

        # Anketa yakunlandi
        session_data["completed"] = True
        await self._persist()

        await self.send_message(
            chat_id,
            "✅ Anketa muvaffaqiyatli yakunlandi!\n"
            "Javoblaringiz uchun rahmat.",
        )

        # Adminni xabardor qilish
        owner_id = self.settings.get("owner_telegram_id")

        if owner_id:
            questions_and_answers = []

            for i, question in enumerate(questions):
                answer = answers[i] if i < len(answers) else "Javob yo‘q"

                questions_and_answers.append(
                    f"<b>{i + 1}. {escape(question)}</b>\n"
                    f"➡️ {escape(str(answer))}"
                )

            notification = (
                "📩 <b>Yangi anketa javobi!</b>\n"
                f"👤 Foydalanuvchi: <code>{escape(str(chat_id))}</code>\n\n"
                + "\n\n".join(questions_and_answers)
            )

            try:
                await self._send_html(int(owner_id), notification)
            except Exception:
                pass
