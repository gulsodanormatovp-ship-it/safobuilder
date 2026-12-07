
import logging
import time
from html import escape

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger(__name__)


class KafePosBot(ChildBot):
    """SafoBuilder professional Kafe POS bot."""

    DEFAULT_MENU = [
        {"id": "osh", "name": "Osh", "price": 30000, "category": "Taomlar"},
        {"id": "shashlik", "name": "Shashlik", "price": 18000, "category": "Taomlar"},
        {"id": "lagmon", "name": "Lag'mon", "price": 28000, "category": "Taomlar"},
        {"id": "somsa", "name": "Somsa", "price": 10000, "category": "Taomlar"},
        {"id": "salat", "name": "Achchiq-chuchuk", "price": 12000, "category": "Salatlar"},
        {"id": "choy", "name": "Choy", "price": 5000, "category": "Ichimliklar"},
        {"id": "cola", "name": "Coca-Cola", "price": 10000, "category": "Ichimliklar"},
    ]

    def _owner(self):
        try:
            return int(self.settings.get("owner_telegram_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _is_owner(self, uid):
        return self._owner() != 0 and str(uid) == str(self._owner())

    def _admins(self):
        return [str(x) for x in self.settings.get("admins", [])]

    def _is_admin(self, uid):
        return self._is_owner(uid) or str(uid) in self._admins()

    def _staff(self):
        return [str(x) for x in self.settings.get("staff_ids", [])]

    def _is_staff(self, uid):
        return self._is_admin(uid) or str(uid) in self._staff()

    def _menu(self):
        menu = self.settings.get("pos_menu")
        if not isinstance(menu, list) or not menu:
            menu = [dict(item) for item in self.DEFAULT_MENU]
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

    async def _save(self):
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()

    async def _send(self, chat_id, text, markup=None):
        params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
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
            logger.exception("POS callback answer xatosi")

    def _staff_keyboard(self):
        return {
            "keyboard": [
                [{"text": "🧾 Yangi buyurtma"}],
                [{"text": "📋 Buyurtmalarim"}, {"text": "🍽 Menyu"}],
                [{"text": "ℹ️ Yordam"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _admin_keyboard(self):
        return {
            "keyboard": [
                [{"text": "🧾 Yangi buyurtma"}, {"text": "📋 Barcha buyurtmalar"}],
                [{"text": "📊 Statistika"}, {"text": "🍽 Menyu boshqaruvi"}],
                [{"text": "👥 Xodimlar"}, {"text": "⚙️ Sozlamalar"}],
                [{"text": "🏠 Bosh menyu"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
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
            str(item.get("category", "Boshqa"))
            for item in self._menu()
        })
        rows = []
        for category in categories:
            rows.append([{
                "text": f"🍽 {category}",
                "callback_data": f"pos:cat:{category[:30]}",
            }])
        rows.append([{"text": "🛒 Savatni ko'rish", "callback_data": "pos:cart"}])
        rows.append([{"text": "❌ Bekor qilish", "callback_data": "pos:cancel"}])
        return {"inline_keyboard": rows}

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
                "text": f"{item.get('name', 'Taom')} — {price:,} so'm".replace(",", " "),
                "callback_data": f"pos:add:{item.get('id')}",
            }])
        rows.append([{"text": "⬅️ Kategoriyalar", "callback_data": "pos:categories"}])
        rows.append([{"text": "🛒 Savat", "callback_data": "pos:cart"}])
        rows.append([{"text": "❌ Bekor qilish", "callback_data": "pos:cancel"}])
        return {"inline_keyboard": rows}

    def _find_item(self, item_id):
        for item in self._menu():
            if str(item.get("id")) == str(item_id):
                return item
        return None

    def _get_session(self, uid):
        return self._sessions().setdefault(str(uid), {})

    async def _start_order(self, uid, chat_id):
        self._sessions()[str(uid)] = {
            "state": "ordering",
            "table": None,
            "cart": {},
        }
        await self._save()
        await self._send(
            chat_id,
            "🧾 <b>Yangi buyurtma</b>\n\nStol raqamini tanlang:",
            self._table_keyboard(),
        )

    async def _show_categories(self, chat_id, edit=None):
        text = "🍽 <b>Taomlar menyusi</b>\n\nKerakli kategoriyani tanlang:"
        if edit:
            await self._edit(chat_id, edit, text, self._categories_keyboard())
        else:
            await self._send(chat_id, text, self._categories_keyboard())

    async def _show_cart(self, uid, chat_id, edit=None):
        session = self._get_session(uid)
        cart = session.get("cart", {})
        lines = []
        total = 0

        for item_id, quantity in cart.items():
            item = self._find_item(item_id)
            if not item:
                continue
            price = int(item.get("price", 0))
            subtotal = price * int(quantity)
            total += subtotal
            lines.append(
                f"• {escape(str(item.get('name')))} × {quantity} "
                f"= {subtotal:,} so'm".replace(",", " ")
            )

        if not lines:
            body = "🛒 Savat hozircha bo'sh."
        else:
            body = "\n".join(lines)
            body += f"\n\n<b>Jami: {total:,} so'm</b>".replace(",", " ")

        buttons = []
        if lines:
            buttons.append([
                {"text": "➕ Yana taom qo'shish", "callback_data": "pos:categories"}
            ])
            buttons.append([
                {"text": "✅ Buyurtmani yuborish", "callback_data": "pos:checkout"}
            ])
            buttons.append([
                {"text": "🗑 Savatni tozalash", "callback_data": "pos:clear"}
            ])
        else:
            buttons.append([
                {"text": "🍽 Menyuni ochish", "callback_data": "pos:categories"}
            ])

        buttons.append([
            {"text": "❌ Bekor qilish", "callback_data": "pos:cancel"}
        ])

        text = (
            f"🛒 <b>SAVAT</b>\n"
            f"🪑 Stol: {session.get('table') or 'Tanlanmagan'}\n\n{body}"
        )
        markup = {"inline_keyboard": buttons}

        if edit:
            await self._edit(chat_id, edit, text, markup)
        else:
            await self._send(chat_id, text, markup)

    async def _checkout(self, uid, chat_id):
        session = self._get_session(uid)
        cart = session.get("cart", {})
        if not cart or not session.get("table"):
            await self._send(chat_id, "❌ Buyurtma bo'sh yoki stol tanlanmagan.")
            return

        total = 0
        items = []
        lines = []

        for item_id, quantity in cart.items():
            item = self._find_item(item_id)
            if not item:
                continue
            price = int(item.get("price", 0))
            quantity = int(quantity)
            subtotal = price * quantity
            total += subtotal
            items.append({
                "id": str(item_id),
                "name": str(item.get("name", "Taom")),
                "price": price,
                "quantity": quantity,
                "subtotal": subtotal,
            })
            lines.append(
                f"• {escape(str(item.get('name')))} × {quantity} "
                f"— {subtotal:,} so'm".replace(",", " ")
            )

        if not items:
            await self._send(chat_id, "❌ Savatda yaroqli mahsulot topilmadi.")
            return

        order_id = str(int(time.time() * 1000))
        order = {
            "id": order_id,
            "table": int(session["table"]),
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

        order_text = (
            f"🧾 <b>YANGI BUYURTMA #{order_id[-6:]}</b>\n\n"
            f"🪑 Stol: <b>{order['table']}</b>\n"
            f"👨‍🍳 Ofitsiant ID: <code>{uid}</code>\n\n"
            + "\n".join(lines)
            + f"\n\n💰 <b>JAMI: {total:,} so'm</b>".replace(",", " ")
        )

        kitchen_id = self.settings.get("kitchen_group_id")
        if kitchen_id:
            try:
                await self._send(
                    kitchen_id,
                    order_text,
                    {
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
                    },
                )
            except Exception:
                logger.exception("Oshxonaga buyurtma yuborilmadi")
                await self._send(
                    chat_id,
                    "⚠️ Buyurtma saqlandi, lekin oshxonaga yuborishda xatolik bo'ldi. Admin bilan bog'laning.",
                )
                return
        else:
            await self._send(
                chat_id,
                "⚠️ Oshxona guruhi sozlanmagan. Admin /oshxona GROUP_ID buyrug'ini bajarishi kerak.",
            )

        await self._send(
            chat_id,
            f"✅ <b>Buyurtma saqlandi!</b>\n"
            f"Buyurtma: #{order_id[-6:]}\n"
            f"Stol: {order['table']}\n"
            f"Jami: {total:,} so'm\n\n"
            "Oshxona buyurtmani qabul qilishi bilan holati yangilanadi.".replace(",", " "),
            self._staff_keyboard(),
        )

    async def _my_orders(self, uid, chat_id, admin=False):
        orders = list(self._orders().values())
        if not admin:
            orders = [o for o in orders if str(o.get("staff_id")) == str(uid)]
        orders.sort(key=lambda x: int(x.get("created_at", 0)), reverse=True)
        orders = orders[:15]

        if not orders:
            await self._send(chat_id, "📋 Hozircha buyurtmalar mavjud emas.")
            return

        status_names = {
            "new": "🆕 Yangi",
            "accepted": "👨‍🍳 Qabul qilindi",
            "ready": "✅ Tayyor",
            "served": "🍽 Topshirildi",
            "rejected": "❌ Rad etildi",
            "cancelled": "🚫 Bekor qilindi",
        }
        lines = ["📋 <b>BUYURTMALAR</b>\n"]
        for order in orders:
            lines.append(
                f"#{str(order['id'])[-6:]} | "
                f"Stol {order.get('table')} | "
                f"{int(order.get('total', 0)):,} so'm\n"
                f"{status_names.get(order.get('status'), order.get('status'))}"
                .replace(",", " ")
            )
        await self._send(chat_id, "\n\n".join(lines))

    async def _stats(self, chat_id):
        orders = list(self._orders().values())
        today = time.strftime("%Y-%m-%d", time.localtime())
        today_orders = [
            o for o in orders
            if time.strftime(
                "%Y-%m-%d",
                time.localtime(int(o.get("created_at", 0))),
            ) == today
        ]
        completed = [o for o in orders if o.get("status") in ("served", "ready")]
        revenue = sum(int(o.get("total", 0)) for o in completed)
        today_revenue = sum(
            int(o.get("total", 0))
            for o in today_orders
            if o.get("status") in ("served", "ready")
        )

        text = (
            "📊 <b>KAFE STATISTIKASI</b>\n\n"
            f"🧾 Jami buyurtmalar: {len(orders)}\n"
            f"📅 Bugungi buyurtmalar: {len(today_orders)}\n"
            f"✅ Yakunlangan buyurtmalar: {len(completed)}\n"
            f"💰 Jami savdo: {revenue:,} so'm\n"
            f"💵 Bugungi savdo: {today_revenue:,} so'm\n"
            f"👥 Xodimlar: {len(self._staff())}"
        ).replace(",", " ")
        await self._send(chat_id, text)

    async def _show_menu_admin(self, chat_id):
        lines = ["🍽 <b>MENYU BOSHQARUVI</b>\n"]
        for item in self._menu():
            lines.append(
                f"• {escape(str(item.get('name')))} — "
                f"{int(item.get('price', 0)):,} so'm "
                f"({escape(str(item.get('category', 'Boshqa')))})"
                .replace(",", " ")
            )
        lines.append(
            "\nTaom qo'shish:\n"
            "<code>/taom Nomi|Narxi|Kategoriya</code>\n"
            "Narxni o'zgartirish:\n"
            "<code>/narx TAOM_ID|YANGI_NARX</code>\n"
            "Taomni o'chirish:\n"
            "<code>/ochir TAOM_ID</code>"
        )
        await self._send(chat_id, "\n".join(lines))

    async def _staff_list(self, chat_id):
        staff = self._staff()
        text = "👥 <b>XODIMLAR</b>\n\n"
        text += "\n".join(f"• <code>{x}</code>" for x in staff)
        if not staff:
            text += "Hozircha xodim qo'shilmagan."
        text += (
            "\n\nXodim qo'shish: <code>/xodim ID</code>\n"
            "Xodimni o'chirish: <code>/xodimochir ID</code>"
        )
        await self._send(chat_id, text)

    async def _settings(self, chat_id):
        kitchen = self.settings.get("kitchen_group_id") or "Sozlanmagan"
        currency = self.settings.get("currency", "so'm")
        await self._send(
            chat_id,
            "⚙️ <b>POS SOZLAMALARI</b>\n\n"
            f"👨‍🍳 Oshxona guruhi: <code>{escape(str(kitchen))}</code>\n"
            f"💱 Valyuta: {escape(str(currency))}\n\n"
            "Oshxona guruhini ulash:\n"
            "<code>/oshxona GROUP_ID</code>\n\n"
            "Botni oshxona guruhiga qo'shing va admin huquqini bering.",
        )

    async def _handle_callback(self, callback):
        data = callback.get("data", "")
        sender_id = callback.get("from", {}).get("id")
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")

        if not sender_id:
            await self._answer(callback, "Foydalanuvchi aniqlanmadi.")
            return

        if data.startswith("pos:accept:") or data.startswith("pos:reject:"):
            kitchen_id = self.settings.get("kitchen_group_id")
            if (
                not self._is_staff(sender_id)
                and str(chat_id) != str(kitchen_id)
            ):
                await self._answer(callback, "Bu amal uchun ruxsat yo'q.")
                return

            order_id = data.split(":")[-1]
            order = self._orders().get(order_id)
            if not order:
                await self._answer(callback, "Buyurtma topilmadi.")
                return

            if order.get("status") != "new":
                await self._answer(callback, "Buyurtma holati allaqachon o'zgargan.")
                return

            if data.startswith("pos:accept:"):
                order["status"] = "accepted"
                status_text = "👨‍🍳 Buyurtma oshxona tomonidan qabul qilindi."
                buttons = [[
                    {
                        "text": "✅ Tayyor",
                        "callback_data": f"pos:ready:{order_id}",
                    }
                ]]
            else:
                order["status"] = "rejected"
                status_text = "❌ Buyurtma oshxona tomonidan rad etildi."
                buttons = []

            order["updated_at"] = int(time.time())
            await self._save()
            await self._answer(callback, "Holat yangilandi.")
            if message_id and chat_id:
                try:
                    await self._edit(
                        chat_id,
                        message_id,
                        (message.get("text") or "") + "\n\n" + status_text,
                        {"inline_keyboard": buttons},
                    )
                except Exception:
                    logger.exception("Oshxona xabarini yangilash xatosi")

            try:
                await self._send(order["staff_id"], status_text)
            except Exception:
                logger.warning("Ofitsiantga xabar yuborilmadi")
            return

        if data.startswith("pos:ready:"):
            if not self._is_staff(sender_id):
                await self._answer(callback, "Faqat xodimlar bu amalni bajarishi mumkin.")
                return

            order_id = data.split(":")[-1]
            order = self._orders().get(order_id)
            if not order or order.get("status") != "accepted":
                await self._answer(callback, "Buyurtma topilmadi yoki holati noto'g'ri.")
                return

            order["status"] = "ready"
            order["updated_at"] = int(time.time())
            await self._save()
            await self._answer(callback, "Buyurtma tayyor deb belgilandi.")

            if message_id and chat_id:
                try:
                    await self._edit(
                        chat_id,
                        message_id,
                        (message.get("text") or "") + "\n\n✅ BUYURTMA TAYYOR",
                        {"inline_keyboard": [[
                            {
                                "text": "🍽 Mijozga topshirildi",
                                "callback_data": f"pos:served:{order_id}",
                            }
                        ]]},
                    )
                except Exception:
                    logger.exception("Tayyor holatini ko'rsatish xatosi")

            await self._send(
                order["staff_id"],
                f"✅ #{order_id[-6:]} buyurtma tayyor. Stol {order['table']}.",
            )
            return

        if data.startswith("pos:served:"):
            if not self._is_staff(sender_id):
                await self._answer(callback, "Ruxsat yo'q.")
                return

            order_id = data.split(":")[-1]
            order = self._orders().get(order_id)
            if not order or order.get("status") != "ready":
                await self._answer(callback, "Buyurtma topilmadi yoki hali tayyor emas.")
                return

            order["status"] = "served"
            order["updated_at"] = int(time.time())
            await self._save()
            await self._answer(callback, "Buyurtma topshirildi.")

            if message_id and chat_id:
                try:
                    await self._edit(
                        chat_id,
                        message_id,
                        (message.get("text") or "") + "\n\n🍽 MIJOZGA TOPSHIRILDI",
                        {"inline_keyboard": []},
                    )
                except Exception:
                    logger.exception("Topshirildi xabarini yangilash xatosi")
            await self._send(
                order["staff_id"],
                f"🍽 #{order_id[-6:]} buyurtma mijozga topshirildi.",
            )
            return

        if not self._is_staff(sender_id):
            await self._answer(callback, "Sizga ruxsat berilmagan.")
            return

        session = self._get_session(sender_id)

        if data == "pos:cancel":
            self._sessions().pop(str(sender_id), None)
            await self._save()
            await self._answer(callback, "Buyurtma bekor qilindi.")
            if chat_id:
                await self._send(chat_id, "🚫 Buyurtma bekor qilindi.", self._staff_keyboard())
            return

        if data.startswith("pos:table:"):
            table = int(data.split(":")[-1])
            session.update({"table": table, "cart": {}, "state": "ordering"})
            await self._save()
            await self._answer(callback, f"{table}-stol tanlandi.")
            if chat_id:
                await self._show_categories(chat_id)
            return

        if data.startswith("pos:cat:"):
            category = data.split(":", 2)[2]
            await self._answer(callback)
            if chat_id and message_id:
                await self._edit(
                    chat_id,
                    message_id,
                    f"🍽 <b>{escape(category)}</b>\nTaomni tanlang:",
                    self._products_keyboard(category),
                )
            return

        if data == "pos:categories":
            await self._answer(callback)
            if chat_id:
                await self._show_categories(chat_id, message_id)
            return

        if data.startswith("pos:add:"):
            item_id = data.split(":")[-1]
            item = self._find_item(item_id)
            if not item:
                await self._answer(callback, "Taom topilmadi.")
                return
            cart = session.setdefault("cart", {})
            cart[item_id] = int(cart.get(item_id, 0)) + 1
            await self._save()
            await self._answer(callback, f"{item['name']} savatga qo'shildi.")
            return

        if data == "pos:cart":
            await self._answer(callback)
            if chat_id:
                await self._show_cart(sender_id, chat_id, message_id)
            return

        if data == "pos:clear":
            session["cart"] = {}
            await self._save()
            await self._answer(callback, "Savat tozalandi.")
            if chat_id:
                await self._show_cart(sender_id, chat_id, message_id)
            return

        if data == "pos:checkout":
            await self._answer(callback, "Buyurtma yuborilmoqda...")
            if chat_id:
                await self._checkout(sender_id, chat_id)
            return

        await self._answer(callback, "Noma'lum tugma.")

    async def _handle_command(self, message, uid, chat_id, text):
        if text.startswith("/xodim"):
            if not self._is_owner(uid):
                await self._send(chat_id, "⛔ Faqat bot egasi xodim qo'sha oladi.")
                return True
            parts = text.split()
            if len(parts) != 2 or not parts[1].isdigit():
                await self._send(chat_id, "Foydalanish: /xodim TELEGRAM_ID")
                return True
            staff = self.settings.setdefault("staff_ids", [])
            if not any(str(x) == parts[1] for x in staff):
                staff.append(int(parts[1]))
            await self._save()
            await self._send(chat_id, f"✅ Xodim qo'shildi: <code>{parts[1]}</code>")
            return True

        if text.startswith("/xodimochir"):
            if not self._is_owner(uid):
                await self._send(chat_id, "⛔ Faqat bot egasi.")
                return True
            parts = text.split()
            if len(parts) != 2 or not parts[1].isdigit():
                await self._send(chat_id, "Foydalanish: /xodimochir TELEGRAM_ID")
                return True
            self.settings["staff_ids"] = [
                x for x in self._staff() if str(x) != parts[1]
            ]
            await self._save()
            await self._send(chat_id, "✅ Xodim o'chirildi.")
            return True

        if text.startswith("/oshxona"):
            if not self._is_admin(uid):
                await self._send(chat_id, "⛔ Faqat admin sozlay oladi.")
                return True
            parts = text.split()
            if len(parts) != 2:
                await self._send(chat_id, "Foydalanish: /oshxona GROUP_ID")
                return True
            try:
                self.settings["kitchen_group_id"] = int(parts[1])
            except ValueError:
                await self._send(chat_id, "❌ Guruh ID raqam bo'lishi kerak.")
                return True
            await self._save()
            await self._send(chat_id, "✅ Oshxona guruhi saqlandi.")
            return True

        if text.startswith("/taom"):
            if not self._is_admin(uid):
                await self._send(chat_id, "⛔ Admin ruxsati kerak.")
                return True
            raw = text[len("/taom"):].strip()
            parts = [x.strip() for x in raw.split("|")]
            if len(parts) != 3 or not parts[0] or not parts[1].isdigit():
                await self._send(
                    chat_id,
                    "Foydalanish: /taom Nomi|Narxi|Kategoriya",
                )
                return True
            name, price, category = parts
            item_id = f"item{int(time.time() * 1000)}"
            self._menu().append({
                "id": item_id,
                "name": name[:60],
                "price": int(price),
                "category": category[:30],
            })
            await self._save()
            await self._send(chat_id, f"✅ Taom qo'shildi: {escape(name)}")
            return True

        if text.startswith("/narx"):
            if not self._is_admin(uid):
                await self._send(chat_id, "⛔ Admin ruxsati kerak.")
                return True
            parts = text[len("/narx"):].strip().split("|")
            if len(parts) != 2 or not parts[1].strip().isdigit():
                await self._send(chat_id, "Foydalanish: /narx TAOM_ID|YANGI_NARX")
                return True
            item = self._find_item(parts[0].strip())
            if not item:
                await self._send(chat_id, "❌ Taom ID topilmadi.")
                return True
            item["price"] = int(parts[1].strip())
            await self._save()
            await self._send(chat_id, "✅ Taom narxi yangilandi.")
            return True

        if text.startswith("/ochir"):
            if not self._is_admin(uid):
                await self._send(chat_id, "⛔ Admin ruxsati kerak.")
                return True
            item_id = text[len("/ochir"):].strip()
            old_len = len(self._menu())
            self.settings["pos_menu"] = [
                x for x in self._menu() if str(x.get("id")) != item_id
            ]
            if len(self.settings["pos_menu"]) == old_len:
                await self._send(chat_id, "❌ Taom ID topilmadi.")
            else:
                await self._save()
                await self._send(chat_id, "✅ Taom menyudan o'chirildi.")
            return True

        return False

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

        if chat.get("type") != "private":
            # Guruhda faqat oshxona xabarlariga tugmalar orqali javob beriladi.
            return

        if self.is_blocked(chat_id):
            return

        if text.startswith("/start"):
            if not self._is_staff(uid):
                await self._send(
                    chat_id,
                    "⛔ Sizga ruxsat berilmagan.\n"
                    "Kafe egasidan botga kirish huquqini so'rang.",
                )
                return

            if self._is_admin(uid):
                await self._send(
                    chat_id,
                    "🍽 <b>KAFE POS — Boshqaruv paneli</b>\n\n"
                    "Xush kelibsiz! Kerakli bo'limni tanlang.",
                    self._admin_keyboard(),
                )
            else:
                await self._send(
                    chat_id,
                    "🍽 <b>KAFE POS</b>\n\n"
                    "Xush kelibsiz! Buyurtma berishni boshlang.",
                    self._staff_keyboard(),
                )
            return

        if not self._is_staff(uid):
            await self._send(chat_id, "⛔ Sizga ruxsat berilmagan.")
            return

        if text.startswith("/"):
            if await self._handle_command(message, uid, chat_id, text):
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
            await self._show_menu_admin(chat_id)
            return

        if text == "👥 Xodimlar" and self._is_admin(uid):
            await self._staff_list(chat_id)
            return

        if text == "⚙️ Sozlamalar" and self._is_admin(uid):
            await self._settings(chat_id)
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
                "3. Kategoriyani va taomlarni tanlang.\n"
                "4. Savatni tekshirib, buyurtmani yuboring.\n\n"
                "Buyurtma oshxonaga avtomatik yuboriladi.",
                self._staff_keyboard(),
            )
            return

        # Agar ofitsiant buyurtma jarayonida bo'lsa, matnli javobni tushuntirish.
        session = self._get_session(uid)
        if session.get("state") == "ordering":
            await self._send(
                chat_id,
                "👇 Buyurtmani tugmalar orqali boshqaring. Stol yoki taomlarni menyudan tanlang.",
                self._staff_keyboard(),
            )
            return

        await self._send(
            chat_id,
            "Kerakli bo'limni pastdagi tugmalardan tanlang.",
            self._admin_keyboard() if self._is_admin(uid) else self._staff_keyboard(),
        )
