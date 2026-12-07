
from aiogram import F, Router
from aiogram.types import (
    Message,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from sqlalchemy import func, select

from bot.keyboards import (
    PUBLIC_BASE_URL,
    WEBAPP_BASE_URL,
    help_center_menu,
)
from database.db import get_session
from database.models import Bot, BotStatus, Referral, User

router = Router(name="profile")


# =====================================================
# FOYDALANUVCHINI TOPISH
# =====================================================

async def get_user(session, telegram_id: int):
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    return result.scalar_one_or_none()


# =====================================================
# REFERAL
# =====================================================

@router.message(F.text == "🗣 Referal")
async def show_referral(message: Message) -> None:
    telegram_user = message.from_user
    if not telegram_user:
        return

    bot_username = (await message.bot.get_me()).username
    link = f"https://t.me/{bot_username}?start={telegram_user.id}"

    async with get_session() as session:
        user = await get_user(session, telegram_user.id)

        if not user:
            await message.answer(
                "❌ Foydalanuvchi topilmadi. /start buyrug'ini yuboring."
            )
            return

        count_result = await session.execute(
            select(func.count())
            .select_from(Referral)
            .where(Referral.referrer_id == user.id)
        )
        ref_count = count_result.scalar_one()

    await message.answer(
        "🎁 <b>Referal dasturi</b>\n\n"
        "Do'stlaringizni taklif qiling va bonus oling!\n\n"
        "Har bir taklif qilingan do'stingiz uchun "
        "<b>500 so'm</b> bonus taqdim etiladi.\n\n"
        f"👥 Takliflaringiz: <b>{ref_count} ta</b>\n\n"
        "👇 Sizning taklif havolangiz:\n"
        f"<code>{link}</code>"
    )


# =====================================================
# SHAXSIY KABINET
# =====================================================

@router.message(F.text == "📱 Shaxsiy kabinet")
async def show_profile(message: Message) -> None:
    telegram_user = message.from_user
    if not telegram_user:
        return

    async with get_session() as session:
        user = await get_user(session, telegram_user.id)

        if not user:
            await message.answer(
                "❌ Profil topilmadi. /start buyrug'ini yuboring."
            )
            return

        ref_count_result = await session.execute(
            select(func.count())
            .select_from(Referral)
            .where(Referral.referrer_id == user.id)
        )
        ref_count = ref_count_result.scalar_one()

        bots_count_result = await session.execute(
            select(func.count())
            .select_from(Bot)
            .where(
                Bot.owner_id == user.id,
                Bot.status != BotStatus.DELETED,
            )
        )
        bots_count = bots_count_result.scalar_one()

        balance = user.balance or 0
        telegram_id = user.telegram_id

    await message.answer(
        "👤 <b>Shaxsiy kabinetingiz</b>\n\n"
        f"🆔 ID: <code>{telegram_id}</code>\n"
        f"├ 💼 Balans: <b>{balance:,} so'm</b>\n".replace(",", " ")
        + f"├ 👥 Referallar: <b>{ref_count} ta</b>\n"
        + f"├ 🤖 Botlaringiz: <b>{bots_count} ta</b>\n"
        + "└ 💰 Kiritgan pullaringiz: 0 so'm"
    )


# =====================================================
# SAYTGA KIRISH
# =====================================================

@router.message(F.text == "🌐 Saytga kirish")
async def open_website(message: Message) -> None:
    if not PUBLIC_BASE_URL and not WEBAPP_BASE_URL:
        await message.answer(
            "⚠️ Sayt manzili hali sozlanmagan. "
            "Administrator bilan bog'laning."
        )
        return

    keyboard = []

    if WEBAPP_BASE_URL and not WEBAPP_BASE_URL.startswith(
        "https://sizning-domen.uz"
    ):
        keyboard.append([
            InlineKeyboardButton(
                text="🚀 Tez kirish (Telegram ichida)",
                web_app={
                    "url": f"{WEBAPP_BASE_URL}?mode=dashboard"
                },
            )
        ])

    if PUBLIC_BASE_URL:
        keyboard.append([
            InlineKeyboardButton(
                text="🌐 Brauzerda ochish",
                url=PUBLIC_BASE_URL,
            )
        ])

    if not keyboard:
        await message.answer(
            "⚠️ Sayt URL manzillarini administrator sozlashi kerak."
        )
        return

    await message.answer(
        "🌐 <b>SafoBuilder — Shaxsiy kabinet</b>\n\n"
        "Kerakli kirish usulini tanlang:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard),
    )


# =====================================================
# YORDAM MARKAZI
# =====================================================

@router.message(F.text == "📩 Murojaat")
async def show_help_center(message: Message) -> None:
    await message.answer(
        "📩 <b>Yordam markazi</b>\n\n"
        "Quyidagilardan birini tanlang:",
        reply_markup=help_center_menu(),
    )
