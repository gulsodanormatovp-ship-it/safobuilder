
from __future__ import annotations

import logging
from datetime import datetime
from html import escape
from typing import Any

from database.db import get_session
from .base import ChildBot

logger = logging.getLogger("safobuilder.dokon")


ORDER_STATUSES = {
    "yangi": "🆕 Yangi",
    "qabul_qilindi": "✅ Qabul qilindi",
    "tayyorlanmoqda": "👨‍🍳 Tayyorlanmoqda",
    "yetkazilmoqda": "🚚 Yetkazilmoqda",
    "yakunlandi": "🏁 Yakunlandi",
    "bekor_qilindi": "❌ Bekor qilindi",
}


def _parse_products(raw_products: Any) -> list[dict]:
    """
    Qo'llab-quvvatlanadigan formatlar:

    1. ["Nomi|Narxi|Tavsif"]
    2. [{"name": "...", "price": 1000, "description": "..."}]
    """

    products = []

    if not isinstance(raw_products, list):
        return products

    for item in raw_products:
        try:
            if isinstance(item, str):
                parts = [part.strip() for part in item.split("|", 2)]

                if len(parts) < 2:
                    continue

                name = parts[0]
                price = int(parts[1])
                description = parts[2] if len(parts) > 2 else ""

            elif isinstance(item, dict):
                name = str(item.get("name", "")).strip()
                price = int(item.get("price", 0))
                description = str(item.get("description", "")).strip()

            else:
                continue

            if not name or price <= 0 or price > 1_000_000_000:
                continue

            products.append({
                "name": name[:100],
                "price": price,
                "description": description[:500],
            })

        except (ValueError, TypeError):
            continue

    return products


class DokonBot(ChildBot):
    """
    SafoBuilder onlayn do'kon boti.

    Funksiyalar:
    - Mahsulotlar katalogi
    - Savat
    - Buyurtma rasmiylashtirish
    - Manzil va telefon yig'ish
    - Buyurtmalar tarixi
    - Admin buyurtma holatini boshqarishi

    Mahsulotlar settings["products"] ichida saqlanadi.
    """

    STATES_WAITING_ADDRESS = "waiting_address"
    STATES_WAITING_PHONE = "waiting_phone"

    MAX_CART_QUANTITY = 50
    MAX_ADDRESS_LENGTH = 300
    MAX_PHONE_LENGTH = 30

    # --------------------------------------------------
    # PRODUCTS
    # --------------------------------------------------

    def _products(self) -> list[dict]:
        return _parse_products(self.settings.get("products", []))

    def _main_menu(self) -> dict:
        return {
            "inline_keyboard": [
                [{"text": "🛍 Katalog", "callback_data": "shop:catalog"}],
                [{"text": "🧺 Savatim", "callback_data": "shop:cart"}],
                [{"text": "📦 Buyurtmalarim", "callback_data": "shop:orders"}],
                [{"text": "ℹ️ Yordam", "callback_data": "shop:help"}],
            ]
        }

    @staticmethod
    def _money(value: int) -> str:
        return f"{value:,}".replace(",", " ") + " so'm"

    @staticmethod
    def _safe_text(value: Any) -> str:
        return escape(str(value or ""))

    # --------------------------------------------------
    # UPDATE HANDLER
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

        checkout_states = self.settings.get("checkout_state", {})
        cart_state = checkout_states.get(str(chat_id))

        if text == "/start":
            await self.send_message(
                chat_id,
                "🛍 <b>Do'konimizga xush kelibsiz!</b>\n\n"
                "Kerakli bo'limni tanlang:",
                parse_mode="HTML",
                reply_markup=self._main_menu(),
            )
            return

        if text == "/cancel":
            await self._cancel_checkout(chat_id)
            return

        if text.startswith("/holat") and self.is_admin(chat_id):
            await self._admin_status_command(chat_id, text)
            return

        if cart_state == self.STATES_WAITING_ADDRESS:
            await self._save_address(chat_id, text)
            return

        if cart_state == self.STATES_WAITING_PHONE:
            await self._save_phone(chat_id, text)
            return

    # --------------------------------------------------
    # CALLBACKS
    # --------------------------------------------------

    async def _handle_callback(self, callback: dict) -> None:
        callback_id = callback.get("id")
        chat_id = callback.get("from", {}).get("id")
        data = callback.get("data", "")

        if not callback_id or not chat_id:
            return

        chat_id = int(chat_id)
        products = self._products()

        if data == "shop:catalog":
            await self.answer_callback(callback_id)
            await self._show_catalog(chat_id, products)
            return

        if data == "shop:cart":
            await self.answer_callback(callback_id)
            await self._show_cart(chat_id, products)
            return

        if data == "shop:orders":
            await self.answer_callback(callback_id)
            await self._show_orders(chat_id)
            return

        if data == "shop:help":
            await self.answer_callback(callback_id)
            await self.send_message(
                chat_id,
                "ℹ️ <b>Yordam</b>\n\n"
                "1. Katalogdan mahsulot tanlang.\n"
                "2. Savatga qo'shing.\n"
                "3. Buyurtma berish tugmasini bosing.\n"
                "4. Manzil va telefon raqamingizni yuboring.\n\n"
                "Buyurtmani bekor qilish: /cancel",
                parse_mode="HTML",
            )
            return

        if data.startswith("shop:add:"):
            try:
                idx = int(data.split(":")[2])
            except (ValueError, IndexError):
                await self.answer_callback(
                    callback_id,
                    "Noto'g'ri mahsulot.",
                    show_alert=True,
                )
                return

            added = await self._add_to_cart(chat_id, idx, products)

            await self.answer_callback(
                callback_id,
                "✅ Savatga qo'shildi!" if added else "❌ Mahsulot topilmadi.",
                show_alert=not added,
            )
            return

        if data == "shop:checkout":
            await self.answer_callback(callback_id)
            await self._start_checkout(chat_id)
            return

        if data.startswith("shop:orderstatus:"):
            if not self.is_admin(chat_id):
                await self.answer_callback(
                    callback_id,
                    "Bu amal faqat admin uchun.",
                    show_alert=True,
                )
                return

            parts = data.split(":")

            if len(parts) != 4:
                await self.answer_callback(
                    callback_id,
                    "Noto'g'ri buyurtma ma'lumoti.",
                    show_alert=True,
                )
                return

            try:
                order_id = int(parts[2])
            except ValueError:
                await self.answer_callback(
                    callback_id,
                    "Buyurtma raqami noto'g'ri.",
                    show_alert=True,
                )
                return

            status = parts[3]

            if status not in ORDER_STATUSES:
                await self.answer_callback(
                    callback_id,
                    "Noto'g'ri buyurtma holati.",
                    show_alert=True,
                )
                return

            await self.answer_callback(callback_id)
            await self._set_order_status_text(
                order_id,
                status,
                chat_id,
            )
            return

        await self.answer_callback(callback_id)

    # --------------------------------------------------
    # CATALOG
    # --------------------------------------------------

    async def _show_catalog(
        self,
        chat_id: int,
        products: list[dict],
    ) -> None:

        if not products:
            await self.send_message(
                chat_id,
                "⚠️ Hozircha katalogda mahsulot yo'q.",
            )
            return

        await self.send_message(
            chat_id,
            "🛍 <b>Mahsulotlar katalogi</b>",
            parse_mode="HTML",
        )

        for idx, product in enumerate(products):
            name = self._safe_text(product["name"])
            description = self._safe_text(product["description"])

            text = (
                f"🛍 <b>{name}</b>\n"
                f"💵 Narxi: {self._money(product['price'])}"
            )

            if description:
                text += f"\n\n{description}"

            await self.send_message(
                chat_id,
                text,
                parse_mode="HTML",
                reply_markup={
                    "inline_keyboard": [
                        [{
                            "text": "➕ Savatga qo'shish",
                            "callback_data": f"shop:add:{idx}",
                        }]
                    ]
                },
            )

    # --------------------------------------------------
    # CART
    # --------------------------------------------------

    async def _add_to_cart(
        self,
        chat_id: int,
        idx: int,
        products: list[dict],
    ) -> bool:

        if idx < 0 or idx >= len(products):
            return False

        carts = self.settings.setdefault("carts", {})
        cart = carts.setdefault(str(chat_id), {})

        key = str(idx)
        quantity = int(cart.get(key, 0))

        if quantity >= self.MAX_CART_QUANTITY:
            return False

        cart[key] = quantity + 1

        await self._persist()
        return True

    async def _show_cart(
        self,
        chat_id: int,
        products: list[dict],
    ) -> None:

        cart = self.settings.get("carts", {}).get(str(chat_id), {})

        if not cart:
            await self.send_message(
                chat_id,
                "🧺 Savatingiz hozircha bo'sh.",
            )
            return

        lines = []
        total = 0

        for idx_str, quantity in cart.items():
            try:
                idx = int(idx_str)
                quantity = int(quantity)

                if idx < 0 or idx >= len(products):
                    continue

                if quantity <= 0:
                    continue

                product = products[idx]
                subtotal = product["price"] * quantity
                total += subtotal

                lines.append(
                    f"• {self._safe_text(product['name'])} "
                    f"x{quantity} — {self._money(subtotal)}"
                )

            except (ValueError, TypeError, IndexError):
                continue

        if not lines:
            await self.send_message(
                chat_id,
                "🧺 Savatingizdagi mahsulotlar mavjud emas. "
                "Katalogdan qayta tanlang.",
            )
            return

        text = (
            "🧺 <b>Savatingiz:</b>\n\n"
            + "\n".join(lines)
            + f"\n\n💰 <b>Jami:</b> {self._money(total)}"
        )

        await self.send_message(
            chat_id,
            text,
            parse_mode="HTML",
            reply_markup={
                "inline_keyboard": [
                    [{
                        "text": "✅ Buyurtma berish",
                        "callback_data": "shop:checkout",
                    }],
                    [{
                        "text": "🛍 Katalog",
                        "callback_data": "shop:catalog",
                    }],
                ]
            },
        )

    # --------------------------------------------------
    # CHECKOUT
    # --------------------------------------------------

    async def _start_checkout(self, chat_id: int) -> None:
        cart = self.settings.get("carts", {}).get(str(chat_id), {})

        if not cart:
            await self.send_message(
                chat_id,
                "🧺 Buyurtma berish uchun savatingizga mahsulot qo'shing.",
            )
            return

        products = self._products()

        if not self._calculate_cart(cart, products):
            await self.send_message(
                chat_id,
                "❌ Savatingizdagi mahsulotlar o'zgargan. "
                "Iltimos, katalogdan qayta tanlang.",
            )
            return

        self.settings.setdefault("checkout_state", {})[
            str(chat_id)
        ] = self.STATES_WAITING_ADDRESS

        self.settings.setdefault("checkout_pending", {})[
            str(chat_id)
        ] = {}

        await self._persist()

        await self.send_message(
            chat_id,
            "📍 <b>Yetkazib berish manzilingizni yuboring.</b>\n\n"
            "Bekor qilish uchun /cancel yuboring.",
            parse_mode="HTML",
        )

    async def _save_address(
        self,
        chat_id: int,
        address: str,
    ) -> None:

        address = address.strip()

        if len(address) < 5 or len(address) > self.MAX_ADDRESS_LENGTH:
            await self.send_message(
                chat_id,
                "❌ Manzil 5 dan 300 tagacha belgidan iborat bo'lishi kerak.",
            )
            return

        pending = self.settings.setdefault("checkout_pending", {})
        pending.setdefault(str(chat_id), {})["address"] = address

        self.settings.setdefault("checkout_state", {})[
            str(chat_id)
        ] = self.STATES_WAITING_PHONE

        await self._persist()

        await self.send_message(
            chat_id,
            "📱 Telefon raqamingizni yuboring.\n\n"
            "Masalan: +998901234567",
        )

    async def _save_phone(
        self,
        chat_id: int,
        phone: str,
    ) -> None:

        phone = phone.strip()

        digits = "".join(ch for ch in phone if ch.isdigit())

        if (
            len(phone) > self.MAX_PHONE_LENGTH
            or len(digits) < 9
            or len(digits) > 15
        ):
            await self.send_message(
                chat_id,
                "❌ Telefon raqami noto'g'ri. "
                "Masalan: +998901234567",
            )
            return

        pending = self.settings.get("checkout_pending", {}).get(
            str(chat_id), {}
        )

        if not pending.get("address"):
            await self._cancel_checkout(chat_id)
            return

        pending["phone"] = phone

        await self._persist()

        await self._finalize_order(chat_id, self._products())

    async def _cancel_checkout(self, chat_id: int) -> None:
        self.settings.get("checkout_state", {}).pop(
            str(chat_id), None
        )
        self.settings.get("checkout_pending", {}).pop(
            str(chat_id), None
        )

        await self._persist()

        await self.send_message(
            chat_id,
            "❌ Buyurtma rasmiylashtirish bekor qilindi.",
            reply_markup=self._main_menu(),
        )

    # --------------------------------------------------
    # ORDER CALCULATION
    # --------------------------------------------------

    @staticmethod
    def _calculate_cart(
        cart: dict,
        products: list[dict],
    ) -> tuple[list[dict], int] | None:

        items = []
        total = 0

        for idx_str, quantity in cart.items():
            try:
                idx = int(idx_str)
                quantity = int(quantity)

                if idx < 0 or idx >= len(products):
                    return None

                if quantity <= 0 or quantity > 50:
                    return None

                product = products[idx]
                subtotal = product["price"] * quantity
                total += subtotal

                items.append({
                    "name": product["name"],
                    "quantity": quantity,
                    "price": product["price"],
                    "subtotal": subtotal,
                })

            except (ValueError, TypeError, IndexError):
                return None

        if not items or total <= 0:
            return None

        return items, total

    # --------------------------------------------------
    # CREATE ORDER
    # --------------------------------------------------

    async def _finalize_order(
        self,
        chat_id: int,
        products: list[dict],
    ) -> None:

        async with self._locks[f"order:{chat_id}"]:
            cart = self.settings.get("carts", {}).get(
                str(chat_id), {}
            )

            pending = self.settings.get(
                "checkout_pending", {}
            ).get(str(chat_id), {})

            if not pending.get("address") or not pending.get("phone"):
                await self.send_message(
                    chat_id,
                    "❌ Manzil yoki telefon raqami yetishmayapti.",
                )
                return

            calculation = self._calculate_cart(cart, products)

            if calculation is None:
                await self.send_message(
                    chat_id,
                    "❌ Savatingizdagi mahsulotlar noto'g'ri. "
                    "Iltimos, qayta katalogdan tanlang.",
                )
                return

            items, total = calculation

            orders = self.settings.setdefault("orders", [])

            existing_ids = []

            for order in orders:
                try:
                    existing_ids.append(int(order.get("id", 0)))
                except (ValueError, TypeError):
                    continue

            order_id = max(existing_ids, default=0) + 1

            order = {
                "id": order_id,
                "user_id": int(chat_id),
                "items": items,
                "total": total,
                "address": pending["address"],
                "phone": pending["phone"],
                "status": "yangi",
                "created_at": datetime.utcnow().isoformat(),
            }

            orders.append(order)

            self.settings.get("carts", {}).pop(
                str(chat_id), None
            )
            self.settings.get("checkout_pending", {}).pop(
                str(chat_id), None
            )
            self.settings.get("checkout_state", {}).pop(
                str(chat_id), None
            )

            await self._persist()

            item_lines = [
                f"• {self._safe_text(item['name'])} "
                f"x{item['quantity']} — {self._money(item['subtotal'])}"
                for item in items
            ]

            await self.send_message(
                chat_id,
                f"✅ <b>Buyurtmangiz qabul qilindi!</b>\n\n"
                f"📦 Buyurtma: №{order_id}\n"
                + "\n".join(item_lines)
                + f"\n\n💰 Jami: {self._money(total)}\n"
                "📌 Holati: 🆕 Yangi",
                parse_mode="HTML",
                reply_markup=self._main_menu(),
            )

            owner_id = self.settings.get("owner_telegram_id")

            if owner_id:
                try:
                    await self._notify_owner(owner_id, order)
                except Exception:
                    logger.exception(
                        "Buyurtma egasiga xabar yuborilmadi: %s",
                        order_id,
                    )

    async def _notify_owner(
        self,
        owner_id: int,
        order: dict,
    ) -> None:

        lines = []

        for item in order["items"]:
            lines.append(
                f"• {self._safe_text(item['name'])} "
                f"x{item['quantity']} — {self._money(item['subtotal'])}"
            )

        text = (
            f"🆕 <b>Yangi buyurtma №{order['id']}</b>\n\n"
            + "\n".join(lines)
            + f"\n\n💰 Jami: {self._money(order['total'])}"
            + f"\n📍 Manzil: {self._safe_text(order['address'])}"
            + f"\n📱 Telefon: {self._safe_text(order['phone'])}"
        )

        buttons = []

        for status, title in ORDER_STATUSES.items():
            if status == "yangi":
                continue

            buttons.append([{
                "text": title,
                "callback_data": f"shop:orderstatus:{order['id']}:{status}",
            }])

        await self.send_message(
            owner_id,
            text,
            parse_mode="HTML",
            reply_markup={"inline_keyboard": buttons},
        )

    # --------------------------------------------------
    # USER ORDERS
    # --------------------------------------------------

    async def _show_orders(self, chat_id: int) -> None:
        orders = [
            order
            for order in self.settings.get("orders", [])
            if str(order.get("user_id")) == str(chat_id)
        ]

        if not orders:
            await self.send_message(
                chat_id,
                "📦 Sizda hali buyurtmalar mavjud emas.",
            )
            return

        lines = []

        for order in orders[-10:][::-1]:
            status = ORDER_STATUSES.get(
                order.get("status"),
                order.get("status", "Noma'lum"),
            )

            lines.append(
                f"📦 №{order.get('id')} — {status}\n"
                f"💰 {self._money(int(order.get('total', 0)))}"
            )

        await self.send_message(
            chat_id,
            "📦 <b>Oxirgi buyurtmalaringiz:</b>\n\n"
            + "\n\n".join(lines),
            parse_mode="HTML",
        )

    # --------------------------------------------------
    # ADMIN ORDER MANAGEMENT
    # --------------------------------------------------

    async def _admin_status_command(
        self,
        admin_chat_id: int,
        text: str,
    ) -> None:

        parts = text.split()

        if len(parts) != 3:
            await self.send_message(
                admin_chat_id,
                "Foydalanish:\n"
                "/holat BUYURTMA_ID HOLAT\n\n"
                "Holatlar:\n"
                + "\n".join(ORDER_STATUSES.keys()),
            )
            return

        try:
            order_id = int(parts[1])
        except ValueError:
            await self.send_message(
                admin_chat_id,
                "❌ Buyurtma ID raqam bo'lishi kerak.",
            )
            return

        await self._set_order_status_text(
            order_id,
            parts[2],
            admin_chat_id,
        )

    async def _set_order_status_text(
        self,
        order_id: int,
        status: str,
        admin_chat_id: int,
    ) -> None:

        if status not in ORDER_STATUSES:
            await self.send_message(
                admin_chat_id,
                "❌ Noto'g'ri holat.\n\n"
                + "\n".join(ORDER_STATUSES.keys()),
            )
            return

        orders = self.settings.get("orders", [])

        for order in orders:
            if int(order.get("id", 0)) != order_id:
                continue

            order["status"] = status

            await self._persist()

            await self.send_message(
                admin_chat_id,
                f"✅ Buyurtma №{order_id} holati yangilandi:\n"
                f"{ORDER_STATUSES[status]}",
            )

            try:
                await self.send_message(
                    int(order["user_id"]),
                    f"📦 <b>Buyurtmangiz yangilandi!</b>\n\n"
                    f"Buyurtma: №{order_id}\n"
                    f"Yangi holat: {ORDER_STATUSES[status]}",
                    parse_mode="HTML",
                )
            except Exception:
                logger.exception(
                    "Buyurtma holati haqida xabar yuborilmadi"
                )

            return

        await self.send_message(
            admin_chat_id,
            "❌ Bunday buyurtma topilmadi.",
        )

    # --------------------------------------------------
    # DATABASE
    # --------------------------------------------------

    async def _persist(self) -> None:
        async with get_session() as session:
            await self.save_settings(session)
            await session.commit()
