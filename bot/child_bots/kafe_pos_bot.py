
import logging
import time
import uuid
from html import escape

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class KafePosBot(ChildBot):
    """Tugmalar orqali boshqariladigan Kafe POS."""

    DEFAULT_MENU = [
        {"id": "osh", "name": "Osh", "price": 30000, "category": "Taomlar"},
        {"id": "shashlik", "name": "Shashlik", "price": 18000, "category": "Taomlar"},
        {"id": "lagmon", "name": "Lag'mon", "price": 28000, "category": "Taomlar"},
        {"id": "somsa", "name": "Somsa", "price": 10000, "category": "Taomlar"},
        {"id": "salat", "name": "Achchiq-chuchuk", "price": 12000, "category": "Salatlar"},
        {"id": "choy", "name": "Choy", "price": 5000, "category": "Ichimliklar"},
        {"id": "cola", "name": "Coca-Cola", "price": 10000, "category": "Ichimliklar"},
    ]

    # --------------------------------------------------
    # ASOSIY YORDAMCHI FUNKSIYALAR
    # --------------------------------------------------

    def _owner(self):
        try:
            return int(self.settings.get("owner_telegram_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _is_owner(self, uid):
        return self._owner() != 0 and str(uid) == str(self._owner())

    def _is_admin(self, uid):
        admins = self.settings.get("admins", [])
        return self._is_owner(uid) or str(uid) in {
            str(x) for x in admins
        }

    def _staff(self):
        return self.settings.setdefault("staff_ids", [])

    def _is_staff(self, uid):
        return self._is_admin(uid) or str(uid) in {
            str(x) for x in self._staff()
        }

    def _menu(self):
        menu = self.settings.get("pos_menu")
        if not isinstance(menu, list):
            menu = [dict(x) for x in self.DEFAULT_MENU]
            self.settings["pos_menu"] = menu
        return menu

    def _orders(self):
        orders = self.settings.setdefault("pos_orders", {})
        if not isinstance(orders, dict):
            orders = {}
            self.settings["pos_orders"] = orders
        return orders

    def _sessions(self):
        sessions = self.settings.setdefault("pos_sessions", {})
        if not isinstance(sessions, dict):
            sessions = {}
            self.settings["pos_sessions"] = sessions
        return sessions

    def _state(self, uid):
        return self._sessions().setdefault(str(uid), {})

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

    async def _edit(self, chat_id, message_id, text, markup=None):
        params = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if markup is not None:
            params["reply_markup"] = markup
        return await self.call_api("editMessageText", **params)

    async def _answer(self, callback, text=""):
        try:
            await self.answer_callback(callback["id"], text)
        except Exception:
            logger.exception("POS callback xatosi")

    def _money(self, amount):
        return f"{int(amount):,}".replace(",", " ") + " so'm"

    # --------------------------------------------------
    # KLAVIATURALAR
    # --------------------------------------------------

    def _staff_keyboard(self):
        return {
            "keyboard": [
                [{"text": "🧾 Yangi buyurtma"}],
                [
                    {"text": "📋 Buyurtmalarim"},
                    {"text": "🍽 Menyu"},
                ],
                [{"text": "ℹ️ Yordam"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _admin_keyboard(self):
        return {
            "keyboard": [
                [
                    {"text": "🧾 Yangi buyurtma"},
                    {"text": "📋 Barcha buyurtmalar"},
                ],
                [
                    {"text": "📊 Statistika"},
                    {"text": "🍽 Menyu boshqaruvi"},
                ],
                [
                    {"text": "👥 Xodimlar"},
                    {"text": "⚙️ Sozlamalar"},
                ],
                [{"text": "🏠 Bosh menyu"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _back_keyboard(self):
        return {
            "keyboard": [
                [{"text": "❌ Bekor qilish"}],
            ],
            "resize_keyboard": True,
        }

    def _table_keyboard(self):
        rows = []
        row = []

        for number in range(1, 13):
            row.append({
                "text": f"🪑 {number}-stol",
                "callback_data": f"pos:table:{number}",
            })
            if len(row) == 3:
                rows.append(row)
                row = []

        if row:
            rows.append(row)

        rows.append([{
            "text": "❌ Bekor qilish",
            "callback_data": "pos:cancel",
        }])

        return {"inline_keyboard": rows}

    def _categories_keyboard(self):
        categories = sorted({
            str(x.get("category", "Boshqa"))
            for x in self._menu()
        })

        rows = []
        for index, category in enumerate(categories):
            rows.append([{
                "text": f"🍽 {category[:35]}",
                "callback_data": f"pos:cat:{index}",
            }])

        rows.append([{
            "text": "🛒 Savatni ko'rish",
            "callback_data": "pos:cart",
        }])
        rows.append([{
            "text": "❌ Bekor qilish",
            "callback_data": "pos:cancel",
        }])

        return {"inline_keyboard": rows}

    def _category_by_index(self, index):
        categories = sorted({
            str(x.get("category", "Boshqa"))
            for x in self._menu()
        })
        try:
            return categories[int(index)]
        except (ValueError, IndexError):
            return None

    def _products_keyboard(self, category):
        rows = []

        for item in self._menu():
            if str(item.get("category", "Boshqa")) != category:
                continue

            try:
                price = int(item.get("price", 0))
            except (TypeError, ValueError):
                continue

            rows.append([{
                "text": (
                    f"{str(item.get('name', 'Taom'))[:35]} — "
                    f"{self._money(price)}"
                ),
                "callback_data": f"pos:add:{item.get('id')}",
            }])

        rows.extend([
            [{
                "text": "⬅️ Kategoriyalar",
                "callback_data": "pos:categories",
            }],
            [{
                "text": "🛒 Savat",
                "callback_data": "pos:cart",
            }],
            [{
                "text": "❌ Bekor qilish",
                "callback_data": "pos:cancel",
            }],
        ])

        return {"inline_keyboard": rows}

    def _find_item(self, item_id):
        for item in self._menu():
            if str(item.get("id")) == str(item_id):
                return item
        return None

    # --------------------------------------------------
    # BUYURTMA JARAYONI
    # --------------------------------------------------

    async def _start_order(self, uid, chat_id):
        self._sessions()[str(uid)] = {
            "state": "ordering",
            "table": None,
            "cart": {},
        }
        await self._save()

        await self._send(
            chat_id,
            "🧾 <b>YANGI BUYURTMA</b>\n\nStol raqamini tanlang:",
            self._table_keyboard(),
        )

    async def _show_categories(self, chat_id, message_id=None):
        text = (
            "🍽 <b>MENYU</b>\n\n"
            "Kerakli kategoriyani tanlang:"
        )

        if message_id:
            await self._edit(
                chat_id, message_id, text,
                self._categories_keyboard(),
            )
        else:
            await self._send(
                chat_id, text,
                self._categories_keyboard(),
            )

    async def _show_cart(self, uid, chat_id, message_id=None):
        state = self._state(uid)
        cart = state.get("cart", {})
        lines = []
        total = 0

        for item_id, quantity in cart.items():
            item = self._find_item(item_id)
            if not item:
                continue

            price = int(item.get("price", 0))
            quantity = int(quantity)
            subtotal = price * quantity
            total += subtotal

            lines.append(
                f"• {escape(str(item.get('name')))} × {quantity}"
                f" — {self._money(subtotal)}"
            )

        if lines:
            body = "\n".join(lines)
            body += f"\n\n<b>JAMI: {self._money(total)}</b>"
        else:
            body = "Savat hozircha bo'sh."

        table = state.get("table")
        text = (
            "🛒 <b>BUYURTMA SAVATI</b>\n\n"
            f"🪑 Stol: {table or 'tanlanmagan'}\n\n"
            f"{body}"
        )

        buttons = []

        if lines:
            buttons.extend([
                [{
                    "text": "➕ Taom qo'shish",
                    "callback_data": "pos:categories",
                }],
                [{
                    "text": "✅ Buyurtmani yuborish",
                    "callback_data": "pos:checkout",
                }],
                [{
                    "text": "🗑 Savatni tozalash",
                    "callback_data": "pos:clear",
                }],
            ])
        else:
            buttons.append([{
                "text": "🍽 Menyuni ochish",
                "callback_data": "pos:categories",
            }])

        buttons.append([{
            "text": "❌ Bekor qilish",
            "callback_data": "pos:cancel",
        }])

        markup = {"inline_keyboard": buttons}

        if message_id:
            await self._edit(chat_id, message_id, text, markup)
        else:
            await self._send(chat_id, text, markup)

    async def _checkout(self, uid, chat_id):
        state = self._state(uid)
        cart = state.get("cart", {})
        table = state.get("table")

        if not cart or not table:
            await self._send(
                chat_id,
                "❌ Buyurtma uchun stol va kamida bitta taom tanlang.",
            )
            return

        items = []
        total = 0

        for item_id, quantity in cart.items():
            item = self._find_item(item_id)
            if not item:
                continue

            quantity = int(quantity)
            price = int(item.get("price", 0))
            subtotal = price * quantity
            total += subtotal

            items.append({
                "id": str(item_id),
                "name": str(item.get("name", "Taom")),
                "quantity": quantity,
                "price": price,
                "subtotal": subtotal,
            })

        if not items:
            await self._send(chat_id, "❌ Savatda yaroqli taom yo'q.")
            return

        order_id = uuid.uuid4().hex[:12].upper()
        order = {
            "id": order_id,
            "table": int(table),
            "staff_id": int(uid),
            "items": items,
            "total": total,
            "status": "new",
            "created_at": int(time.time()),
            "updated_at": int(time.time()),
        }

        self._orders()[order_id] = order
        self._sessions().pop(str(uid), None)
        await self._save()

        lines = [
            f"• {escape(x['name'])} × {x['quantity']} — "
            f"{self._money(x['subtotal'])}"
            for x in items
        ]

        summary = (
            f"🧾 <b>BUYURTMA #{order_id}</b>\n\n"
            f"🪑 Stol: {table}\n"
            + "\n".join(lines)
            + f"\n\n<b>JAMI: {self._money(total)}</b>"
        )

        await self._send(
            chat_id,
            "✅ Buyurtma qabul qilindi!\n\n" + summary,
            self._admin_keyboard() if self._is_admin(uid)
            else self._staff_keyboard(),
        )

        kitchen_id = self.settings.get("kitchen_group_id")

        if kitchen_id:
            kitchen_markup = {
                "inline_keyboard": [[
                    {
                        "text": "👨‍🍳 Qabul qilish",
                        "callback_data": f"pos:accept:{order_id}",
                    },
                    {
                        "text": "❌ Rad etish",
                        "callback_data": f"pos:reject:{order_id}",
                    },
                ]]
            }

            try:
                await self._send(
                    int(kitchen_id),
                    "🔔 <b>YANGI BUYURTMA!</b>\n\n" + summary,
                    kitchen_markup,
                )
            except Exception:
                logger.exception("Oshxonaga buyurtma yuborilmadi")
                await self._send(
                    chat_id,
                    "⚠️ Buyurtma saqlandi, ammo oshxona guruhiga "
                    "xabar yuborilmadi. Guruh sozlamasini tekshiring.",
                )
        else:
            await self._send(
                chat_id,
                "⚠️ Oshxona guruhi hali ulanmagan. "
                "Admin sozlamalardan guruhni ulashi kerak.",
            )

    async def _my_orders(self, uid, chat_id, admin=False):
        orders = list(self._orders().values())

        if not admin:
            orders = [
                x for x in orders
                if str(x.get("staff_id")) == str(uid)
            ]

        orders.sort(
            key=lambda x: int(x.get("created_at", 0)),
            reverse=True,
        )

        if not orders:
            await self._send(chat_id, "📋 Hozircha buyurtmalar yo'q.")
            return

        labels = {
            "new": "🆕 Yangi",
            "accepted": "👨‍🍳 Qabul qilindi",
            "ready": "✅ Tayyor",
            "served": "🍽 Topshirildi",
            "rejected": "❌ Rad etildi",
            "cancelled": "🚫 Bekor qilindi",
        }

        for order in orders[:20]:
            text = (
                f"🧾 <b>#{order['id']}</b>\n"
                f"🪑 Stol: {order.get('table')}\n"
                f"💰 Jami: {self._money(order.get('total', 0))}\n"
                f"📌 Holat: {labels.get(order.get('status'), 'Noma’lum')}"
            )

            buttons = []
            if self._is_admin(uid) and order.get("status") in (
                "new", "accepted", "ready"
            ):
                buttons.append([{
                    "text": "🔄 Holatini yangilash",
                    "callback_data": f"pos:status:{order['id']}",
                }])

            markup = {"inline_keyboard": buttons} if buttons else None
            await self._send(chat_id, text, markup)

    # --------------------------------------------------
    # ADMIN: MENYU BOSHQARUVI
    # --------------------------------------------------

    async def _menu_admin(self, chat_id):
        buttons = [
            [{"text": "➕ Taom qo'shish", "callback_data": "adm:additem"}]
        ]

        for item in self._menu()[:40]:
            buttons.append([{
                "text": (
                    f"🍽 {str(item.get('name', 'Taom'))[:25]} "
                    f"— {self._money(item.get('price', 0))}"
                ),
                "callback_data": f"adm:item:{item.get('id')}",
            }])

        buttons.append([{
            "text": "🏠 Bosh menyu",
            "callback_data": "adm:home",
        }])

        await self._send(
            chat_id,
            "🍽 <b>MENYU BOSHQARUVI</b>\n\n"
            "Taomni tanlang yoki yangi taom qo'shing:",
            {"inline_keyboard": buttons},
        )

    async def _item_details(self, chat_id, item_id):
        item = self._find_item(item_id)
        if not item:
            await self._send(chat_id, "❌ Taom topilmadi.")
            return

        text = (
            "🍽 <b>TAOM SOZLAMALARI</b>\n\n"
            f"Nom: {escape(str(item.get('name')))}\n"
            f"Kategoriya: {escape(str(item.get('category')))}\n"
            f"Narx: {self._money(item.get('price', 0))}\n"
            f"ID: <code>{escape(str(item_id))}</code>"
        )

        markup = {
            "inline_keyboard": [
                [{
                    "text": "💰 Narxni o'zgartirish",
                    "callback_data": f"adm:price:{item_id}",
                }],
                [{
                    "text": "✏️ Nomini o'zgartirish",
                    "callback_data": f"adm:name:{item_id}",
                }],
                [{
                    "text": "🗑 Taomni o'chirish",
                    "callback_data": f"adm:delete:{item_id}",
                }],
                [{
                    "text": "⬅️ Menyuga qaytish",
                    "callback_data": "adm:menu",
                }],
            ]
        }

        await self._send(chat_id, text, markup)

    async def _staff_panel(self, chat_id):
        buttons = [
            [{"text": "➕ Xodim qo'shish", "callback_data": "adm:addstaff"}]
        ]

        for uid in self._staff()[:40]:
            buttons.append([{
                "text": f"👤 {uid} — o'chirish",
                "callback_data": f"adm:delstaff:{uid}",
            }])

        buttons.append([{
            "text": "🏠 Bosh menyu",
            "callback_data": "adm:home",
        }])

        await self._send(
            chat_id,
            "👥 <b>XODIMLAR BOSHQARUVI</b>\n\n"
            "Xodimni qo'shish yoki o'chirish uchun tugmani bosing.",
            {"inline_keyboard": buttons},
        )

    async def _settings_panel(self, chat_id):
        kitchen = self.settings.get("kitchen_group_id") or "Ulanmagan"

        markup = {
            "inline_keyboard": [
                [{
                    "text": "👨‍🍳 Oshxona guruhini ulash",
                    "callback_data": "adm:kitchen",
                }],
                [{
                    "text": "🔄 Guruh sozlamasini tekshirish",
                    "callback_data": "adm:settings",
                }],
                [{
                    "text": "🏠 Bosh menyu",
                    "callback_data": "adm:home",
                }],
            ]
        }

        await self._send(
            chat_id,
            "⚙️ <b>SOZLAMALAR</b>\n\n"
            f"👨‍🍳 Oshxona guruhi: <code>{escape(str(kitchen))}</code>\n\n"
            "Oshxona guruhini ulash uchun botni guruhga qo'shing. "
            "Guruh ID raqamini guruh ma'lumotlaridan olib, "
            "tugma bosilgandan keyin yuboring.",
            markup,
        )

    async def _stats(self, chat_id):
        orders = list(self._orders().values())
        today = time.strftime("%Y-%m-%d", time.localtime())

        today_orders = [
            x for x in orders
            if time.strftime(
                "%Y-%m-%d",
                time.localtime(int(x.get("created_at", 0))),
            ) == today
        ]

        completed = [
            x for x in orders
            if x.get("status") in ("served", "ready")
        ]

        today_completed = [
            x for x in today_orders
            if x.get("status") in ("served", "ready")
        ]

        revenue = sum(int(x.get("total", 0)) for x in completed)
        today_revenue = sum(
            int(x.get("total", 0)) for x in today_completed
        )

        await self._send(
            chat_id,
            "📊 <b>KAFE STATISTIKASI</b>\n\n"
            f"🧾 Jami buyurtmalar: {len(orders)}\n"
            f"📅 Bugungi buyurtmalar: {len(today_orders)}\n"
            f"✅ Tayyor/topshirilgan: {len(completed)}\n"
            f"💰 Jami savdo: {self._money(revenue)}\n"
            f"💵 Bugungi savdo: {self._money(today_revenue)}\n"
            f"👥 Xodimlar: {len(self._staff())}\n"
            f"🍽 Menyudagi taomlar: {len(self._menu())}",
        )

    # --------------------------------------------------
    # MATNLI JAVOB HOLATLARI
    # --------------------------------------------------

    async def _handle_text_state(self, uid, chat_id, text):
        state = self._state(uid)
        action = state.get("admin_action")

        if not action:
            return False

        if text == "❌ Bekor qilish":
            state.pop("admin_action", None)
            await self._save()
            await self._send(
                chat_id,
                "Bekor qilindi.",
                self._admin_keyboard(),
            )
            return True

        if action == "additem_name":
            if not text or len(text) > 60:
                await self._send(chat_id, "Taom nomi 1–60 belgidan iborat bo'lsin.")
                return True

            state["new_item"] = {"name": text}
            state["admin_action"] = "additem_price"
            await self._save()
            await self._send(
                chat_id,
                "💰 Taom narxini faqat raqam bilan yuboring:",
                self._back_keyboard(),
            )
            return True

        if action == "additem_price":
            if not text.isdigit() or not 1 <= int(text) <= 100_000_000:
                await self._send(chat_id, "❌ Narx 1 dan 100 000 000 gacha raqam bo'lsin.")
                return True

            state["new_item"]["price"] = int(text)
            state["admin_action"] = "additem_category"
            await self._save()
            await self._send(
                chat_id,
                "📂 Taom kategoriyasini yuboring (masalan: Taomlar, Ichimliklar):",
                self._back_keyboard(),
            )
            return True

        if action == "additem_category":
            if not text or len(text) > 30:
                await self._send(chat_id, "Kategoriya 1–30 belgidan iborat bo'lsin.")
                return True

            item = state.get("new_item", {})
            item.update({
                "id": uuid.uuid4().hex[:10],
                "category": text,
            })

            self._menu().append(item)
            state.pop("new_item", None)
            state.pop("admin_action", None)
            await self._save()

            await self._send(
                chat_id,
                f"✅ <b>Taom qo'shildi!</b>\n\n"
                f"{escape(item['name'])} — {self._money(item['price'])}",
                self._admin_keyboard(),
            )
            return True

        if action.startswith("price:"):
            item_id = action.split(":", 1)[1]
            item = self._find_item(item_id)

            if not item:
                state.pop("admin_action", None)
                await self._send(chat_id, "Taom topilmadi.")
                return True

            if not text.isdigit() or not 1 <= int(text) <= 100_000_000:
                await self._send(chat_id, "❌ To'g'ri narxni raqam bilan yuboring.")
                return True

            item["price"] = int(text)
            state.pop("admin_action", None)
            await self._save()

            await self._send(
                chat_id,
                f"✅ Narx yangilandi: {self._money(item['price'])}",
                self._admin_keyboard(),
            )
            return True

        if action.startswith("name:"):
            item_id = action.split(":", 1)[1]
            item = self._find_item(item_id)

            if not item:
                state.pop("admin_action", None)
                await self._send(chat_id, "Taom topilmadi.")
                return True

            if not text or len(text) > 60:
                await self._send(chat_id, "Taom nomi 1–60 belgidan iborat bo'lsin.")
                return True

            item["name"] = text
            state.pop("admin_action", None)
            await self._save()

            await self._send(
                chat_id,
                "✅ Taom nomi o'zgartirildi.",
                self._admin_keyboard(),
            )
            return True

        if action == "addstaff":
            if not text.isdigit():
                await self._send(chat_id, "❌ Telegram ID faqat raqam bo'lishi kerak.")
                return True

            staff_id = int(text)
            if staff_id == self._owner():
                await self._send(chat_id, "Bu foydalanuvchi bot egasi.")
                return True

            if str(staff_id) not in self._staff():
                self._staff().append(staff_id)

            state.pop("admin_action", None)
            await self._save()

            await self._send(
                chat_id,
                f"✅ Xodim qo'shildi: <code>{staff_id}</code>",
                self._admin_keyboard(),
            )
            return True

        if action == "kitchen":
            try:
                group_id = int(text)
                if group_id >= 0:
                    raise ValueError
            except ValueError:
                await self._send(
                    chat_id,
                    "❌ Guruh ID manfiy raqam bo'lishi kerak. "
                    "Masalan: -1001234567890",
                )
                return True

            self.settings["kitchen_group_id"] = group_id
            state.pop("admin_action", None)
            await self._save()

            await self._send(
                chat_id,
                "✅ Oshxona guruhi saqlandi.\n"
                "Bot guruhga qo'shilganini tekshiring.",
                self._admin_keyboard(),
            )
            return True

        return False

    # --------------------------------------------------
    # CALLBACKLAR
    # --------------------------------------------------

    async def _handle_callback(self, callback):
        data = callback.get("data", "")
        sender_id = (callback.get("from") or {}).get("id")
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        message_id = message.get("message_id")
        chat_type = chat.get("type")

        if not sender_id:
            await self._answer(callback, "Foydalanuvchi aniqlanmadi.")
            return

        # Oshxona guruhidagi buyurtma tugmalari
        if data.startswith(("pos:accept:", "pos:reject:", "pos:ready:", "pos:served:")):
            kitchen_id = self.settings.get("kitchen_group_id")

            if (
                chat_type not in ("group", "supergroup")
                or str(chat_id) != str(kitchen_id)
            ):
                await self._answer(callback, "Bu tugma faqat oshxona guruhida ishlaydi.")
                return

            if not self._is_staff(sender_id):
                await self._answer(callback, "Sizga ruxsat berilmagan.")
                return

            parts = data.split(":")
            action, order_id = parts[1], parts[2]
            order = self._orders().get(order_id)

            if not order:
                await self._answer(callback, "Buyurtma topilmadi.")
                return

            transitions = {
                "accept": ("new", "accepted"),
                "reject": ("new", "rejected"),
                "ready": ("accepted", "ready"),
                "served": ("ready", "served"),
            }

            expected, new_status = transitions[action]

            if order.get("status") != expected:
                await self._answer(callback, "Buyurtma holati avval o'zgartirilgan.")
                return

            order["status"] = new_status
            order["updated_at"] = int(time.time())
            await self._save()

            labels = {
                "accepted": "👨‍🍳 QABUL QILINDI",
                "rejected": "❌ RAD ETILDI",
                "ready": "✅ TAYYOR",
                "served": "🍽 MIJOZGA TOPSHIRILDI",
            }

            next_buttons = []
            if new_status == "accepted":
                next_buttons = [[{
                    "text": "✅ Tayyor",
                    "callback_data": f"pos:ready:{order_id}",
                }]]
            elif new_status == "ready":
                next_buttons = [[{
                    "text": "🍽 Mijozga topshirildi",
                    "callback_data": f"pos:served:{order_id}",
                }]]

            if message_id:
                new_text = (
                    (message.get("text") or "")
                    + "\n\n"
                    + labels[new_status]
                )
                await self._edit(
                    chat_id,
                    message_id,
                    new_text,
                    {"inline_keyboard": next_buttons} if next_buttons else {
                        "inline_keyboard": [[{
                            "text": "✅ Yakunlandi",
                            "callback_data": "pos:done",
                        }]]
                    },
                )

            await self._answer(callback, labels[new_status])

            try:
                await self._send(
                    int(order["staff_id"]),
                    f"{labels[new_status]}\n"
                    f"Buyurtma: #{order_id}\n"
                    f"Stol: {order['table']}",
                )
            except Exception:
                logger.warning("Ofitsiantga xabar yuborilmadi")

            return

        if data == "pos:done":
            await self._answer(callback, "Buyurtma yakunlangan.")
            return

        if not self._is_staff(sender_id):
            await self._answer(callback, "Sizga ruxsat berilmagan.")
            return

        # Admin callbacklari
        if data.startswith("adm:"):
            if not self._is_admin(sender_id):
                await self._answer(callback, "Faqat admin uchun.")
                return

            await self._answer(callback)

            if data == "adm:home":
                await self._send(chat_id, "🏠 Bosh menyu", self._admin_keyboard())
                return

            if data == "adm:menu":
                await self._menu_admin(chat_id)
                return

            if data.startswith("adm:item:"):
                await self._item_details(chat_id, data.split(":", 2)[2])
                return

            if data == "adm:additem":
                self._state(sender_id)["admin_action"] = "additem_name"
                await self._save()
                await self._send(
                    chat_id,
                    "➕ Taom nomini yuboring:",
                    self._back_keyboard(),
                )
                return

            if data.startswith("adm:price:"):
                item_id = data.split(":", 2)[2]
                self._state(sender_id)["admin_action"] = f"price:{item_id}"
                await self._save()
                await self._send(
                    chat_id,
                    "💰 Yangi narxni raqam bilan yuboring:",
                    self._back_keyboard(),
                )
                return

            if data.startswith("adm:name:"):
                item_id = data.split(":", 2)[2]
                self._state(sender_id)["admin_action"] = f"name:{item_id}"
                await self._save()
                await self._send(
                    chat_id,
                    "✏️ Taomning yangi nomini yuboring:",
                    self._back_keyboard(),
                )
                return

            if data.startswith("adm:delete:"):
                item_id = data.split(":", 2)[2]
                item = self._find_item(item_id)

                if not item:
                    await self._send(chat_id, "Taom topilmadi.")
                    return

                self.settings["pos_menu"] = [
                    x for x in self._menu()
                    if str(x.get("id")) != str(item_id)
                ]
                await self._save()
                await self._send(
                    chat_id,
                    f"🗑 {escape(str(item.get('name')))} menyudan o'chirildi.",
                )
                await self._menu_admin(chat_id)
                return

            if data == "adm:addstaff":
                self._state(sender_id)["admin_action"] = "addstaff"
                await self._save()
                await self._send(
                    chat_id,
                    "👤 Xodimning Telegram ID raqamini yuboring:",
                    self._back_keyboard(),
                )
                return

            if data.startswith("adm:delstaff:"):
                staff_id = data.split(":", 2)[2]

                if self._is_owner(sender_id):
                    self.settings["staff_ids"] = [
                        x for x in self._staff()
                        if str(x) != str(staff_id)
                    ]
                    await self._save()
                    await self._send(chat_id, "✅ Xodim o'chirildi.")
                else:
                    await self._send(
                        chat_id,
                        "⛔ Xodimlarni faqat bot egasi o'chira oladi.",
                    )
                await self._staff_panel(chat_id)
                return

            if data == "adm:kitchen":
                self._state(sender_id)["admin_action"] = "kitchen"
                await self._save()
                await self._send(
                    chat_id,
                    "👨‍🍳 Oshxona guruhining ID raqamini yuboring:\n"
                    "Masalan: -1001234567890",
                    self._back_keyboard(),
                )
                return

            if data == "adm:settings":
                await self._settings_panel(chat_id)
                return

            await self._send(chat_id, "Noma'lum admin tugmasi.")
            return

        # Buyurtma callbacklari
        state = self._state(sender_id)

        if data == "pos:cancel":
            self._sessions().pop(str(sender_id), None)
            await self._save()
            await self._answer(callback, "Bekor qilindi.")
            await self._send(
                chat_id,
                "🚫 Buyurtma bekor qilindi.",
                self._admin_keyboard() if self._is_admin(sender_id)
                else self._staff_keyboard(),
            )
            return

        if data.startswith("pos:table:"):
            try:
                table = int(data.split(":")[-1])
                if not 1 <= table <= 12:
                    raise ValueError
            except ValueError:
                await self._answer(callback, "Stol raqami noto'g'ri.")
                return

            state.update({
                "state": "ordering",
                "table": table,
                "cart": {},
            })
            await self._save()
            await self._answer(callback, f"{table}-stol tanlandi.")
            await self._show_categories(chat_id)
            return

        if data.startswith("pos:cat:"):
            category = self._category_by_index(data.split(":")[-1])
            if category is None:
                await self._answer(callback, "Kategoriya topilmadi.")
                return

            await self._answer(callback)
            await self._edit(
                chat_id,
                message_id,
                f"🍽 <b>{escape(category)}</b>\nTaomni tanlang:",
                self._products_keyboard(category),
            )
            return

        if data == "pos:categories":
            await self._answer(callback)
            await self._show_categories(chat_id, message_id)
            return

        if data.startswith("pos:add:"):
            if state.get("state") != "ordering":
                await self._answer(callback, "Avval yangi buyurtma boshlang.")
                return

            item_id = data.split(":", 2)[2]
            item = self._find_item(item_id)

            if not item:
                await self._answer(callback, "Taom topilmadi.")
                return

            cart = state.setdefault("cart", {})
            cart[item_id] = int(cart.get(item_id, 0)) + 1
            await self._save()
            await self._answer(
                callback,
                f"{item['name']} savatga qo'shildi.",
            )
            return

        if data == "pos:cart":
            await self._answer(callback)
            await self._show_cart(sender_id, chat_id, message_id)
            return

        if data == "pos:clear":
            state["cart"] = {}
            await self._save()
            await self._answer(callback, "Savat tozalandi.")
            await self._show_cart(sender_id, chat_id, message_id)
            return

        if data == "pos:checkout":
            await self._answer(callback, "Buyurtma yuborilmoqda...")
            await self._checkout(sender_id, chat_id)
            return

        if data.startswith("pos:status:"):
            if not self._is_admin(sender_id):
                await self._answer(callback, "Faqat admin uchun.")
                return

            order_id = data.split(":", 2)[2]
            order = self._orders().get(order_id)
            if not order:
                await self._answer(callback, "Buyurtma topilmadi.")
                return

            await self._answer(callback)
            await self._send(
                chat_id,
                f"Buyurtma #{order_id}\n"
                f"Joriy holat: {order.get('status')}",
            )
            return

        await self._answer(callback, "Noma'lum tugma.")

    # --------------------------------------------------
    # UPDATE HANDLER
    # --------------------------------------------------

    async def handle_update(self, update: dict) -> None:
        callback = update.get("callback_query")

        if callback:
            await self._handle_callback(callback)
            return

        message = update.get("message")
        if not message:
            return

        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        user = message.get("from") or {}
        uid = user.get("id")
        text = (message.get("text") or "").strip()

        if not chat_id or not uid:
            return

        # Guruhdagi oddiy xabarlarni buyurtma sifatida qabul qilmaymiz.
        if chat.get("type") != "private":
            return

        if self.is_blocked(chat_id):
            return

        if text == "/start":
            if not self._is_staff(uid):
                await self._send(
                    chat_id,
                    "⛔ Sizga ruxsat berilmagan.\n"
                    "Kafe egasidan kirish huquqini so'rang.",
                )
                return

            await self._send(
                chat_id,
                "🍽 <b>KAFE POS</b>\n\nKerakli bo'limni tanlang.",
                self._admin_keyboard() if self._is_admin(uid)
                else self._staff_keyboard(),
            )
            return

        if not self._is_staff(uid):
            await self._send(chat_id, "⛔ Sizga ruxsat berilmagan.")
            return

        # Tugma boshlangan ma'lumot kiritish bosqichlari
        if await self._handle_text_state(uid, chat_id, text):
            return

        if text == "❌ Bekor qilish":
            self._sessions().pop(str(uid), None)
            await self._save()
            await self._send(
                chat_id,
                "Bekor qilindi.",
                self._admin_keyboard() if self._is_admin(uid)
                else self._staff_keyboard(),
            )
            return

        if text == "🧾 Yangi buyurtma":
            await self._start_order(uid, chat_id)
            return

        if text == "📋 Buyurtmalarim":
            await self._my_orders(uid, chat_id)
            return

        if text == "📋 Barcha buyurtmalar" and self._is_admin(uid):
            await self._my_orders(uid, chat_id, admin=True)
            return

        if text == "📊 Statistika" and self._is_admin(uid):
            await self._stats(chat_id)
            return

        if text == "🍽 Menyu":
            await self._show_categories(chat_id)
            return

        if text == "🍽 Menyu boshqaruvi" and self._is_admin(uid):
            await self._menu_admin(chat_id)
            return

        if text == "👥 Xodimlar" and self._is_admin(uid):
            await self._staff_panel(chat_id)
            return

        if text == "⚙️ Sozlamalar" and self._is_admin(uid):
            await self._settings_panel(chat_id)
            return

        if text == "🏠 Bosh menyu":
            await self._send(chat_id, "🏠 Bosh menyu", self._admin_keyboard())
            return

        if text == "ℹ️ Yordam":
            await self._send(
                chat_id,
                "ℹ️ <b>YORDAM</b>\n\n"
                "1. 🧾 Yangi buyurtma tugmasini bosing.\n"
                "2. Stol raqamini tanlang.\n"
                "3. Kategoriya va taomlarni tanlang.\n"
                "4. Savatni tekshirib, buyurtmani yuboring.\n\n"
                "Buyurtma oshxona guruhiga yuboriladi.",
                self._staff_keyboard(),
            )
            return

        state = self._state(uid)
        if state.get("state") == "ordering":
            await self._send(
                chat_id,
                "👇 Buyurtmani pastdagi inline tugmalar orqali davom ettiring.",
            )
            return

        await self._send(
            chat_id,
            "Kerakli bo'limni pastdagi tugmalardan tanlang.",
            self._admin_keyboard() if self._is_admin(uid)
            else self._staff_keyboard(),
        )
