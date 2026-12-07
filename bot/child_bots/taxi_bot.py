
import logging
import re
import time
from html import escape

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class TaxiBot(ChildBot):
    IDLE = "idle"

    def _owner_id(self):
        try:
            return int(self.settings.get("owner_telegram_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _is_admin(self, user_id):
        if int(user_id) == self._owner_id() and self._owner_id():
            return True

        admins = self.settings.get("admins", [])
        return str(user_id) in [str(x) for x in admins]

    def _sessions(self):
        return self.settings.setdefault("sessions", {})

    def _orders(self):
        return self.settings.setdefault("orders", {})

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
                [{"text": "🚕 Buyurtma berish"}],
                [{"text": "📋 Buyurtmalarim"}, {"text": "💰 Tariflar"}],
                [{"text": "ℹ️ Yordam"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _admin_menu(self):
        return {
            "keyboard": [
                [{"text": "📊 Statistika"}, {"text": "📦 Buyurtmalar"}],
                [{"text": "⚙️ Tariflar"}, {"text": "🏠 Bosh menyu"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _cancel_menu(self):
        return {
            "keyboard": [[{"text": "❌ Bekor qilish"}]],
            "resize_keyboard": True,
        }

    async def _start_order(self, chat_id):
        self._sessions()[str(chat_id)] = {
            "state": "from",
            "created_at": int(time.time()),
        }
        await self._save()

        await self._html(
            chat_id,
            "🚕 <b>YANGI TAXI BUYURTMASI</b>\n\n"
            "📍 Qayerdan olib ketishimiz kerak?\n\n"
            "Manzilni yozing yoki lokatsiya yuboring.",
            reply_markup={
                "keyboard": [
                    [{"text": "📍 Lokatsiyani yuborish", "request_location": True}],
                    [{"text": "❌ Bekor qilish"}],
                ],
                "resize_keyboard": True,
            },
        )

    async def _ask_destination(self, chat_id, location):
        session = self._sessions().get(str(chat_id))
        if not session:
            return

        session["from"] = location
        session["state"] = "to"
        await self._save()

        await self._html(
            chat_id,
            "📍 <b>Manzil qabul qilindi!</b>\n\n"
            "Endi qayerga borishingizni yozing.",
            reply_markup=self._cancel_menu(),
        )

    async def _ask_phone(self, chat_id, destination):
        session = self._sessions().get(str(chat_id))
        if not session:
            return

        session["to"] = destination
        session["state"] = "phone"
        await self._save()

        await self._html(
            chat_id,
            "📱 <b>Telefon raqamingizni yuboring.</b>\n\n"
            "Kontaktni yuborish tugmasini bosing yoki raqamingizni yozing.",
            reply_markup={
                "keyboard": [
                    [{"text": "📱 Telefon raqamimni yuborish", "request_contact": True}],
                    [{"text": "❌ Bekor qilish"}],
                ],
                "resize_keyboard": True,
            },
        )

    async def _confirm_order(self, chat_id, phone):
        session = self._sessions().get(str(chat_id))
        if not session:
            return

        phone = phone.strip()

        if not re.fullmatch(r"\+?[0-9()\-\s]{7,20}", phone):
            await self.send_message(
                chat_id,
                "⚠️ Telefon raqami noto‘g‘ri. Qayta yuboring.",
            )
            return

        order_id = str(int(time.time() * 1000))
        user_data = session.get("user", {})

        order = {
            "id": order_id,
            "user_id": chat_id,
            "name": user_data.get("first_name", "Mijoz"),
            "username": user_data.get("username"),
            "from": session.get("from", ""),
            "to": session.get("to", ""),
            "phone": phone,
            "status": "new",
            "created_at": int(time.time()),
            "driver_id": None,
        }

        self._orders()[order_id] = order
        self._sessions()[str(chat_id)] = {"state": self.IDLE}
        await self._save()

        await self._html(
            chat_id,
            "✅ <b>BUYURTMANGIZ QABUL QILINDI!</b>\n\n"
            f"🆔 Buyurtma: <code>{order_id}</code>\n"
            f"📍 Qayerdan: {escape(order['from'])}\n"
            f"🏁 Qayerga: {escape(order['to'])}\n"
            f"📱 Telefon: {escape(phone)}\n"
            "⏳ Haydovchi qabul qilishi kutilmoqda.",
            reply_markup=self._user_menu(),
        )

        await self._notify_drivers(order)

    async def _notify_drivers(self, order):
        group_id = self.settings.get("driver_group_id")

        if not group_id:
            owner = self._owner_id()
            if owner:
                group_id = owner

        if not group_id:
            logger.warning("Taxi driver_group_id sozlanmagan")
            return

        keyboard = {
            "inline_keyboard": [
                [{
                    "text": "✅ Buyurtmani qabul qilish",
                    "callback_data": f"taxi:accept:{order['id']}",
                }],
                [{
                    "text": "❌ Rad etish",
                    "callback_data": f"taxi:reject:{order['id']}",
                }],
            ]
        }

        try:
            await self._html(
                int(group_id),
                "🚕 <b>YANGI TAXI BUYURTMASI!</b>\n\n"
                f"🆔 ID: <code>{order['id']}</code>\n"
                f"👤 Mijoz: {escape(str(order['name']))}\n"
                f"📍 Qayerdan: {escape(order['from'])}\n"
                f"🏁 Qayerga: {escape(order['to'])}\n"
                f"📱 Telefon: {escape(order['phone'])}",
                reply_markup=keyboard,
            )
        except Exception:
            logger.exception("Haydovchilar guruhiga xabar yuborilmadi")

    async def _my_orders(self, chat_id):
        orders = [
            order for order in self._orders().values()
            if str(order.get("user_id")) == str(chat_id)
        ]

        orders.sort(key=lambda x: x.get("created_at", 0), reverse=True)

        if not orders:
            await self._html(
                chat_id,
                "📭 Sizda hali buyurtmalar mavjud emas.",
                reply_markup=self._user_menu(),
            )
            return

        for order in orders[:10]:
            status = {
                "new": "🟡 Haydovchi kutilmoqda",
                "accepted": "🟢 Haydovchi qabul qildi",
                "completed": "✅ Yakunlandi",
                "cancelled": "❌ Bekor qilindi",
                "rejected": "🔴 Rad etildi",
            }.get(order.get("status"), "Noma’lum")

            buttons = []

            if order.get("status") == "new":
                buttons.append([{
                    "text": "❌ Buyurtmani bekor qilish",
                    "callback_data": f"taxi:cancel:{order['id']}",
                }])

            await self._html(
                chat_id,
                "🚕 <b>BUYURTMA</b>\n\n"
                f"🆔 <code>{order['id']}</code>\n"
                f"📍 {escape(order.get('from', ''))}\n"
                f"🏁 {escape(order.get('to', ''))}\n"
                f"📱 {escape(order.get('phone', ''))}\n\n"
                f"Holati: {status}",
                reply_markup={"inline_keyboard": buttons} if buttons else {
                    "inline_keyboard": []
                },
            )

    async def _accept_order(self, driver_id, order_id):
        order = self._orders().get(order_id)

        if not order or order.get("status") != "new":
            await self.send_message(driver_id, "⚠️ Bu buyurtma endi mavjud emas.")
            return

        order["status"] = "accepted"
        order["driver_id"] = driver_id
        await self._save()

        await self._html(
            order["user_id"],
            "🚘 <b>HAYDOVCHI BUYURTMANGIZNI QABUL QILDI!</b>\n\n"
            f"🆔 Buyurtma: <code>{order_id}</code>\n"
            f"👤 Haydovchi ID: <code>{driver_id}</code>\n"
            "Haydovchi siz bilan bog‘lanadi.",
        )

        await self._html(
            driver_id,
            "✅ Siz buyurtmani qabul qildingiz!\n\n"
            f"📍 {escape(order['from'])}\n"
            f"🏁 {escape(order['to'])}\n"
            f"📱 {escape(order['phone'])}",
            reply_markup={
                "inline_keyboard": [[{
                    "text": "🏁 Safarni yakunlash",
                    "callback_data": f"taxi:complete:{order_id}",
                }]]
            },
        )

    async def _cancel_order(self, user_id, order_id):
        order = self._orders().get(order_id)

        if not order or str(order.get("user_id")) != str(user_id):
            await self.send_message(user_id, "❌ Buyurtma topilmadi.")
            return

        if order.get("status") != "new":
            await self.send_message(
                user_id,
                "⚠️ Haydovchi qabul qilgan buyurtmani bu tugma bilan bekor qilib bo‘lmaydi.",
            )
            return

        order["status"] = "cancelled"
        await self._save()

        await self.send_message(
            user_id,
            "❌ Buyurtma bekor qilindi.",
            reply_markup=self._user_menu(),
        )

    async def _complete_order(self, driver_id, order_id):
        order = self._orders().get(order_id)

        if (
            not order
            or str(order.get("driver_id")) != str(driver_id)
            or order.get("status") != "accepted"
        ):
            await self.send_message(driver_id, "⚠️ Buyurtmani yakunlab bo‘lmadi.")
            return

        order["status"] = "completed"
        await self._save()

        await self.send_message(
            order["user_id"],
            "✅ Safaringiz yakunlandi. Xizmatimizdan foydalanganingiz uchun rahmat!",
            reply_markup=self._user_menu(),
        )

        await self.send_message(driver_id, "🏁 Safar yakunlandi.")

    async def _admin_orders(self, chat_id):
        if not self._is_admin(chat_id):
            return

        orders = list(self._orders().values())
        orders.sort(key=lambda x: x.get("created_at", 0), reverse=True)

        if not orders:
            await self.send_message(chat_id, "📭 Buyurtmalar yo‘q.")
            return

        for order in orders[:15]:
            await self._html(
                chat_id,
                "📦 <b>BUYURTMA</b>\n\n"
                f"🆔 <code>{order['id']}</code>\n"
                f"👤 {escape(str(order['name']))}\n"
                f"📍 {escape(order['from'])}\n"
                f"🏁 {escape(order['to'])}\n"
                f"📱 {escape(order['phone'])}\n"
                f"Holati: <b>{escape(order['status'])}</b>",
            )

    async def _stats(self, chat_id):
        orders = list(self._orders().values())

        counts = {
            status: sum(1 for x in orders if x.get("status") == status)
            for status in ("new", "accepted", "completed", "cancelled", "rejected")
        }

        await self._html(
            chat_id,
            "📊 <b>TAXI BOT STATISTIKASI</b>\n\n"
            f"📦 Jami buyurtmalar: {len(orders)}\n"
            f"🟡 Yangi: {counts['new']}\n"
            f"🟢 Qabul qilingan: {counts['accepted']}\n"
            f"✅ Yakunlangan: {counts['completed']}\n"
            f"❌ Bekor qilingan: {counts['cancelled']}\n"
            f"🔴 Rad etilgan: {counts['rejected']}",
            reply_markup=self._admin_menu(),
        )

    async def handle_update(self, update: dict):
        callback = update.get("callback_query")

        if callback:
            user_id = callback["from"]["id"]
            data = callback.get("data", "")

            await self.answer_callback(callback["id"])

            try:
                parts = data.split(":")
                action = parts[1]
                order_id = parts[2]

                if action == "accept":
                    await self._accept_order(user_id, order_id)

                elif action == "cancel":
                    await self._cancel_order(user_id, order_id)

                elif action == "complete":
                    await self._complete_order(user_id, order_id)

                elif action == "reject":
                    order = self._orders().get(order_id)
                    if order and order.get("status") == "new":
                        order["status"] = "rejected"
                        await self._save()
                        await self.send_message(
                            order["user_id"],
                            "😔 Afsuski, buyurtmangiz rad etildi. Yangi buyurtma berishingiz mumkin.",
                            reply_markup=self._user_menu(),
                        )

            except (IndexError, ValueError):
                logger.warning("Noto‘g‘ri taxi callback: %s", data)

            return

        message = update.get("message")
        if not message:
            return

        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()
        admin = self._is_admin(chat_id)
        session = self._sessions().get(str(chat_id), {})

        if text == "/start" or text.startswith("/start "):
            await self._html(
                chat_id,
                "🚕 <b>TAXI XIZMATIGA XUSH KELIBSIZ!</b>\n\n"
                "Tez va qulay taxi buyurtma qiling.\n"
                "Quyidagi menyudan foydalaning.",
                reply_markup=self._admin_menu() if admin else self._user_menu(),
            )
            return

        if text in ("/cancel", "❌ Bekor qilish"):
            self._sessions()[str(chat_id)] = {"state": self.IDLE}
            await self._save()
            await self.send_message(
                chat_id,
                "❌ Jarayon bekor qilindi.",
                reply_markup=self._admin_menu() if admin else self._user_menu(),
            )
            return

        # Admin menyusi
        if admin:
            if text == "📊 Statistika":
                await self._stats(chat_id)
                return

            if text == "📦 Buyurtmalar":
                await self._admin_orders(chat_id)
                return

            if text == "⚙️ Tariflar":
                price = self.settings.get("base_price", "Kelishiladi")
                await self._html(
                    chat_id,
                    f"💰 Hozirgi tarif: <b>{escape(str(price))}</b>\n\n"
                    "Tarifni sozlash uchun sozlamalardagi base_price qiymatini o‘zgartiring.",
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

        # Buyurtma bosqichlari
        if session.get("state") == "from":
            location = message.get("location")

            if location:
                place = (
                    f"Lokatsiya: {location['latitude']}, "
                    f"{location['longitude']}"
                )
            elif text:
                place = text
            else:
                await self.send_message(chat_id, "📍 Manzilni matn yoki lokatsiya bilan yuboring.")
                return

            await self._ask_destination(chat_id, place)
            return

        if session.get("state") == "to":
            if not text:
                await self.send_message(chat_id, "🏁 Boradigan manzilingizni yozing.")
                return

            await self._ask_phone(chat_id, text)
            return

        if session.get("state") == "phone":
            contact = message.get("contact")
            phone = contact.get("phone_number") if contact else text

            if contact and str(contact.get("user_id")) != str(chat_id):
                await self.send_message(
                    chat_id,
                    "⚠️ Iltimos, o‘zingizning telefon raqamingizni yuboring.",
                )
                return

            if not phone:
                await self.send_message(chat_id, "📱 Telefon raqamingizni yuboring.")
                return

            session["user"] = message.get("from", {})
            await self._confirm_order(chat_id, phone)
            return

        # Asosiy menyu
        if text == "🚕 Buyurtma berish":
            session = self._sessions().setdefault(str(chat_id), {})
            session["user"] = message.get("from", {})
            await self._start_order(chat_id)
            self._sessions()[str(chat_id)]["user"] = message.get("from", {})
            await self._save()
            return

        if text == "📋 Buyurtmalarim":
            await self._my_orders(chat_id)
            return

        if text == "💰 Tariflar":
            price = self.settings.get("base_price", "Kelishiladi")
            await self._html(
                chat_id,
                f"💰 <b>TAXI TARIFLARI</b>\n\n"
                f"🚕 Boshlang‘ich narx: {escape(str(price))}\n"
                "Yakuniy narx masofa va yo‘nalishga qarab belgilanadi.",
                reply_markup=self._user_menu(),
            )
            return

        if text == "ℹ️ Yordam":
            await self._html(
                chat_id,
                "ℹ️ <b>YORDAM</b>\n\n"
                "1. «Buyurtma berish» tugmasini bosing.\n"
                "2. Olib ketish manzilini yuboring.\n"
                "3. Boradigan manzilni kiriting.\n"
                "4. Telefon raqamingizni yuboring.\n"
                "5. Haydovchi buyurtmangizni qabul qiladi.",
                reply_markup=self._user_menu(),
            )
            return

        await self.send_message(
            chat_id,
            "Quyidagi menyu tugmalaridan foydalaning.",
            reply_markup=self._admin_menu() if admin else self._user_menu(),
        )
